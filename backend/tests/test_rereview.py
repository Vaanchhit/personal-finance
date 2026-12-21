"""Regressions from the second review (N1 and minors), driven through a real
GmailClient over httpx.MockTransport, as in the reviewer's repros."""
import base64
import json
import time
from datetime import datetime, timedelta

import httpx
import pytest

from app.config import get_settings
from app.crypto import encrypt
from app.ingestion import pipeline
from app.ingestion.parsers.base import EmailMessage
from app.integrations import google
from app.models import EmailEvent, Integration, LearnedTemplate, Transaction
from app.sync import gmail_sync, state
from app.sync.gmail_sync import RETRY_KEY, RUN_KEY, sync_user
from tests.test_gmail_sync import ALERT, gmail_msg

NOW = datetime(2026, 12, 15, 10, 0)


def real_client(msgs, history=None, fail_ids=(), page_size=None, profile_history="500", history_id="900"):
    calls = []

    def handler(req: httpx.Request):
        p = req.url.path
        calls.append(p)
        if p.endswith("/token"):
            return httpx.Response(200, json={"access_token": "a"})
        if p.endswith("/profile"):
            return httpx.Response(200, json={"historyId": profile_history, "emailAddress": "a@example.com"})
        if p.endswith("/history"):
            return httpx.Response(200, json={"historyId": history_id, "history": [
                {"messagesAdded": [{"message": {"id": i}}]} for i in (history or [])]})
        if p.endswith("/messages"):
            tok = int(req.url.params.get("pageToken") or 0)
            mr = page_size or int(req.url.params.get("maxResults"))
            ids = list(msgs)
            body = {"messages": [{"id": i} for i in ids[tok:tok + mr]]}
            if tok + mr < len(ids):
                body["nextPageToken"] = str(tok + mr)
            return httpx.Response(200, json=body)
        mid = p.rsplit("/", 1)[-1]
        if mid in fail_ids:
            return httpx.Response(500, text="boom")
        if mid not in msgs:
            return httpx.Response(404, json={"error": "not found"})
        return httpx.Response(200, json=msgs[mid])
    return google.GmailClient("x", http=httpx.Client(transport=httpx.MockTransport(handler))), calls


def mk(n, prefix="m"):
    return {f"{prefix}{i}": gmail_msg(f"{prefix}{i}", "bankalerts@kotak.bank.in",
                                      ALERT.format(amt=100 + i, ref=f"1111111111{i:02d}")) for i in range(n)}


def connect(db, user, history_id=None):
    i = Integration(user_id=user.id, provider="google", encrypted_refresh_token=encrypt("x"),
                    account_email="a@example.com", status="connected", history_id=history_id)
    db.add(i)
    db.commit()
    return i


# ---------------------------------------------------------------- N1: retry of a failed email

def _boom(*a, **k):
    raise RuntimeError("parser bug")


def test_repeated_failure_of_a_retried_email_does_not_crash(db, user, monkeypatch):
    monkeypatch.setattr(pipeline, "_parse_bank_alert", _boom)
    msg = EmailMessage("x1", "alerts@hdfcbank.net", "Alert", "Rs 100 debited from a/c XX1234 ref 123456789012",
                       datetime(2026, 12, 15, 9))
    for expected_attempts in (1, 2, 3):
        r = pipeline.ingest_email(db, user.id, msg)
        assert r["status"] == "failed"
        ev = db.query(EmailEvent).one()
        assert (ev.status, ev.attempts) == ("failed", expected_attempts) and "parser bug" in ev.error
    assert pipeline.ingest_email(db, user.id, msg)["status"] == "duplicate"   # out of attempts
    assert db.query(EmailEvent).count() == 1


def test_inbound_repeat_failure_returns_200(client, db, user, monkeypatch):
    monkeypatch.setattr(pipeline, "_parse_bank_alert", _boom)
    url = "/api/inbound/email/testingesttoken0001"
    body = {"from": "alerts@hdfcbank.net", "subject": "Alert", "text": "Rs 100 debited from a/c XX1234",
            "message_id": "<x2@mail>"}
    assert client.post(url, json=body).status_code == 200
    r = client.post(url, json=body)
    assert r.status_code == 200 and r.json()["status"] == "failed"


