"""If money may have moved: never drop the email, never guess. Names are made up."""
from datetime import datetime, timedelta

import pytest

from app.classification.catalogue import shop_in
from app.ingestion.parsers import SKIP_NO_AMOUNT, SKIP_NOTICE, SKIP_OTP, classify, generic
from app.ingestion.parsers.base import EmailMessage, hints_for
from app.ingestion.pipeline import ingest_email
from app.ingestion.senders import is_allowed, unread_bank
from app.crypto import encrypt
from app.models import EmailEvent, Integration, Transaction
from app.processing.ledger import recheck_if_upgraded
from tests.test_gmail_sync import FakeGmail, gmail_msg

NOW = datetime(2026, 12, 15, 10, 0)
FOOTER = (" Never share your OTP, PIN or password with anyone. If the payment failed or was reversed, login at "
          "https://bank.example/login.")


def mail(body, sender="bankalerts@kotak.bank.in", subject="Alert", mid="e1", when=NOW):
    return EmailMessage(mid, sender, subject, body, when)


def upi(name, amount, ref, credit=False, when=NOW):
    verb, prep = ("credited to", "from") if credit else ("debited from", "to")
    return mail(f"Rs.{amount:.2f} has been successfully {verb} your Kotak Bank Account ending 1234 on {when:%d-%m-%Y} "
                f"{prep} {name} under UPI Reference Number (RRN) {ref}.", mid=ref, when=when)


@pytest.fixture
def connected(db, user):
    integ = Integration(user_id=user.id, provider="google", encrypted_refresh_token=encrypt("refresh-xyz"),
                        account_email="asha@example.com", status="connected")
    db.add(integ)
    db.commit()
    return integ


@pytest.fixture
def add(db, user):
    def _add(m):
        db.expire_all()         # answers are written by the API in its own session
        r = ingest_email(db, user.id, m)
        return db.get(Transaction, __import__("uuid").UUID(r["transaction_id"]))
    return _add


# ---------------------------------------------------------------- 1. never dropped

@pytest.mark.parametrize("body", [
    "Rs.500.00 has been debited from your account at ZEBRA STORES.",
    "You have made a payment of INR 500 at ZEBRA STORES.",
    "INR 500 was withdrawn from your account.",
    "Your payment of Rs 500 was successful."])
def test_a_payment_survives_its_help_text(db, user, body):
    for sender in ("alerts@hdfcbank.net", "bankalerts@kotak.bank.in", "alerts@zebra.bank.in"):
        assert classify(mail(body + FOOTER, sender))[0] == "bank_alert"
    r = ingest_email(db, user.id, mail(body + FOOTER, "alerts@zebra.bank.in"))
    t = db.query(Transaction).one()
    assert r["needs_review"] and (t.amount, t.direction, t.status) == (500, "debit", "success")


def test_known_layout_with_otp_footer(db, user):
    m = upi("ZEBRA STORES", 500, "100000000001")
    m.body += FOOTER
    assert ingest_email(db, user.id, m)["status"] == "parsed" and db.query(Transaction).one().status == "success"


@pytest.mark.parametrize("body,why", [
    ("482913 is your OTP for a payment of Rs 1,299 at ZEBRA. Do not share it.", SKIP_OTP),
    ("Your OTP is 482913. Rs 1,299 will be debited from your account.", SKIP_OTP),
    ("New login to your account from a phone.", SKIP_NOTICE),
    ("Your transaction of Rs 500 at ZEBRA is declined.", SKIP_NOTICE),
    ("Our systems will be down on Sunday.", SKIP_NO_AMOUNT)])
def test_real_non_payments_are_still_skipped(body, why):
    for sender in ("alerts@hdfcbank.net", "bankalerts@kotak.bank.in"):
        assert classify(mail(body, sender)) == ("ignored", why)


def test_payment_request_is_not_a_payment_and_direction_is_the_nearest_word():
    assert generic.parse(mail("Rs 700 has been credited to your account. Amount debited earlier: none.")).direction == "credit"
    assert "failed" not in hints_for("Rs 5 paid. If your payment failed, call us") and "failed" in hints_for("Payment failed")


