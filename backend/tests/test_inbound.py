"""Inbound email webhook: the no-Gmail-access path."""
from app.ingestion.inbound import to_message
from app.models import Order, Transaction
from tests.fixtures.orders import SWIGGY_FOOD

ALERT = ("Dear Customer,\n\nRs.240.00 has been successfully debited from your Kotak Bank Account ending 1234 on\n"
         "15-12-26 to Flipkart UPI under UPI Reference Number (RRN) 100000000001.\n")
URL = "/api/inbound/email/testingesttoken0001"


def test_inbound_json_creates_transaction(client, db, user):
    r = client.post(URL, json={"from": "Kotak Bank <bankalerts@kotak.bank.in>", "subject": "Alert", "text": ALERT,
                               "date": "Tue, 15 Dec 2026 09:58:00 +0530", "message_id": "<abc@kotak>"})
    assert r.status_code == 200 and r.json()["status"] == "parsed"
    t = db.query(Transaction).one()
    assert t.amount == 240 and t.user_id == user.id
    # the same email again (provider retry) is a duplicate, not a second payment
    again = client.post(URL, json={"from": "bankalerts@kotak.bank.in", "subject": "Alert", "text": ALERT,
                                   "message_id": "<abc@kotak>"})
    assert again.json()["status"] == "duplicate"
    assert db.query(Transaction).count() == 1


def test_inbound_rejects_unknown_token_and_bad_payloads(client, db, user):
    assert client.post("/api/inbound/email/nottherighttoken00", json={"from": "a@b.c", "text": "x"}).status_code == 404
    assert client.post("/api/inbound/email/short", json={}).status_code == 404
    assert client.post(URL, json={"from": "", "text": ""}).status_code == 422


def test_inbound_postmark_and_sendgrid_shapes(client, db, user):
    r = client.post(URL, json={"From": "noreply@swiggy.in", "Subject": "Your Swiggy order", "HtmlBody": SWIGGY_FOOD,
                               "MessageID": "pm-1", "Date": "2026-12-14T20:05:00+05:30"})
    assert r.status_code == 200 and r.json()["kind"] == "order"
    assert db.query(Order).one().merchant == "Swiggy"
    form = client.post(URL, data={"from": "bankalerts@kotak.bank.in", "subject": "Alert", "text": ALERT,
                                  "headers": "Message-ID: <sg-1@kotak>\nDate: Tue, 15 Dec 2026 09:58:00 +0530"})
    assert form.status_code == 200


def test_forwarded_mail_is_unwrapped():
    body = ("FYI\n\n---------- Forwarded message ---------\nFrom: Kotak Bank <BankAlerts@kotak.com>\n"
            "Date: Tue, 15 Dec 2026\nSubject: Transaction alert\nTo: asha@example.com\n\n" + ALERT)
    m = to_message({"from": "asha@example.com", "subject": "Fwd: Transaction alert", "text": body})
    assert m.sender == "bankalerts@kotak.com" and m.subject == "Transaction alert"
    assert m.message_id.startswith("in-") and "Rs.240.00" in m.body


def test_rotate_inbound_token(client, db, user):
    new = client.post("/api/inbound/rotate").json()
    assert new["token"] != "testingesttoken0001" and new["webhook_url"].endswith(new["token"])
    assert client.post(URL, json={"from": "bankalerts@kotak.bank.in", "text": ALERT}).status_code == 404