def test_a_crashing_email_does_not_stop_the_sync(db, user, monkeypatch):
    real = pipeline._parse_bank_alert

    def sometimes(db_, uid, msg):
        if msg.message_id == "m0":
            raise RuntimeError("parser bug")
        return real(db_, uid, msg)
    monkeypatch.setattr(pipeline, "_parse_bank_alert", sometimes)
    integ = connect(db, user, "400")
    c, _ = real_client(mk(3), history=["m0", "m1", "m2"])
    r = sync_user(db, user, client=c, now=NOW)
    db.refresh(integ)
    assert r["status"] == "ok" and r["complete"] and r["failed"] == 1
    assert integ.history_id == "900" and db.query(Transaction).count() == 2
    assert "m0" in state.get(db, user.id, RETRY_KEY)["ids"]                  # will be retried later


def test_ingest_exception_escaping_the_pipeline_is_contained(db, user, monkeypatch):
    monkeypatch.setattr(gmail_sync, "ingest_email", lambda *a, **k: _boom())
    connect(db, user, "400")
    c, _ = real_client(mk(2), history=["m0", "m1"])
    r = sync_user(db, user, client=c, now=NOW)
    assert r["status"] == "ok" and r["complete"] and r["failed"] == 2


# ---------------------------------------------------------------- minor 1: a message Gmail keeps refusing

def test_persistent_gmail_error_on_one_message_does_not_stall_the_backlog(db, user):
    integ = connect(db, user, "400")
    c, _ = real_client(mk(2), history=["m0", "m1"], fail_ids={"m0"})
    results = [sync_user(db, user, client=c, now=NOW) for _ in range(3)]
    db.refresh(integ)
    assert [r["status"] for r in results] == ["error", "error", "ok"]
    assert results[-1]["complete"] and integ.history_id == "900" and db.query(Transaction).count() == 1
    assert state.get(db, user.id, RETRY_KEY)["ids"]["m0"]["fetch_errors"] == 1
    assert not state.get(db, user.id, RUN_KEY)


# ---------------------------------------------------------------- minor 2: no silent backlog cap

def test_history_overflow_switches_to_a_lossless_listing(db, user, monkeypatch):
    monkeypatch.setattr(gmail_sync, "MAX_BACKLOG", 3)
    integ = connect(db, user, "400")
    msgs = mk(5)
    c, calls = real_client(msgs, history=list(msgs) + ["x1", "x2"], page_size=2, profile_history="950")
    r = sync_user(db, user, client=c, now=NOW)
    db.refresh(integ)
    assert r["mode"] == "query" and "sender-filtered" in r["notice"]
    assert r["complete"] and db.query(Transaction).count() == 5 and integ.history_id == "950"
    assert "sender-filtered" in state.get(db, user.id, gmail_sync.NOTICE_KEY)["notice"]


def test_query_listing_beyond_the_cap_continues_after_the_backlog_drains(db, user, monkeypatch):
    monkeypatch.setattr(gmail_sync, "MAX_BACKLOG", 2)
    integ = connect(db, user)
    c, _ = real_client(mk(5), page_size=2)
    r = sync_user(db, user, client=c, now=NOW)
    db.refresh(integ)
    assert r["complete"] and db.query(Transaction).count() == 5 and integ.history_id == "500"


# ---------------------------------------------------------------- minor 3: retry list in history mode