def test_ride_receipt_mentioning_an_otp_is_a_receipt():
    assert classify(mail("Ride OTP 4821. Total Amount ₹39.00", "shoutout@rapido.bike"))[0] == "receipt"
    assert classify(mail("Your OTP is 4821", "noreply@uber.com")) == ("ignored", SKIP_OTP)


# ---------------------------------------------------------------- 2. NEFT, 3. money from shops

def test_neft_is_asked_and_salary_text_is_not(client, db, add):
    neft = "Rs. 50000.00 has been credited to your account **4821 by NEFT from {} on 15-12-26. Ref: {}"
    for name, ref in (("ASHA MEHTA", "A1"), ("ZEBRA LABS PVT LTD", "A2")):
        t = add(mail(neft.format(name, ref), "alerts@hdfcbank.net", mid=ref))
        assert t.needs_review and t.subcategory != "Salary"
    q = {x["counterparty"]: [o["id"] for o in x["suggest"]["options"]] for x in client.get("/api/review").json()}
    by = {k.upper(): v for k, v in q.items()}
    assert by["ZEBRA LABS PVT LTD"][0] == "salary" and {"gift_in", "paid_back"} <= set(by["ASHA MEHTA"][:2])
    tid = next(x["id"] for x in client.get("/api/review").json() if "ZEBRA" in x["counterparty"].upper())
    t = client.post(f"/api/transactions/{tid}/resolve", json={"option": "salary"}).json()["transaction"]
    assert (t["subcategory"], t["accounting_treatment"]) == ("Salary", "income")
    t = add(mail(neft.format("ZEBRA LABS SALARY DEC", "A3"), "alerts@hdfcbank.net", mid="A3"))
    assert (t.subcategory, t.needs_review) == ("Salary", False)


def test_money_from_a_shop(client, db, add):
    add(upi("Flipkart UPI", 899, "200000000001", when=NOW - timedelta(days=3)))
    full = add(upi("Flipkart UPI", 899, "200000000002", credit=True))
    assert (full.transaction_type, full.needs_review) == ("refund", False) and full.related_transaction_id
    friend = add(upi("DEV MEHTA", 25, "200000000009", credit=True))
    client.post(f"/api/transactions/{friend.id}/resolve", json={"option": "paid_back"})
    part = add(upi("Flipkart UPI", 25, "200000000003", credit=True))
    assert part.needs_review and part.accounting_treatment == "unclassified"
    s = client.get("/api/review").json()[0]["suggest"]
    assert [o["id"] for o in s["options"]] == ["cashback", "refund", "income"] and "Refund or cashback" in s["question"]
    t = client.post(f"/api/transactions/{part.id}/resolve", json={"option": "cashback"}).json()["transaction"]
    assert (t["subcategory"], t["accounting_treatment"]) == ("Cashback", "income")
    big = add(upi("Flipkart UPI", 640, "200000000004", credit=True))
    t = client.post(f"/api/transactions/{big.id}/resolve", json={"option": "refund"}).json()["transaction"]
    assert (t["category"], t["accounting_treatment"]) == ("Shopping", "expense_reduction")


def test_shop_cashback_is_learned_after_three(client, add):
    for i in range(4):
        t = add(upi("Flipkart UPI", 20 + i, f"21000000000{i}", credit=True, when=NOW + timedelta(days=i)))
        assert t.needs_review == (i < 3)
        if i < 3:
            client.post(f"/api/transactions/{t.id}/resolve", json={"option": "cashback"})


# ---------------------------------------------------------------- 4. whole shop names

def test_whole_shop_names():
    assert not shop_in("uber", "Huberts Bakery") and not shop_in("uber", "Uberoi Traders")
    assert shop_in("uber", "UBER INDIA") and shop_in("swiggy", "swiggyinstamart") and shop_in("zepto", "zeptonow", joined=True)
    assert shop_in("shar", "sharma stores", own=True)


@pytest.mark.parametrize("name,shop", [("APOLLO TYRES", None), ("APOLLO PHARMACY", "Apollo Pharmacy"),
                                       ("UBEROI TRADERS", None), ("JIOMART RETAIL", None), ("UBER INDIA", "Uber")])
