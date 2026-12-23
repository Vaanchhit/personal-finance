"""Gmail sync without Claude: a fake Gmail client stands in for the REST API."""
import base64
from datetime import datetime

import pytest

from app.crypto import decrypt, encrypt, sign_state, verify_state
from app.integrations import google
from app.models import EmailEvent, Integration, Transaction
from app.sync import gmail_cadence
from app.sync.gmail_sync import sync_user

NOW = datetime(2026, 12, 15, 10, 0)
ALERT = ("Dear Customer,\n\nRs.{amt}.00 has been successfully debited from your Kotak Bank Account ending 1234 on\n"
         "15-12-26 to Flipkart UPI under UPI Reference Number (RRN) {ref}.\n")


def gmail_msg(mid, sender, body, subject="Alert", when=datetime(2026, 12, 15, 9, 0)):
    data = base64.urlsafe_b64encode(body.encode()).decode().rstrip("=")
    return {"id": mid, "internalDate": str(int(when.timestamp() * 1000)),
            "payload": {"mimeType": "text/plain", "body": {"data": data},
                        "headers": [{"name": "From", "value": f"Sender <{sender}>"},
                                    {"name": "Subject", "value": subject}]}}


class FakeGmail:
    def __init__(self, messages, history=None, history_expired=False, profile_history="500"):
        self.messages = {m["id"]: m for m in messages}
        self.history = history or []
        self.history_expired = history_expired
        self.profile_history = profile_history
        self.queries, self.fetched = [], []

    def profile(self):
        return {"emailAddress": "asha@example.com", "historyId": self.profile_history}

    def list_messages(self, q, page_token=None, max_results=100):
        self.queries.append(q)
        return {"messages": [{"id": i} for i in self.messages]}

    def list_history(self, start, page_token=None):
        if self.history_expired:
            raise google.HistoryExpired("gone")
        return {"history": [{"messagesAdded": [{"message": {"id": i}}]} for i in self.history], "historyId": "900"}

    def get_message(self, mid, fmt="full"):
        self.fetched.append((mid, fmt))
        return self.messages[mid]


@pytest.fixture
def connected(db, user):
    integ = Integration(user_id=user.id, provider="google", encrypted_refresh_token=encrypt("refresh-xyz"),
                        account_email="asha@example.com", status="connected")
    db.add(integ)
    db.commit()
    return integ


def test_refresh_token_is_encrypted_and_state_is_signed():
    blob = encrypt("refresh-xyz")
    assert "refresh-xyz" not in blob and decrypt(blob) == "refresh-xyz"
    st = sign_state({"uid": "u1"})
    assert verify_state(st)["uid"] == "u1"
    assert verify_state(st[:-2] + "xx") is None
    assert verify_state(sign_state({"uid": "u1"}, ttl_seconds=-1)) is None


def test_first_sync_uses_sender_query_and_captures_history(db, user, connected):
    fake = FakeGmail([gmail_msg("m1", "bankalerts@kotak.bank.in", ALERT.format(amt=240, ref="111111111111"))])
    r = sync_user(db, user, client=fake, now=NOW)
    assert r["status"] == "ok" and r["mode"] == "query" and r["created"] == 1
    q = fake.queries[0]
    assert "kotak.bank.in" in q and "swiggy.in" in q and "after:2026/11/15" in q
    db.refresh(connected)
    assert connected.history_id == "500" and connected.last_sync_at == NOW
    assert db.query(Transaction).count() == 1


def test_incremental_sync_uses_history_and_skips_other_senders(db, user, connected):
    connected.history_id = "500"
    db.commit()
    fake = FakeGmail([gmail_msg("m2", "bankalerts@kotak.bank.in", ALERT.format(amt=99, ref="222222222222")),
                      gmail_msg("m3", "friend@example.com", "lunch tomorrow?")], history=["m2", "m3"])
    r = sync_user(db, user, client=fake, now=NOW)
    assert r["mode"] == "history" and r["created"] == 1 and r["skipped_other_senders"] == 1
    assert fake.queries == []                               # no query needed
    assert ("m3", "full") not in fake.fetched               # never read the body of unrelated mail
    db.refresh(connected)
    assert connected.history_id == "900"
    # running again is a no-op: the message is already known
    again = sync_user(db, user, client=fake, now=NOW)
    assert again["already_known"] == 2 - 1 and again["created"] == 0


