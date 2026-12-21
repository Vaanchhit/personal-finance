"""Twilio WhatsApp: signature validation, the inbound webhook and check-ins."""
from datetime import datetime, timedelta

import pytest

from app.cash import conversation, twilio
from app.config import get_settings
from app.models import CashEntry, ReminderHistory

URL = "https://api.example.test/webhooks/twilio/whatsapp"
AUTH = "twilio-test-auth-token"


def test_signature_matches_twilio_documented_example():
    params = {"CallSid": "CA1234567890ABCDE", "Caller": "+12349013030", "Digits": "1234", "From": "+12349013030",
              "To": "+18005551212"}
    url = "https://mycompany.com/myapp.php?foo=1&bar=2"
    assert twilio.expected_signature("12345", url, params) == "0/KCTR6DLpKmkAf8muzZqo1nDgQ="
    assert twilio.valid_signature(url, params, "0/KCTR6DLpKmkAf8muzZqo1nDgQ=", "12345")
    assert not twilio.valid_signature(url, {**params, "Digits": "9999"}, "0/KCTR6DLpKmkAf8muzZqo1nDgQ=", "12345")
    assert not twilio.valid_signature(url, params, None, "12345")
    assert not twilio.valid_signature(url, params, "0/KCTR6DLpKmkAf8muzZqo1nDgQ=", "")


@pytest.fixture
def twilio_on(monkeypatch, user, db):
    s = get_settings()
    for k, v in {"twilio_account_sid": "ACtest", "twilio_auth_token": AUTH,
                 "twilio_whatsapp_from": "whatsapp:+14155238886"}.items():
        monkeypatch.setattr(s, k, v)
    user.whatsapp_number = "+919800000001"
    db.commit()
    sent = []
    monkeypatch.setattr(twilio, "send", lambda to, text=None, content_sid=None: sent.append(
        {"to": to, "text": text, "content_sid": content_sid}) or {"ok": True, "sid": "SM1"})
    return sent


def post(client, params, signature=None):
    sig = signature if signature is not None else twilio.expected_signature(AUTH, URL, params)
    return client.post("/webhooks/twilio/whatsapp", data=params, headers={"X-Twilio-Signature": sig})


def test_webhook_records_cash_and_replies_with_twiml(client, db, user, twilio_on):
    params = {"From": "whatsapp:+919800000001", "To": "whatsapp:+14155238886", "Body": "₹80 auto, ₹150 lunch",
              "MessageSid": "SM123"}
    r = post(client, params)
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/xml")
    assert "<Response><Message>I&#x27;ve recorded" in r.text or "<Response><Message>I've recorded" in r.text
    assert sorted(e.amount for e in db.query(CashEntry).all()) == [80, 150]
    assert conversation.in_window(db, user.id)


def test_webhook_rejects_bad_signature(client, db, user, twilio_on):
    params = {"From": "whatsapp:+919800000001", "Body": "₹80 auto"}
    assert post(client, params, signature="bogus").status_code == 403
    assert post(client, params, signature="").status_code == 403
    assert db.query(CashEntry).count() == 0


def test_webhook_ignores_unknown_numbers(client, db, user, twilio_on):
    r = post(client, {"From": "whatsapp:+919811111111", "Body": "₹500 shoes"})
    assert r.status_code == 200 and "<Message>" not in r.text
    assert db.query(CashEntry).count() == 0


def test_checkins_respect_the_24h_window(db, user, twilio_on, monkeypatch):
    now = datetime(2026, 12, 15, 10, 0)
    # never messaged us, no template → nothing sent, reminder not recorded
    r = conversation.send_checkin_if_due(db, user, now)
    assert r["ok"] is False and "24h window" in r["skipped"] and twilio_on == []
    # with an approved template it goes out as a template
    monkeypatch.setattr(get_settings(), "twilio_checkin_content_sid", "HXtemplate")
    assert conversation.send_checkin_if_due(db, user, now)["ok"]
    assert twilio_on[-1]["content_sid"] == "HXtemplate"
    assert db.query(ReminderHistory).count() == 1
    # inside the window: free-form text, once the next one is due
    later = now + timedelta(days=5)
    conversation.note_inbound(db, user.id, later - timedelta(hours=2), "hi")
    assert conversation.send_checkin_if_due(db, user, later)["ok"]
    assert twilio_on[-1]["text"].startswith("Have you made any cash payments")
    assert conversation.send_checkin_if_due(db, user, later + timedelta(minutes=30)) is None   # not due again yet


def test_profile_number_is_normalised_and_needs_verification(client, user):
    r = client.patch("/api/me", json={"whatsapp_number": "098200 12345"}).json()
    assert r["whatsapp_pending_number"] == "+919820012345" and r["whatsapp_number"] is None
    assert len(r["link_code"]) == 6 and f"LINK {r['link_code']}" in r["link_instructions"]
    assert client.patch("/api/me", json={"whatsapp_number": "12"}).status_code == 422


def test_whatsapp_number_is_only_trusted_after_the_link_code(client, db, user, twilio_on):
    """M6: claiming a number does nothing until a message from it carries the code."""
    user.whatsapp_number = None
    db.commit()
    code = client.patch("/api/me", json={"whatsapp_number": "+91 98000 00002"}).json()["link_code"]
    frm = {"From": "whatsapp:+919800000002", "To": "whatsapp:+14155238886"}
    r = post(client, {**frm, "Body": "₹80 auto", "MessageSid": "SMa"})
    assert "<Message>" not in r.text and db.query(CashEntry).count() == 0          # unverified: ignored
    wrong = "000000" if code != "000000" else "111111"
    assert "isn" in post(client, {**frm, "Body": f"LINK {wrong}", "MessageSid": "SMb"}).text
    # someone else's phone sending the right code can't take the number
    assert "Linked" not in post(client, {"From": "whatsapp:+919800000003", "Body": f"LINK {code}",
                                         "MessageSid": "SMc"}).text
    assert "Linked" in post(client, {**frm, "Body": f"LINK {code}", "MessageSid": "SMd"}).text
    db.refresh(user)
    assert user.whatsapp_number == "+919800000002" and user.whatsapp_pending_number is None
    post(client, {**frm, "Body": "₹80 auto", "MessageSid": "SMe"})
    assert db.query(CashEntry).count() == 1


def test_twilio_retry_of_the_same_message_is_recorded_once(client, db, user, twilio_on):
    params = {"From": "whatsapp:+919800000001", "Body": "₹80 auto", "MessageSid": "SMdup"}
    post(client, params)
    post(client, params)
    assert db.query(CashEntry).count() == 1


def test_meta_webhook_rejects_bad_json_and_dedups(client, db, user, monkeypatch):
    import hashlib
    import hmac
    import json as _json
    from app.cash import whatsapp
    monkeypatch.setattr(get_settings(), "whatsapp_app_secret", "meta-test-secret")
    monkeypatch.setattr(whatsapp, "send_text", lambda text, to: True)
    user.whatsapp_number = "+919800000001"
    db.commit()

    def send(raw: bytes):
        sig = "sha256=" + hmac.new(b"meta-test-secret", raw, hashlib.sha256).hexdigest()
        return client.post("/webhooks/whatsapp", content=raw, headers={"X-Hub-Signature-256": sig})
    assert send(b"{not json").status_code == 400
    body = _json.dumps({"entry": [{"changes": [{"value": {"messages": [
        {"id": "wamid.1", "from": "919800000001", "type": "text", "text": {"body": "₹80 auto"}}]}}]}]}).encode()
    assert send(body).status_code == 200 and send(body).status_code == 200
    assert db.query(CashEntry).count() == 1