def test_failed_history_message_is_retried_on_a_later_tick(db, user, monkeypatch):
    real = pipeline._parse_bank_alert
    down = {"on": True}

    def flaky(db_, uid, msg):
        if down["on"]:
            return None, None, "LLM fallback: error"
        return real(db_, uid, msg)
    monkeypatch.setattr(pipeline, "_parse_bank_alert", flaky)
    integ = connect(db, user, "400")
    c, _ = real_client(mk(1), history=["m0"])
    r1 = sync_user(db, user, client=c, now=NOW)
    db.refresh(integ)
    assert r1["complete"] and integ.history_id == "900" and r1["retry_queue"] == 1
    down["on"] = False
    c2, _ = real_client(mk(1), history=[])
    sync_user(db, user, client=c2, now=NOW + timedelta(minutes=5))      # too soon: not retried yet
    assert db.query(Transaction).count() == 0
    r3 = sync_user(db, user, client=c2, now=NOW + timedelta(minutes=30))
    assert r3["retried"] == 1 and db.query(Transaction).count() == 1 and r3["retry_queue"] == 0


def test_retry_list_gives_up_after_max_attempts(db, user, monkeypatch):
    monkeypatch.setattr(pipeline, "_parse_bank_alert", lambda *a: (None, None, None))
    connect(db, user, "400")
    c, _ = real_client(mk(1), history=["m0"])
    sync_user(db, user, client=c, now=NOW)
    c2, _ = real_client(mk(1), history=[])
    t = NOW
    for _ in range(4):
        t += timedelta(minutes=30)
        r = sync_user(db, user, client=c2, now=t)
    assert r["retry_queue"] == 0 and db.query(EmailEvent).one().attempts == pipeline.MAX_ATTEMPTS


# ---------------------------------------------------------------- minor 4: time budgets

def test_gmail_calls_stop_at_the_deadline(db, user):
    from app import budget
    connect(db, user, "400")
    c, calls = real_client(mk(3), history=["m0", "m1", "m2"])
    with budget.deadline(time.monotonic() + 1.0):     # less than the minimum for one call
        r = sync_user(db, user, client=c, now=NOW, deadline=time.monotonic() + 1.0)
    assert r["status"] == "error" and "budget" in r["error"] and calls == []


def test_slow_llm_cannot_hold_the_whatsapp_webhook(client, db, user, monkeypatch):
    """The webhook's reply must not wait on an LLM beyond its budget."""
    from app.api import public_routes
    from app.cash import twilio
    from app.llm import providers
    monkeypatch.setattr(public_routes, "WEBHOOK_BUDGET_SECONDS", 1.0)   # less than budget.MIN_TIMEOUT
    for k, v in {"twilio_account_sid": "ACtest", "twilio_auth_token": "tok"}.items():
        monkeypatch.setattr(get_settings(), k, v)

    class Slow:
        name, model, enabled = "fake", "fake-1", True

        def complete_json(self, *a, **k):
            pytest.fail("LLM must not be called without budget")
    monkeypatch.setattr(providers, "get_provider", lambda: Slow())
    user.whatsapp_number = "+919800000001"
    db.commit()
    params = {"From": "whatsapp:+919800000001", "Body": "spent some on stuff", "MessageSid": "SMslow"}
    sig = twilio.expected_signature("tok", "https://api.example.test/webhooks/twilio/whatsapp", params)
    started = time.monotonic()
    r = client.post("/webhooks/twilio/whatsapp", data=params, headers={"X-Twilio-Signature": sig})
    assert r.status_code == 200 and "<Message>" in r.text and time.monotonic() - started < 3


def test_push_acks_quickly_and_leaves_the_rest_to_the_tick(client, db, user, monkeypatch):
    from app.api import public_routes
    seen = {}

    def fake_sync(db_, user_, deadline=None, **k):
        seen["budget"] = deadline - time.monotonic()
        raise RuntimeError("Gmail exploded")      # the ack must still be sent
    monkeypatch.setattr(public_routes, "sync_user", fake_sync)
    connect(db, user)
    data = base64.b64encode(json.dumps({"emailAddress": "a@example.com", "historyId": "1"}).encode()).decode()
    r = client.post("/api/integrations/google/push?token=test-push-token", json={"message": {"data": data}})
    assert r.status_code == 204 and seen["budget"] <= public_routes.PUSH_BUDGET_SECONDS <= 8


# ---------------------------------------------------------------- minor 6: normalised content hash

