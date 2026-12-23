from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from app.ingestion.parsers import classify_message, parse_bank_alert
from app.ingestion.parsers.base import EmailMessage
from app.models import Account, Transaction
from app.sync import gmail_cadence

NOW = datetime(2026, 12, 15, 9, 58)
UPI_DEBIT = ("Transaction Alert\n\n   Dear Customer,\n\n   Rs.240.00 has been successfully debited from your Kotak Bank "
             "Account ending 1234 on\n      15-12-26 to Flipkart UPI under UPI Reference Number (RRN) 100000000001.\n\n"
             "   Need assistance?")
UPI_CREDIT = ("Rs.1.00 has been successfully credited to your Kotak Bank Account ending 1234 on\n 13-12-26 from GOOGLE "
              "INDIA DIGITAL SERVICES PVT LTD under UPI Reference Number (RRN) 100000000003.")
K811 = ("Hi 811 Customer,\nYou've received a UPI Credit in your Kotak A/c (XX1234).\n\nHere's the summary of your "
        "transaction:\nDate: 10-Dec-26\nAmount: ₹800.00\nSender: ASHA MEHTA\nUPI Reference Number (RRN): 100000000004")
CARD = ("Dear Customer, Your transaction of Rs.1623.90 on BOOKMYSHOW using Kotak Bank Debit Card XX5678 on 10/12/2026 "
        "13:51:46 from your account XX1234 has been processed. The transaction reference No is 534412")


def m(body, sender="bankalerts@kotak.bank.in", subject="Alert"):
    return EmailMessage("x", sender, subject, body, NOW)


def test_kotak_formats():
    _, d = parse_bank_alert(m(UPI_DEBIT))
    assert (d.amount, d.direction, d.account_mask, d.bank_reference, d.counterparty_name) == \
        (240.0, "debit", "1234", "100000000001", "Flipkart UPI")
    _, c = parse_bank_alert(m(UPI_CREDIT))
    assert c.direction == "credit" and c.counterparty_name.startswith("GOOGLE INDIA")
    _, k = parse_bank_alert(m(K811, sender="no-reply@kotak.com"))
    assert (k.amount, k.counterparty_name, k.bank_reference, k.transaction_date.day) == \
        (800.0, "ASHA MEHTA", "100000000004", 10)
    _, card = parse_bank_alert(m(CARD))
    assert (card.amount, card.account_mask, card.account_type, card.payment_method) == (1623.9, "1234", "savings", "card")
    assert card.transaction_date == datetime(2026, 12, 10, 13, 51, 46)


def test_kotak_reversal(db, user):
    from app.ingestion.pipeline import ingest_email
    debit = UPI_DEBIT.replace("Rs.240.00", "Rs.1.00").replace("100000000001", "100000000002").replace("15-12-26", "04-12-26")
    ingest_email(db, user.id, EmailMessage("r1", "bankalerts@kotak.bank.in", "Alert", debit, datetime(2026, 12, 4, 19, 0)))
    rev = ("Dear Customer,\n\nRs. 1.00 is credited to your Kotak Bank Account XXXXXX1234 for reversal of UPI transaction "
           "100000000002.\n\nWarm regards,\nKotak Mahindra Bank\nThis message was sent by the System :04/12/26 20:09")
    ingest_email(db, user.id, EmailMessage("r2", "BankAlerts@kotak.com", "Notification", rev, datetime(2026, 12, 4, 20, 9)))
    original = db.query(Transaction).filter_by(direction="debit").one()
    assert original.status == "reversed"
    assert db.query(Account).filter_by(institution="kotak").count() == 1


def test_kotak_notices_ignored():
    assert classify_message(m("Dear Customer, our systems will be undergoing a scheduled maintenance",
                              subject="Important Notice: Scheduled Maintenance activity")) == "ignored"
    assert classify_message(m("Our simple 3-step support process ensures your concerns are resolved",
                              subject="Your voice matters")) == "ignored"
    assert classify_message(m("The transaction at BOOKMYSHOW on 10/12/2026 13:41:58 is declined as your Kotak Bank "
                              "Debit Card XX5678 is disabled for domestic ECOM txns")) == "ignored"
    assert classify_message(m("As per request limit modification of selected transaction type is processed")) == "ignored"


def test_debit_card_and_upi_share_one_account(db, user):
    from app.ingestion.pipeline import ingest_email
    for i, body in enumerate([UPI_DEBIT, CARD]):
        ingest_email(db, user.id, EmailMessage(f"k{i}", "bankalerts@kotak.bank.in", "Alert", body, NOW))
    kotak = db.query(Account).filter_by(institution="kotak").all()
    assert len(kotak) == 1 and kotak[0].account_type == "savings"
    flipkart = db.query(Transaction).filter(Transaction.counterparty_name == "Flipkart UPI").one()
    assert flipkart.category == "Shopping"


def test_person_name_goes_to_review(db, user):
    from app.ingestion.pipeline import ingest_email
    ingest_email(db, user.id, EmailMessage("p1", "no-reply@kotak.com", "UPI Credit Alert", K811, NOW))
    t = db.query(Transaction).one()
    assert t.needs_review and "received from Asha Mehta" in t.review_prompt


