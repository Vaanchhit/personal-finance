"""Order ↔ bank transaction reconciliation.

A debit is a strong candidate when its payee looks like the merchant
('NYKAA E RETAIL' ↔ Nykaa) and the amount fits: equal within
ORDER_AMOUNT_TOLERANCE, or lower by up to ORDER_WALLET_TOLERANCE_PCT when a
wallet balance or coupon paid part of it. Time window: ±3h around an order
confirmation; up to 48h before a delivery email. One strong candidate →
matched. Several → ambiguous (review; nothing is linked). With no merchant
evidence, a single exact-amount debit within 3h is only *proposed* and the
transaction goes to review. A transaction is never linked to two orders."""
import re
from datetime import datetime, timedelta
from difflib import SequenceMatcher

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..classification.engine import _BUSINESS_WORDS, apply_classification, inr
from ..config import get_settings
from ..models import Order, Transaction
from ..clock import now_local

GENERIC_WORDS = _BUSINESS_WORDS | {"online", "e", "the", "www", "com", "in", "order", "orders", "razorpay"}


def merchant_tokens(name: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9]+", name.lower()) if len(w) >= 3 and w not in GENERIC_WORDS]


def merchant_score(order: Order, t: Transaction) -> float:
    tokens = merchant_tokens(order.merchant)
    if not tokens:
        return 0.0
    if t.merchant and set(tokens) & set(merchant_tokens(t.merchant.name)):
        return 1.0
    hay = f" {t.counterparty_name or ''} {t.counterparty_identifier or ''} {t.raw_description or ''} ".lower()
    if tokens[0] in hay:
        return 0.9
    if any(tok in hay for tok in tokens):
        return 0.8
    name = (t.counterparty_name or "").lower()
    return round(SequenceMatcher(None, " ".join(tokens), " ".join(merchant_tokens(name))).ratio(), 2) if name else 0.0


def _window(order: Order) -> tuple[datetime, datetime]:
    if order.status == "delivered":
        return order.order_time - timedelta(hours=48), order.order_time + timedelta(hours=1)
    return order.order_time - timedelta(hours=3), order.order_time + timedelta(hours=3)


def candidates(db: Session, order: Order) -> list[dict]:
    s = get_settings()
    start, end = _window(order)
    taken = select(Order.transaction_id).where(Order.user_id == order.user_id, Order.transaction_id.is_not(None))
    rows = db.scalars(select(Transaction).where(
        Transaction.user_id == order.user_id, Transaction.direction == "debit", Transaction.status == "success",
        Transaction.transaction_date.between(start, end), Transaction.source_type.in_(("email", "statement")),
        Transaction.id.not_in(taken))).unique().all()
    out = []
    for t in rows:
        diff = round(t.amount - order.total, 2)
        exact = abs(diff) <= s.order_amount_tolerance
        wallet = -order.total * s.order_wallet_tolerance_pct / 100 <= diff < -s.order_amount_tolerance
        if not (exact or wallet):
            continue
        hours = abs((t.transaction_date - order.order_time).total_seconds()) / 3600
        out.append({"txn": t, "diff": diff, "exact": exact, "hours": round(hours, 1),
                    "merchant": merchant_score(order, t)})
    return out


def _link(db: Session, order: Order, c: dict, status: str, confidence: float, reasons: list[str]) -> None:
    order.transaction_id, order.match_status = c["txn"].id, status
    order.match_confidence, order.match_reason = round(confidence, 2), reasons
    db.flush()
    apply_classification(db, c["txn"])


def _reasons(order: Order, c: dict) -> list[str]:
    t = c["txn"]
    r = [f"{order.merchant} order {order.order_ref} for {inr(order.total)}",
         f"Bank debit {inr(t.amount)}, {c['hours']:.1f}h from the order email"]
    if c["diff"] and not c["exact"]:
        r.append(f"Debit is {inr(-c['diff'])} less than the order total (wallet, coupon or credits)")
    if c["merchant"] >= 0.8:
        r.append(f"Payee '{t.counterparty_name or t.counterparty_identifier}' matches {order.merchant}")
    return r


def match_order(db: Session, order: Order, now: datetime | None = None) -> str:
    now = now or now_local()
    if order.transaction_id or order.status == "cancelled" or order.total is None:
        return order.match_status
    found = candidates(db, order)
    strong = [c for c in found if c["merchant"] >= 0.8]
    if len(strong) > 1:
        exact = [c for c in strong if c["exact"]]
        strong = exact if len(exact) == 1 else strong
    if len(strong) == 1:
        c = strong[0]
        conf = 0.95 - 0.01 * min(c["hours"], 10) - (0.05 if not c["exact"] else 0)
        _link(db, order, c, "matched", conf, _reasons(order, c))
    elif len(strong) > 1:
        _ambiguous(order, strong)
    else:
        weak = [c for c in found if abs(c["diff"]) <= 1 and c["hours"] <= 3]
        if len(weak) == 1:
            c = weak[0]
            _link(db, order, c, "proposed", 0.7,
                  _reasons(order, c) + ["Matched on amount and time only; the payee name doesn't say "
                                        f"{order.merchant}"])
        elif len(weak) > 1:
            _ambiguous(order, weak)
        elif now - order.created_at > timedelta(hours=get_settings().order_retry_hours):
            order.match_status = "expired"
    return order.match_status


def _ambiguous(order: Order, cands: list[dict]) -> None:
    order.match_status = "ambiguous"
    order.details = {**(order.details or {}), "candidates": [str(c["txn"].id) for c in cands]}
    for c in cands:
        t = c["txn"]
        t.needs_review = True
        t.review_prompt = (f"A {order.merchant} order for {inr(order.total)} at {order.order_time:%d %b %H:%M} could "
                           f"match {len(cands)} payments. Is this the one?")


def run_order_matching(db: Session, user_id) -> dict:
    pending = db.scalars(select(Order).where(Order.user_id == user_id,
                                             Order.match_status.in_(("unmatched", "ambiguous")))).all()
    stats: dict[str, int] = {}
    for o in pending:
        status = match_order(db, o)
        stats[status] = stats.get(status, 0) + 1
    return stats


def link_manually(db: Session, order: Order, t: Transaction | None) -> None:
    """User confirmed (or removed) the link from the dashboard."""
    previous = db.get(Transaction, order.transaction_id) if order.transaction_id else None
    if t is None:
        order.transaction_id, order.match_status, order.match_confidence = None, "rejected", None
        order.match_reason = ["Link removed by you"]
        db.flush()
        if previous:
            apply_classification(db, previous)
        return
    other = db.scalar(select(Order).where(Order.transaction_id == t.id, Order.id != order.id))
    if other:
        raise ValueError(f"That payment is already linked to {other.merchant} order {other.order_ref}")
    order.transaction_id, order.match_status, order.match_confidence = t.id, "matched", 0.99
    order.match_reason = ["Linked by you"]
    db.flush()
    for txn in {t, previous} - {None}:
        apply_classification(db, txn)
