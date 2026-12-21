"""Purchase journal: order parsers, item categories and order↔payment matching."""
from datetime import datetime

import pytest

from app.ingestion.parsers import classify_message
from app.ingestion.parsers.base import EmailMessage
from app.ingestion.parsers.orders import detect, parse
from app.ingestion.pipeline import ingest_email
from app.matching.orders import link_manually, match_order
from app.models import Order, OrderItem, Transaction
from app.purchases.categorize import categorize
from tests.fixtures import orders as F

T = datetime(2026, 12, 14, 20, 0)

CASES = [  # fixture, sender, subject, merchant, order ref, total, status, items [(name, qty, line total)]
    (F.NYKAA_HTML, "noreply@nykaa.com", "Your Nykaa order", "Nykaa", "NYK-60012345-778899", 1200.0, "placed",
     [("Minimalist 10% Niacinamide Face Serum 30ml", 1, 599.0), ("Lakme 9to5 Primer + Matte Lipstick - Red Coat", 2, 700.0)]),
    (F.SWIGGY_FOOD, "noreply@swiggy.in", "Your Swiggy order", "Swiggy", "176543210987", 492.0, "delivered",
     [("Paneer Butter Masala", 1, 260.0), ("Garlic Naan", 3, 180.0)]),
    (F.SWIGGY_INSTAMART, "no-reply@swiggy.in", "Instamart order", "Swiggy Instamart", "189900112233", 396.0, "placed",
     [("Amul Taaza Toned Milk 500 ml", 2, 54.0), ("Aashirvaad Whole Wheat Atta 5 kg", 1, 289.0),
      ("Bananas - Robusta 6 pcs", 1, 49.0)]),
    (F.ZOMATO, "noreply@zomato.com", "Your Zomato order", "Zomato", "4455667788", 499.0, "delivered",
     [("Chicken Dum Biryani", 1, 349.0), ("Gulab Jamun", 2, 120.0)]),
    (F.BLINKIT, "noreply@blinkit.com", "Order confirmed", "Blinkit", "ORD71234567", 151.0, "placed",
     [("Mother Dairy Classic Curd 400 g", 1, 35.0), ("Tata Salt Iodised 1 kg", 2, 56.0),
      ("Lays India's Magic Masala Chips 50 g", 3, 60.0)]),
    (F.ZEPTO, "noreply@zeptonow.com", "Order confirmed", "Zepto", "ZP8K2LQ9", 383.0, "placed",
     [("Dove Cream Beauty Bathing Bar 3x100g", 1, 185.0), ("Colgate Strong Teeth Toothpaste 200g", 2, 198.0)]),
    (F.AMAZON, "auto-confirm@amazon.in", "Your Amazon.in order", "Amazon", "402-1234567-7654321", 1539.0, "placed",
     [("boAt Rockerz 255 Pro+ Bluetooth Neckband", 1, 1299.0), ("Classmate Notebook Pack of 6", 1, 240.0)]),
    (F.FLIPKART, "noreply@flipkart.com", "Order Confirmation", "Flipkart", "OD330011223344556677", 3698.0, "placed",
     [("Puma Men's Running Shoes", 1, 2499.0), ("Wildcraft Backpack 30L", 1, 1199.0)]),
    (F.MYNTRA, "updates@myntra.com", "Order confirmed", "Myntra", "1234567-8901234-56", 1248.0, "placed",
     [("Roadster Men Slim Fit Casual Shirt", 1, 899.0), ("HRX Women Running Socks Pack of 3", 1, 349.0)]),
    (F.BOOKMYSHOW, "tickets@bookmyshow.com", "Booking confirmed", "BookMyShow", "TKBM7Q3X9", 770.8, "placed",
     [("Interstellar Re-release — tickets", 2, 700.0)]),
    (F.RAZORPAY, "no-reply@razorpay.com", "Payment successful", "Chai Point Online", "pay_N8x7y6z5W4v3", 450.0,
     "placed", []),
    (F.GENERIC_SHOP, "orders@candleco.in", "Your order", "Candleco", "GS-99231", 1308.0, "placed",
     [("Hand-poured Soy Candle Lavender", 2, 798.0), ("Cotton Table Runner", 1, 450.0)]),
]