def test_cadence_adapts(db, user):
    s = gmail_cadence.status(db, user.id, NOW)
    assert s["due"] and s["interval_hours"] == 24 and "after:2026/11/15" in s["query"]
    gmail_cadence.record_sync(db, user.id, created=40, seen=60, newest_message_at=NOW, now=NOW)
    assert not gmail_cadence.status(db, user.id, NOW + timedelta(hours=5))["due"]
    # busy day: 12 new transactions in 24h → interval shortens
    s = gmail_cadence.record_sync(db, user.id, created=12, seen=12, newest_message_at=NOW, now=NOW + timedelta(hours=24))
    assert s["interval_hours"] < 24 and "syncing every" in s["reason"]
    short = s["interval_hours"]
    # quiet stretch → eases back off
    t = NOW + timedelta(hours=24 + short)
    for _ in range(4):
        s = gmail_cadence.record_sync(db, user.id, created=0, seen=0, newest_message_at=None, now=t)
        t += timedelta(hours=s["interval_hours"])
    assert short < s["interval_hours"] <= 24


def test_external_client_endpoints(db, user):
    from app.main import app
    c = TestClient(app)
    assert c.post("/api/sync/gmail/known", json={"message_ids": ["a", "b"]}).json()["new"] == ["a", "b"]
    r = c.post("/api/sync/gmail", json={"messages": [
        {"message_id": "a", "sender": "bankalerts@kotak.bank.in", "subject": "Alert", "body": UPI_DEBIT,
         "received_at": "2026-12-15T04:28:09Z"},
        {"message_id": "b", "sender": "bankalerts@kotak.bank.in", "subject": "Alert", "body": "Rs 99 moved in a brand new alert layout",
         "received_at": "2026-12-15T05:00:00Z"}]}).json()
    assert r["created"] == 1 and r["needs_parsing"] == ["b"] and r["cadence"]["interval_hours"] == 24
    payload = {
        "message_id": "b", "sender": "bankalerts@kotak.bank.in", "received_at": "2026-12-15T05:00:00Z",
        "institution": "kotak", "amount": 99, "direction": "debit", "account_mask": "1234", "reference": "777",
        "counterparty_name": "SPOTIFY", "payment_method": "upi", "raw_text": "Rs 99 paid to SPOTIFY",
        "extracted_by": "a script"}
    r = c.post("/api/sync/gmail/external-parsed", json=payload).json()
    assert r["status"] == "parsed"
    t = db.query(Transaction).filter_by(bank_reference="777").one()
    assert t.subcategory == "Music" and "extracted by a script" in t.classification_reason[-1]
    # posting it again returns the same transaction instead of ingesting twice
    again = c.post("/api/sync/gmail/external-parsed", json={**payload, "amount": 98}).json()
    assert again["already_processed"] and again["transaction_id"] == str(t.id)
    assert db.query(Transaction).filter_by(bank_reference="777").count() == 1
    # enums are validated (422), not left to a database CHECK constraint (500)
    assert c.post("/api/sync/gmail/external-parsed", json={**payload, "message_id": "z",
                                                           "account_type": "piggy_bank"}).status_code == 422
    assert c.post("/api/sync/gmail/known", json={"message_ids": ["a", "b", "c"]}).json()["new"] == ["c"]
    assert c.post("/api/sync/gmail/claude-parsed", json=payload).status_code in (404, 405)
    assert c.post("/api/sync/whatsapp/poll").status_code in (404, 405)


K811_PAID = ("Dear customer, You have successfully made a UPI payment of INR 2160.00 towards ABHIBUS through the Kotak811 "
             "App. More details below. UPI ID: abhibus1@hdfcbank Date: 15-Dec-26 UPI Reference Number: 100000000009 Have "
             "concerns regarding this payment? Visit https://kapps.kotak.com/FraudPreLogin or call us at 1800 4100 to "
             "report. Digitally yours, Kotak811")


def test_kotak811_app_payment_is_recorded_once(db, user):
    from app.ingestion.pipeline import ingest_email
    mail = m(K811_PAID, "no-reply@kotak.com", "Payment of INR 2160.00 successful")
    assert classify_message(mail) == "bank_alert"
    ingest_email(db, user.id, mail)
    t = db.query(Transaction).one()
    assert (t.amount, t.direction, t.counterparty_identifier, t.transaction_date) == \
        (2160, "debit", "abhibus1@hdfcbank", NOW)
    assert (t.category, t.subcategory, t.needs_review) == ("Travel", "Buses", False)
    # the ordinary bank alert for the same payment: same reference, not counted again,
    # and later alerts give the account its number instead of opening a second one
    alert = UPI_DEBIT.replace("240.00", "2160.00").replace("100000000001", "100000000009")
    r = ingest_email(db, user.id, EmailMessage("y", "bankalerts@kotak.bank.in", "Alert", alert, NOW))
    assert r["status"] == "duplicate" and db.query(Transaction).count() == 1
    assert db.query(Account).filter_by(institution="kotak").one().mask == "1234"


def test_gateway_upi_id_is_a_business(db, user):
    from app.classification.learn import vector
    from app.ingestion.pipeline import ingest_email
    ingest_email(db, user.id, m(K811_PAID.replace("ABHIBUS", "zebra").replace("abhibus1@", "zebra02.payu@"),
                                "no-reply@kotak.com"))
    assert vector(db.query(Transaction).one()).kind == "business"


def test_kotak811_notices_are_still_ignored():
    for body in ("New login to your Kotak811 App. Not you? Visit https://kapps.kotak.com/FraudPreLogin",
                 "Your Jio Prepaid recharge plan will expire today! Plan price: ₹899"):
        assert classify_message(m(body, "no-reply@kotak.com")) == "ignored"