def test_expired_history_falls_back_to_query(db, user, connected):
    connected.history_id = "1"
    db.commit()
    fake = FakeGmail([gmail_msg("m4", "bankalerts@kotak.bank.in", ALERT.format(amt=50, ref="333333333333"))],
                     history_expired=True, profile_history="777")
    r = sync_user(db, user, client=fake, now=NOW)
    assert r["mode"] == "query" and r["created"] == 1 and fake.queries
    db.refresh(connected)
    assert connected.history_id == "777"


def test_revoked_grant_marks_integration(db, user, connected):
    class Revoked(FakeGmail):
        def profile(self):
            raise google.AuthRevoked("invalid_grant")
    r = sync_user(db, user, client=Revoked([]), now=NOW)
    assert r["status"] == "auth_error"
    db.refresh(connected)
    assert connected.status == "error" and "invalid_grant" in connected.last_error


def test_cron_tick_syncs_only_when_due(db, user, connected, monkeypatch):
    from app.sync import cron
    calls = []
    monkeypatch.setattr(cron, "sync_user", lambda db, u, now=None, deadline=None: calls.append(now) or
                        {"status": "ok", "created": 0})
    cron.tick(db, now=NOW)
    assert len(calls) == 1                                  # never synced → due
    gmail_cadence.record_sync(db, user.id, 0, 0, None, NOW)
    db.commit()
    cron.tick(db, now=NOW.replace(minute=30))
    assert len(calls) == 1                                  # just synced → not due yet
    due_at = datetime.fromisoformat(gmail_cadence.status(db, user.id, NOW)["next_due_at"])
    cron.tick(db, now=due_at)
    assert len(calls) == 2


def test_google_oauth_completion_stores_encrypted_token(client, db, user, monkeypatch):
    monkeypatch.setattr(google, "exchange_code", lambda code: {"refresh_token": "rt-new", "scope": google.SCOPE})
    monkeypatch.setattr(google.GmailClient, "profile", lambda self: {"emailAddress": "Asha@Example.com",
                                                                      "historyId": "42"})
    start = client.get("/api/integrations/google/start").json()["url"]
    assert "access_type=offline" in start and "gmail.readonly" in start
    assert "redirect_uri=https%3A%2F%2Fapp.example.test%2Fintegrations%2Fgoogle" in start
    from urllib.parse import parse_qs, urlparse
    state = parse_qs(urlparse(start).query)["state"][0]
    r = client.post("/api/integrations/google/complete", json={"code": "abc", "state": state})
    assert r.status_code == 200 and r.json()["email"] == "asha@example.com"
    integ = db.query(Integration).one()
    assert integ.account_email == "asha@example.com" and decrypt(integ.encrypted_refresh_token) == "rt-new"
    assert client.post("/api/integrations/google/complete", json={"code": "abc", "state": "forged"}).status_code == 400


def test_google_oauth_state_is_bound_to_the_initiating_user(client, db, user, monkeypatch):
    """M5: a code+state from someone else's flow can't be attached to your account."""
    import uuid as _uuid
    monkeypatch.setattr(google, "exchange_code", lambda code: pytest.fail("must not exchange"))
    foreign = sign_state({"uid": str(_uuid.uuid4()), "p": "google"})
    r = client.post("/api/integrations/google/complete", json={"code": "attacker-code", "state": foreign})
    assert r.status_code == 403 and db.query(Integration).count() == 0


