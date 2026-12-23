"""Rapido's booking-history receipt (HTML only, "Selected Price"). Names and places are made up."""
from datetime import datetime, timedelta

import pytest

from app.crypto import encrypt
from app.ingestion.parsers import PARSER_VERSION, receipts
from app.ingestion.parsers.base import EmailMessage
from app.models import EmailEvent, Integration, Receipt, Transaction
from app.sync import state
from app.sync.gmail_sync import PARSER_KEY, sync_user
from tests.test_gmail_sync import FakeGmail, gmail_msg

NOW = datetime(2026, 12, 15, 10, 0)
SENDER = "No-Reply-invoices@rapido.bike"
PAGE = """<!-- usage: receipt for auto orders -->
<!DOCTYPE html><html><head><title>Booking History</title><style>.x { width: 595px; }</style></head><body>
<div><div>Ride ID</div><div> RD100 </div></div><div><div>Driver name</div><div> Dev Mehta </div></div>
<div><div>Time of Ride</div><div> Dec 15th 2026, 9:46 AM </div></div>
<div>Selected Price</div><div><div>%s
 </div></div>
<table><td><img src="p.png" /></td><td><div> Gate 1, Lake Road, Pune, 411001, India </div></td></table><br>
<table><td><img src="d.png" /></td><td><div> 12/3, Hill Street, Pune, 411002, India </div></td></table>
<p>Rapido does not collect any fee/commission from
 passengers. *Selected Price refers to the initial price decided between User and Drivers from the estimated price
 range</p></body></html>"""


def ride(price="₹ 39", body=PAGE):
    return EmailMessage("r1", SENDER.lower(), "Your trip with Rapido", body % price, NOW)


@pytest.mark.parametrize("price,fare", [("₹ 39", 39.0), ("₹ 1,113.50", 1113.5), ("&#8377;&nbsp;39", 39.0)])
def test_selected_price_is_read(price, fare):
    r = receipts.parse(ride(price))
    assert (r.provider, r.fare, r.receipt_time) == ("rapido", fare, NOW)
    assert r.details["pickup"] == "Gate 1, Lake Road, Pune, 411001, India"
    assert r.details["drop"] == "12/3, Hill Street, Pune, 411002, India"


def test_footer_is_never_a_price_or_a_place():
    assert receipts.parse(ride("")) is None
    no_places = PAGE.replace(", India", "")
    assert set(receipts.parse(ride(body=no_places)).details) == {"subject"}


def test_the_amount_paid_wins_over_the_agreed_price():
    assert receipts.parse(ride("₹ 39</div><div>Total ₹ 42.00")).fare == 42.0


def test_missed_receipt_is_read_again_once_and_names_the_ride(db, user):
    db.add(Integration(user_id=user.id, provider="google", encrypted_refresh_token=encrypt("refresh-xyz"),
                       account_email="asha@example.com", status="connected", history_id="500", last_sync_at=NOW))
    old = NOW - timedelta(days=1)
    for mid, sender, status, kind in (("r1", SENDER.lower(), "failed", "receipt"),
                                      ("s1", "shop@example.com", "failed", "order")):
        db.add(EmailEvent(user_id=user.id, provider="gmail", message_id=mid, sender=sender, status=status,
                          message_kind=kind, attempts=3, received_at=old))
    state.put(db, user.id, PARSER_KEY, {"version": PARSER_VERSION - 1})
    db.commit()
    bank = gmail_msg("b1", "bankalerts@kotak.bank.in",
                     "Rs.39.00 has been successfully debited from your Kotak Bank Account ending 1234 on "
                     f"{NOW:%d-%m-%Y} to DEV . under UPI Reference Number (RRN) 200000000039.")
    fake = FakeGmail([gmail_msg("r1", SENDER, PAGE % "₹ 39"), bank], history=["b1"])
    sync_user(db, user, client=fake, now=NOW)
    db.expire_all()
    assert db.query(EmailEvent).filter_by(message_id="r1").one().status == "parsed"
    assert ("s1", "full") not in fake.fetched
    t = db.query(Transaction).one()
    assert (t.amount, t.category, t.subcategory, t.needs_review) == (39.0, "Transport", "Ride-hailing", False)
    assert db.query(Receipt).one().match_status == "matched"
    sync_user(db, user, client=fake, now=NOW)
    assert fake.fetched.count(("r1", "full")) == 1