def mail(body, sender, subject="Your order", mid="o1", when=T):
    return EmailMessage(mid, sender, subject, body, when)


@pytest.mark.parametrize("body,sender,subject,merchant,ref,total,status,items", CASES,
                         ids=[c[3] for c in CASES])
def test_order_parsers(body, sender, subject, merchant, ref, total, status, items):
    m = mail(body, sender, subject)
    assert classify_message(m) == "order"
    o = parse(m)
    assert (o.merchant, o.order_ref, o.total, o.status) == (merchant, ref, total, status)
    assert [(i.name, i.quantity, i.total_price) for i in o.items] == items
    assert o.confidence >= (0.7 if merchant == "Candleco" else 0.85)


def test_promotions_and_unknown_mail_are_not_orders():
    promo = mail(F.SWIGGY_PROMO, "noreply@swiggy.in", "Treat yourself")
    assert detect(promo) is None and classify_message(promo) == "ignored"
    assert classify_message(mail("See you at the reunion on Saturday!", "friend@example.com", "Hi")) == "ignored"


def test_item_categories():
    assert categorize("Minimalist 10% Niacinamide Face Serum 30ml", "Nykaa")[:2] == ("Beauty", "Skincare")
    assert categorize("Amul Taaza Toned Milk 500 ml", "Swiggy Instamart")[1] == "Dairy & eggs"
    assert categorize("Paneer Butter Masala", "Swiggy")[0] == "Food"
    assert categorize("Puma Men's Running Shoes", "Flipkart")[1] == "Footwear"


def kotak_debit(db, user, mid, amount, payee, when, ref):
    body = (f"Dear Customer,\n\nRs.{amount:.2f} has been successfully debited from your Kotak Bank Account ending 1234 "
            f"on\n{when:%d-%m-%y} to {payee} under UPI Reference Number (RRN) {ref}.\n")
    ingest_email(db, user.id, EmailMessage(mid, "bankalerts@kotak.bank.in", "Alert", body, when))
    return db.query(Transaction).filter_by(bank_reference=ref).one()


def test_order_matches_payment_and_shows_items(client, db, user):
    t = kotak_debit(db, user, "b1", 492, "Swiggy", datetime(2026, 12, 14, 19, 20), "100000000001")
    r = ingest_email(db, user.id, mail(F.SWIGGY_FOOD, "noreply@swiggy.in", "Your Swiggy order"))
    assert r["match_status"] == "matched"
    db.commit()
    detail = client.get(f"/api/transactions/{t.id}").json()
    assert detail["order"]["merchant"] == "Swiggy" and len(detail["order"]["items"]) == 2
    assert detail["order"]["items"][0]["category"] == "Food"
    # the reverse order of arrival works too: order first, payment later
    o2 = ingest_email(db, user.id, mail(F.ZEPTO, "noreply@zeptonow.com", "Order confirmed", "o2",
                                        datetime(2026, 12, 13, 18, 0)))
    assert o2["match_status"] == "unmatched"
    kotak_debit(db, user, "b2", 383, "ZEPTO MARKETPLACE", datetime(2026, 12, 13, 18, 1), "100000000002")
    assert db.query(Order).filter_by(merchant="Zepto").one().match_status == "matched"


def test_wallet_discount_and_weak_matches(db, user):
    # ₹50 paid from a wallet: the bank debit is less than the order total
    kotak_debit(db, user, "b1", 1489, "AMAZON PAY", T, "200000000001")
    r = ingest_email(db, user.id, mail(F.AMAZON, "auto-confirm@amazon.in", "Your Amazon.in order"))
    o = db.get(Order, __import__("uuid").UUID(r["order_id"]))
    assert o.match_status == "matched" and any("less than the order total" in x for x in o.match_reason)
    # payee name says nothing about the shop: only a 'proposed' match, sent to review
    t = kotak_debit(db, user, "b2", 1308, "PAYU PAYMENTS", T, "200000000002")
    r = ingest_email(db, user.id, mail(F.GENERIC_SHOP, "orders@candleco.in", "Your order", "o2"))
    assert r["match_status"] == "proposed"
    db.refresh(t)
    assert t.needs_review


