from datetime import datetime, timedelta

from app.cash.parser import parse_items
from app.cash.service import handle_message
from app.ingestion.parsers.base import EmailMessage
from app.ingestion.pipeline import ingest_email
from app.intelligence.analytics import ledger, totals
from app.models import ClassificationRule, Receipt, Subscription, Transaction
from app.subscriptions.detector import detect

T0 = datetime(2026, 12, 10, 9, 0)
_n = [0]


def send(db, user, body, when=T0, sender="alerts@hdfcbank.net", mid=None):
    _n[0] += 1
    return ingest_email(db, user.id, EmailMessage(mid or f"t{_n[0]}", sender, "Alert", body, when))


def upi_debit(amount, vpa, name, when, ref):
    return (f"Rs.{amount:.2f} has been debited from account **4821 to VPA {vpa} {name} on {when:%d-%m-%y}. "
            f"Your UPI transaction reference number is {ref}.")


def get(db, r):
    return db.get(Transaction, __import__("uuid").UUID(r["transaction_id"]))


def test_dedup_by_message_and_reference(db, user):
    body = upi_debit(450, "zomato.order@hdfcbank", "ZOMATO", T0, "111111111111")
    assert send(db, user, body, mid="same")["status"] == "parsed"
    assert send(db, user, body, mid="same")["status"] == "duplicate"          # same email twice
    assert send(db, user, body, mid="resent")["status"] == "duplicate"        # same txn, new email
    assert db.query(Transaction).count() == 1


def test_merchant_classification_and_evidence(db, user):
    t = get(db, send(db, user, upi_debit(450, "zomato.order@hdfcbank", "ZOMATO", T0, "1")))
    assert (t.category, t.subcategory, t.accounting_treatment) == ("Food", "Food delivery", "expense")
    assert t.confidence >= 0.9 and not t.needs_review and t.classification_reason
    assert "debited" in t.raw_description


def test_semantics_transfers_are_not_expenses(db, user):
    own = get(db, send(db, user, upi_debit(10000, "me.savings@okicici", "SELF", T0, "2")))
    cred = get(db, send(db, user, upi_debit(20000, "cred.club@axisb", "CRED CLUB", T0, "3")))
    sip = get(db, send(db, user, upi_debit(5000, "iccl.groww@validicici", "ICCL MUTUAL FUND SIP", T0, "4")))
    atm = get(db, send(db, user, "Rs. 2000 withdrawn at SBI ATM X from A/cX3311 on 10Dec26.",
                       sender="cbssbi.cas@alerts.sbi.co.in"))
    assert own.accounting_treatment == "asset_movement" and own.transaction_type == "own_transfer"
    assert cred.accounting_treatment == "liability_movement"
    assert sip.accounting_treatment == "asset_movement" and sip.transaction_type == "investment"
    assert atm.transaction_type == "cash_withdrawal"
    tot = totals(ledger(db, user.id, T0 - timedelta(days=1), T0 + timedelta(days=1)))
    assert tot["gross_expenditure"] == 0


def test_unknown_person_goes_to_review(db, user):
    t = get(db, send(db, user, upi_debit(500, "rahul.s@okaxis", "RAHUL S", T0, "5")))
    assert t.needs_review and t.accounting_treatment == "unclassified"
    assert "share of dinner, a loan, or a personal transfer" in t.review_prompt


def test_reversal_cancels_original(db, user):
    orig = get(db, send(db, user, upi_debit(300, "swiggy.stores@icici", "SWIGGY", T0, "777")))
    rev = get(db, send(db, user, "Rs.300.00 is successfully credited to your account **4821 by VPA "
                       f"swiggy.stores@icici SWIGGY on {T0:%d-%m-%y}. Your UPI transaction reference number is 778. "
                       "Reversal of failed txn.", when=T0 + timedelta(hours=2)))
    db.refresh(orig)
    assert rev.transaction_type == "reversal" and orig.status == "reversed"
    assert totals(ledger(db, user.id, T0 - timedelta(days=1), T0 + timedelta(days=1)))["gross_expenditure"] == 0


def test_receipt_matching_either_order_and_once_only(db, user):
    # debit first, receipt later
    r1 = send(db, user, upi_debit(45, "captain1@ybl", "SURESH", T0, "9"))
    assert get(db, r1).needs_review
    send(db, user, "Total Amount ₹42.00 Paid via UPI", when=T0 + timedelta(minutes=5), sender="shoutout@rapido.bike")
    t = get(db, r1)
    db.refresh(t)
    assert (t.category, t.classification_source, t.amount) == ("Transport", "receipt", 45.0)
    assert any("Receipt fare: ₹42" in r for r in t.classification_reason)
    # receipt first, then two candidate debits → only one can take it, second is ambiguous
    send(db, user, "Total Amount ₹60.00", when=T0 + timedelta(hours=3), sender="shoutout@rapido.bike")
    send(db, user, upi_debit(62, "captain2@ybl", "RAVI", T0, "10"), when=T0 + timedelta(hours=3, minutes=1))
    assert db.query(Receipt).filter_by(match_status="matched").count() == 2


def test_out_of_tolerance_not_matched(db, user):
    send(db, user, "Total Amount ₹30.00", when=T0, sender="shoutout@rapido.bike")
    t = get(db, send(db, user, upi_debit(45, "captain3@ybl", "IMRAN", T0, "11")))
    assert t.classification_source == "people" and t.needs_review


def test_rule_takes_priority(db, user):
    db.add(ClassificationRule(user_id=user.id, match_field="counterparty_identifier", match_value="landlord@oksbi",
                              set_category="Housing", set_subcategory="Rent", set_transaction_type="bill",
                              set_accounting_treatment="expense"))
    db.commit()
    t = get(db, send(db, user, upi_debit(22000, "landlord@oksbi", "LANDLORD", T0, "12")))
    assert (t.subcategory, t.classification_source, t.needs_review, t.fixed_or_variable) == ("Rent", "rule", False, "fixed")


def test_subscription_detection_and_price_increase(db, user):
    for i, amt in enumerate([119, 119, 139]):
        d = T0 - timedelta(days=30 * (2 - i))
        send(db, user, f"Thank you for using your HDFC Bank Credit Card ending 5678 for Rs {amt}.00 at SPOTIFY INDIA "
                       f"on {d:%d-%m-%Y %H:%M:%S}. Authorization code:- 12345{i}", when=d)
    detect(db, user.id)
    s = db.query(Subscription).one()
    assert (s.name, s.cadence, s.amount, s.previous_amount) == ("Spotify", "monthly", 139.0, 119.0)


def test_repeated_friend_transfers_are_not_subscriptions(db, user):
    for i in range(4):
        d = T0 - timedelta(days=30 * i)
        send(db, user, upi_debit(500, "friend@okaxis", "FRIEND", d, f"20{i}"), when=d)
    detect(db, user.id)
    assert db.query(Subscription).count() == 0


def test_cash_parsing_and_conversation(db, user):
    items = parse_items("₹80 auto, ₹150 lunch and ₹40 chai")
    assert [(i.description, i.amount, i.category) for i in items] == [
        ("auto", 80, "Transport"), ("lunch", 150, "Food"), ("chai", 40, "Food")]
    reply = handle_message(db, user.id, "₹80 auto, ₹150 lunch and ₹40 chai")
    assert "I've recorded ₹270" in reply and reply.endswith("Anything else?")
    assert handle_message(db, user.id, "No, that's it.").startswith("Thanks")
    assert db.query(Transaction).filter_by(payment_method="cash").count() == 3