def test_shop_names_on_payments(add, name, shop):
    t = add(upi(name, 500, "300000000001"))
    assert (t.merchant.name if t.merchant else None) == shop


def test_upi_handle_is_not_a_shop(add):
    body = ("Rs. 500.00 has been debited from account **4821 to VPA {} {} on 15-12-26. Your UPI transaction reference "
            "number is {}")
    a = add(mail(body.format("dev.mehta@airtel", "DEV MEHTA", "400000000001"), "alerts@hdfcbank.net", mid="h1"))
    b = add(mail(body.format("zeptonow@hdfcbank", "KIRANAKART", "400000000002"), "alerts@hdfcbank.net", mid="h2"))
    assert a.merchant is None and b.merchant.name == "Zepto"


def test_upgrade_corrects_old_automatic_answers(db, user, add):
    tyres, sal, ok = (add(upi("APOLLO TYRES", 900, "500000000001")), add(upi("ZEBRA LABS PVT LTD", 9000, "500000000002", True)),
                      add(upi("SWIGGY", 200, "500000000003")))
    food = ok.merchant_id
    tyres.classification_source, tyres.merchant_id, tyres.needs_review = "merchant", food, False
    sal.classification_source, sal.subcategory, sal.needs_review = "system", "Salary", False
    db.commit()
    recheck_if_upgraded(db, user.id)
    assert tyres.needs_review and tyres.merchant_id is None and sal.needs_review
    assert ok.merchant_id == food and not ok.needs_review


# ---------------------------------------------------------------- 5. banks and the skipped list

def test_every_official_bank_address_is_read():
    for d in ("hdfcbank.bank.in", "icici.bank.in", "alerts.sbi.bank.in", "indusind.bank.in"):
        assert is_allowed(f"alerts@{d}")
    assert not is_allowed("alerts@fakebank.in") and unread_bank("alerts@idfcfirstbank.com") == "idfcfirstbank.com"
    assert unread_bank("friend@example.com") is None and unread_bank("a@kotak.bank.in") is None


def test_unread_banks_and_skipped_emails_are_shown(client, db, user, connected):
    from app.sync.gmail_sync import sync_user
    connected.history_id = "500"
    db.commit()
    msgs = [gmail_msg("b", "alerts@idfcfirstbank.com", "secret"), gmail_msg("f", "friend@example.com", "hi"),
            gmail_msg("n", "bankalerts@kotak.bank.in", "Our systems will be down", "Maintenance"),
            gmail_msg("o", "bankalerts@kotak.bank.in", "Your OTP is 482913", "482913 is your OTP"),
            gmail_msg("p", "x@swiggy.in", "Big offers", "Sale")]
    fake = FakeGmail(msgs, history=[m["id"] for m in msgs])
    sync_user(db, user, client=fake, now=NOW)
    assert ("b", "full") not in fake.fetched
    ing = client.get("/api/settings").json()["ingestion"]
    assert ing["unread_banks"] == ["idfcfirstbank.com"] and "Kotak" in ing["banks"]
    for e in db.query(EmailEvent):
        e.received_at = datetime.now()
    db.commit()
    rows = {r["gmail_id"]: (r["subject"], r["reason"]) for r in client.get("/api/emails/skipped").json()}
    assert rows == {"n": ("Maintenance", SKIP_NO_AMOUNT), "o": (None, SKIP_OTP)}


def test_wider_bank_list_relists_the_backfill_once(db, user, connected):
    from app.sync.gmail_sync import sync_user
    connected.history_id, connected.last_sync_at = "500", NOW
    db.commit()
    fake = FakeGmail([gmail_msg("i", "alerts@indusind.bank.in", "Rs 500 has been debited from your account")])
    r = sync_user(db, user, client=fake, now=NOW)
    assert r["mode"] == "query" and r["created"] == 1 and "after:2026/11/15" in fake.queries[0]
    assert sync_user(db, user, client=fake, now=NOW)["mode"] == "history"