def test_same_gmail_cannot_be_connected_by_two_users(client, db, user, monkeypatch):
    from app.models import User
    other = User(display_name="Other")
    db.add(other)
    db.flush()
    db.add(Integration(user_id=other.id, provider="google", account_email="asha@example.com", status="connected",
                       encrypted_refresh_token=encrypt("x")))
    db.commit()
    revoked = []
    monkeypatch.setattr(google, "exchange_code", lambda code: {"refresh_token": "rt"})
    monkeypatch.setattr(google, "revoke", lambda t: revoked.append(t))
    monkeypatch.setattr(google.GmailClient, "profile", lambda self: {"emailAddress": "asha@example.com"})
    r = client.post("/api/integrations/google/complete",
                    json={"code": "c", "state": sign_state({"uid": str(user.id), "p": "google"})})
    assert r.status_code == 409 and revoked == ["rt"]


def test_push_notification_requires_token(client, db, user, connected, monkeypatch):
    from app.api import public_routes
    synced = []
    monkeypatch.setattr(public_routes, "sync_user", lambda db, u, deadline=None: synced.append(u.id))
    data = base64.b64encode(b'{"emailAddress": "asha@example.com", "historyId": "9"}').decode()
    body = {"message": {"data": data}}
    assert client.post("/api/integrations/google/push?token=wrong", json=body).status_code == 403
    assert client.post("/api/integrations/google/push?token=test-push-token", json=body).status_code == 204
    assert synced == [user.id]
    assert db.query(EmailEvent).count() == 0


# ---------------------------------------------------------------- review regressions (B1, M1)

class DeletedMsgGmail(FakeGmail):
    """History lists a message that was deleted before we fetched it."""
    def get_message(self, mid, fmt="full"):
        if mid not in self.messages:
            raise google.MessageGone(f"message {mid} no longer exists")
        return super().get_message(mid, fmt)


def test_deleted_message_does_not_stall_history_sync(db, user, connected):
    connected.history_id = "400"
    db.commit()
    good = gmail_msg("m2", "bankalerts@kotak.bank.in", ALERT.format(amt=240, ref="111111111111"))
    fake = DeletedMsgGmail([good], history=["gone1", "m2"])
    r = sync_user(db, user, client=fake, now=NOW)
    assert r["status"] == "ok" and r["complete"] and r["gone"] == 1 and r["created"] == 1
    db.refresh(connected)
    assert connected.history_id == "900" and connected.last_error is None


def test_gmail_client_maps_message_404_to_gone(monkeypatch):
    import httpx

    def handler(request):
        if request.url.path.endswith("/token"):
            return httpx.Response(200, json={"access_token": "at"})
        if "/messages/" in request.url.path:
            return httpx.Response(404, json={"error": {"code": 404}})
        return httpx.Response(404, json={})
    client = google.GmailClient("rt", http=httpx.Client(transport=httpx.MockTransport(handler)))
    with pytest.raises(google.MessageGone):
        client.get_message("abc")
    with pytest.raises(google.HistoryExpired):
        client.list_history("1")


class Paged(FakeGmail):
    def list_messages(self, q, page_token=None, max_results=100):
        self.queries.append(q)
        ids = list(self.messages)
        start = int(page_token or 0)
        nxt = start + min(max_results, 2)
        page = {"messages": [{"id": i} for i in ids[start:nxt]]}
        if nxt < len(ids):
            page["nextPageToken"] = str(nxt)
        return page


def test_backfill_over_the_cap_resumes_and_only_then_moves_the_cursor(db, user, connected, monkeypatch):
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "gmail_max_messages_per_sync", 2)
    msgs = [gmail_msg(f"m{i}", "bankalerts@kotak.bank.in", ALERT.format(amt=100 + i, ref=f"1111111111{i:02d}"))
            for i in range(5)]
    fake = Paged(msgs)
    r1 = sync_user(db, user, client=fake, now=NOW)
    db.refresh(connected)
    assert r1["created"] == 2 and not r1["complete"] and r1["remaining"] == 3 and r1["next_due_at"] == "now"
    assert connected.history_id is None                       # not until the backlog is done
    r2 = sync_user(db, user, client=fake, now=NOW)
    r3 = sync_user(db, user, client=fake, now=NOW)
    assert (r2["created"], r3["created"], r3["complete"]) == (2, 1, True)
    db.refresh(connected)
    assert connected.history_id == "500"
    assert db.query(Transaction).count() == 5
    assert gmail_cadence.status(db, user.id, NOW)["last_sync_at"]   # cadence recorded once, at the end