def test_ambiguous_match_goes_to_review_and_never_double_links(client, db, user):
    a = kotak_debit(db, user, "b1", 151, "BLINKIT", datetime(2026, 12, 14, 19, 0), "300000000001")
    b = kotak_debit(db, user, "b2", 151, "BLINKIT", datetime(2026, 12, 14, 21, 0), "300000000002")
    r = ingest_email(db, user.id, mail(F.BLINKIT, "noreply@blinkit.com", "Order confirmed"))
    assert r["match_status"] == "ambiguous"
    db.refresh(a), db.refresh(b)
    assert a.needs_review and b.needs_review
    order = db.query(Order).one()
    assert set(order.details["candidates"]) == {str(a.id), str(b.id)}
    db.commit()
    assert client.get(f"/api/transactions/{a.id}").json()["order_candidates"][0]["id"] == str(order.id)
    # the user picks one
    assert client.put(f"/api/orders/{order.id}/transaction", json={"transaction_id": str(b.id)}).status_code == 200
    # a second order can't claim the same payment
    other = Order(user_id=user.id, merchant="Blinkit", order_ref="X2", order_time=T, total=151, confidence=0.9)
    db.add(other)
    db.commit()
    with pytest.raises(ValueError):
        link_manually(db, other, db.get(Transaction, b.id))
    assert client.put(f"/api/orders/{other.id}/transaction", json={"transaction_id": str(b.id)}).status_code == 409
    assert match_order(db, other) in ("unmatched", "matched")
    assert db.query(Order).filter(Order.transaction_id == b.id).count() == 1


def test_llm_fallback_for_new_layout_from_known_shop(db, user, fake_llm):
    fake = fake_llm({"is_order": True, "merchant": "Blinkit", "order_ref": "55-ABC", "total": 180, "status": "placed",
                     "items": [{"name": "Fresh Paneer 200g", "quantity": 2, "total_price": 180}]})
    r = ingest_email(db, user.id, mail(F.NEW_FORMAT_ORDER, "noreply@blinkit.com", "Order received"))
    assert r.get("llm") in ("ok", "cached") and r["items"] == 1 and len(fake.calls) == 1
    item = db.query(OrderItem).one()
    assert (item.name, item.quantity, item.category) == ("Fresh Paneer 200g", 2, "Groceries")


def test_purchases_api(client, db, user):
    for i, (body, sender, subject, *_rest) in enumerate(CASES[:4]):
        ingest_email(db, user.id, mail(body, sender, subject, f"p{i}", datetime(2026, 12, 10 + i, 12)))
    db.commit()
    r = client.get("/api/purchases", params={"search": "naan"}).json()
    assert r["total"] == 1 and r["items"][0]["merchant"] == "Swiggy"
    assert client.get("/api/purchases", params={"merchant": "Nykaa"}).json()["total"] == 2
    assert client.get("/api/purchases", params={"category": "Beauty", "month": "2026-12"}).json()["total"] == 2
    summary = client.get("/api/purchases/summary", params={"month": "2026-12", "months": 1}).json()
    cats = {c["category"]: c["amount"] for c in summary["categories"]}
    assert cats["Food"] > 0 and cats["Beauty"] == 1299.0
    assert summary["top_items"][0]["name"] == "Lakme 9to5 Primer + Matte Lipstick - Red Coat"


def test_long_order_ref_is_found_again(db, user):
    """order_ref is stored truncated; the lookup must use the same normalisation."""
    from app.ingestion.parsers.orders import ParsedOrder
    from app.purchases.service import record_order
    ref = "ORD-" + "7" * 100
    po = lambda status: ParsedOrder(merchant="Zepto", order_ref=ref, order_time=datetime(2026, 12, 1, 10),
                                    total=500.0, status=status)
    o1, created1 = record_order(db, user.id, po("placed"))
    o2, created2 = record_order(db, user.id, po("delivered"))
    assert created1 and not created2 and o1.id == o2.id and o2.status == "delivered"