def test_html_forward_and_plain_gmail_copy_hash_alike(db, user):
    plain = ALERT.format(amt=310, ref="515151515151")
    html = "<html><body><div>" + plain.replace("\n", "<br>\n") + "</div></body></html>"
    assert pipeline.content_hash(plain) == pipeline.content_hash(html)
    pipeline.ingest_email(db, user.id, EmailMessage("g1", "bankalerts@kotak.bank.in", "Alert", plain, NOW))
    r = pipeline.ingest_email(db, user.id, EmailMessage("<f1@x>", "bankalerts@kotak.bank.in", "Alert", html, NOW),
                              provider="inbound")
    assert r["status"] == "duplicate" and db.query(Transaction).count() == 1


# ---------------------------------------------------------------- minor 5 and 7

def test_migration_0006_has_no_noop_function_revoke():
    from pathlib import Path
    sql = (Path(__file__).resolve().parents[2] / "supabase/migrations/0006_review_hardening.sql").read_text()
    assert "revoke execute on all functions in schema public from anon" not in sql.lower()


def test_custom_auth_domain_issuer(client, db, monkeypatch):
    from tests.test_auth import bearer, token
    monkeypatch.setattr(get_settings(), "auth_mode", "supabase")
    monkeypatch.setattr(get_settings(), "supabase_url", "https://proj.supabase.co")
    monkeypatch.setattr(get_settings(), "supabase_jwt_issuer", "https://auth.example.test/auth/v1")
    assert client.get("/api/me", headers=bearer(token(iss="https://auth.example.test/auth/v1"))).status_code == 200
    assert client.get("/api/me", headers=bearer(token(iss="https://proj.supabase.co/auth/v1"))).status_code == 401


# ---------------------------------------------------------------- nice-to-have: LINK guessing

def test_wrong_link_codes_cancel_the_pending_code(db, user):
    from app.cash import linking
    code = linking.start(db, user, "+919800000002")
    db.commit()
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(linking.MAX_WRONG_CODES):
        reply = linking.try_link(db, "+919800000002", f"LINK {wrong}")
    assert "Too many" in reply
    db.refresh(user)
    assert user.whatsapp_pending_number is None
    assert "Linked" not in linking.try_link(db, "+919800000002", f"LINK {code}")


# ---------------------------------------------------------------- re-review LLM checks

NETFLIX = "Your account XX4444 is debited for amount {amt} on {d} towards NETFLIX COM. Txn ref {ref}."


def _nf(mid, amt, ref, d, when):
    return EmailMessage(mid, "alerts@yes.bank.in", "Txn", NETFLIX.format(amt=amt, ref=ref, d=d), when)


def _reply(amt, ref, d):
    return {"is_transaction": True, "amount": amt, "direction": "debit", "status": "success",
            "transaction_date": d, "account_mask": "4444", "account_type": "savings", "reference": ref,
            "counterparty_name": "NETFLIX COM", "payment_method": "card", "institution": "yesbank"}


def test_three_amounts_one_llm_call(db, user, fake_llm):
    fake = fake_llm(_reply(649.0, "700000000001", "15-01-2027"))
    for i, (a, ref, m) in enumerate([("649.00", "700000000001", 1), ("199.00", "700000000002", 2),
                                     ("299.00", "700000000003", 3)]):
        r = pipeline.ingest_email(db, user.id, _nf(f"d{i}", a, ref, f"15-{m:02d}-2027", datetime(2027, m, 15, 9)))
        assert r["status"] == "parsed"
    assert len(fake.calls) == 1 and db.query(LearnedTemplate).count() == 1
    assert sorted(t.amount for t in db.query(Transaction).all()) == [199.0, 299.0, 649.0]


def test_llm_reference_not_in_the_email_is_rejected(db, user, fake_llm):
    fake_llm(_reply(649.0, "999999999999", "15-01-2027"))
    r = pipeline.ingest_email(db, user.id, _nf("w1", "649.00", "700000000001", "15-01-2027", datetime(2027, 1, 15, 9)))
    assert r["status"] == "failed" and db.query(Transaction).count() == 0