def test_history_ids_from_other_senders_are_checked_once(db, user, connected):
    connected.history_id = "500"
    db.commit()
    other = [gmail_msg(f"x{i}", "friend@example.com", "hello") for i in range(3)]
    fake = FakeGmail(other, history=["x0", "x1", "x2"])
    r = sync_user(db, user, client=fake, now=NOW)
    assert r["complete"] and r["skipped_other_senders"] == 3
    assert all(fmt == "metadata" for _, fmt in fake.fetched)    # bodies of unrelated mail never downloaded
    calls = len(fake.fetched)
    fake.history = []
    sync_user(db, user, client=fake, now=NOW)
    assert len(fake.fetched) == calls                           # nothing re-paid next time


def test_transient_error_keeps_backlog(db, user, connected):
    connected.history_id = "500"
    db.commit()
    msgs = [gmail_msg("m1", "bankalerts@kotak.bank.in", ALERT.format(amt=10, ref="121212121212")),
            gmail_msg("m2", "bankalerts@kotak.bank.in", ALERT.format(amt=20, ref="131313131313"))]

    class Flaky(FakeGmail):
        fail = True

        def get_message(self, mid, fmt="full"):
            if mid == "m2" and self.fail:
                raise google.GoogleError("Gmail API failed (503)")
            return super().get_message(mid, fmt)
    fake = Flaky(msgs, history=["m1", "m2"])
    r = sync_user(db, user, client=fake, now=NOW)
    assert r["status"] == "error"
    db.refresh(connected)
    assert connected.history_id == "500"
    fake.fail = False
    r2 = sync_user(db, user, client=fake, now=NOW)
    assert r2["complete"] and r2["created"] == 1
    assert db.query(Transaction).count() == 2


def test_bank_mail_skipped_by_an_older_parser_is_read_again_once(db, user, connected):
    from app.sync import state
    from app.sync.gmail_sync import PARSER_KEY
    connected.history_id = "500"
    state.put(db, user.id, PARSER_KEY, {"version": 1})
    for mid, sender in (("old", "no-reply@kotak.com"), ("notice", "no-reply@kotak.com"), ("shop", "x@swiggy.in")):
        db.add(EmailEvent(user_id=user.id, provider="gmail", message_id=mid, sender=sender, status="ignored",
                          message_kind="ignored"))
    db.commit()
    paid = ("You have successfully made a UPI payment of INR 493.00 towards Blinkit through the Kotak811 App. More "
            "details below. UPI ID: blinkit.payu@hdfcbank Date: 03-Dec-26 UPI Reference Number: 100000000010 Have "
            "concerns? Visit https://kapps.kotak.com/FraudPreLogin")
    fake = FakeGmail([gmail_msg("old", "no-reply@kotak.com", paid), gmail_msg("notice", "no-reply@kotak.com", "Hello"),
                      gmail_msg("shop", "x@swiggy.in", "Offers")])
    r = sync_user(db, user, client=fake, now=NOW)
    assert r["status"] == "ok" and r["created"] == 1 and r["retry_queue"] == 0
    t = db.query(Transaction).one()
    assert (t.amount, t.subcategory, t.transaction_date.day) == (493, "Groceries", 3)
    assert {i for i, _ in fake.fetched} == {"old", "notice"}
    assert db.query(EmailEvent).filter_by(message_id="notice").one().status == "ignored"
    fake.fetched.clear()
    assert sync_user(db, user, client=fake, now=NOW)["created"] == 0 and fake.fetched == []
