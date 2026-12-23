"""Subscription detection from payment patterns and mandates.

Only merchant payments are considered — repeated transfers to friends are not
subscriptions. Mandates (permission to collect) and subscriptions (an ongoing
service) are stored separately; a mandate can corroborate a subscription."""
from collections import defaultdict
from datetime import timedelta
from statistics import median

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..classification.catalogue import shop_in
from ..models import Mandate, Merchant, Subscription, Transaction
from ..clock import now_local

CADENCES = {"monthly": (30.4, 5), "quarterly": (91.3, 10), "annual": (365.0, 20)}
MONTHLY_FACTOR = {"monthly": 1.0, "quarterly": 1 / 3, "annual": 1 / 12}


def _cadence(intervals: list[float]) -> str | None:
    if not intervals:
        return None
    med = median(intervals)
    for name, (days, tol) in CADENCES.items():
        if abs(med - days) <= tol and all(abs(i - days) <= tol * 2 for i in intervals):
            return name
    return None


def detect(db: Session, user_id) -> dict:
    txns = db.scalars(select(Transaction).where(
        Transaction.user_id == user_id, Transaction.direction == "debit",
        Transaction.accounting_treatment.in_(("expense", "adjustment")),
        Transaction.status.in_(("success", "failed"))).order_by(Transaction.transaction_date)).all()
    by_key: dict = defaultdict(list)
    for t in txns:
        if t.merchant_id:
            by_key[("merchant", t.merchant_id)].append(t)
        elif t.person_id and t.transaction_type in ("bill", "subscription"):
            # e.g. rent paid to a landlord: a recurring commitment, but never inferred
            # from ordinary transfers to friends — only from a bill-type rule/correction
            by_key[("person", t.person_id)].append(t)

    found = updated = 0
    for (kind, key_id), items in by_key.items():
        paid = [t for t in items if t.status == "success"]
        if len(paid) < 2:
            continue
        merchant: Merchant | None = paid[0].merchant if kind == "merchant" else None
        merchant_id = key_id if kind == "merchant" else None
        name = merchant.name if merchant else (f"{paid[-1].subcategory or 'Payment'} — {paid[-1].person.name}")
        is_known_recurring = (merchant.is_subscription_merchant if merchant else True)
        # cluster by amount so one-off orders at the same merchant don't pollute the series
        recent = paid[-1].amount
        series = [t for t in paid if abs(t.amount - recent) <= max(0.25 * recent, 50)
                  or t.transaction_type == "subscription"]
        if len(series) < (2 if is_known_recurring else 3):
            continue
        intervals = [(b.transaction_date - a.transaction_date).days for a, b in zip(series, series[1:])]
        cadence = _cadence(intervals)
        if not cadence:
            continue
        last = series[-1]
        # the most recent amount that differs from today's: a price change
        prev_amount = next((t.amount for t in reversed(series) if abs(t.amount - last.amount) >= 1), None)
        conf = min(0.97, 0.6 + 0.1 * len(series) + (0.15 if is_known_recurring else 0))
        failures = [t for t in items if t.status == "failed" and t.transaction_date > last.transaction_date]
        sub = db.scalar(select(Subscription).where(Subscription.user_id == user_id, (
            Subscription.merchant_id == merchant_id) if merchant_id else (Subscription.name == name)))
        if not sub:
            sub = Subscription(user_id=user_id, merchant_id=merchant_id, name=name,
                               detection_source="pattern")
            db.add(sub)
            found += 1
        else:
            updated += 1
        sub.cadence = cadence
        sub.previous_amount = prev_amount
        sub.amount = last.amount
        sub.last_charged_at = last.transaction_date
        sub.next_expected_at = last.transaction_date + timedelta(days=CADENCES[cadence][0])
        sub.confidence = round(conf, 2)
        sub.evidence_transaction_ids = [str(t.id) for t in series[-6:]]
        sub.failed_attempts = len(failures)
        if failures:
            sub.status = "failing"
        elif sub.status == "failing":
            sub.status = "active"
        if sub.status == "active" and sub.next_expected_at < now_local() - timedelta(days=CADENCES[cadence][1] * 3):
            sub.status = "cancelled"   # stopped charging: likely cancelled
        mandate = merchant_id and db.scalar(select(Mandate).where(Mandate.user_id == user_id,
                                                                  Mandate.merchant_id == merchant_id))
        if mandate:
            sub.mandate_id = mandate.id
            sub.detection_source = "pattern+mandate"
        for t in series:
            if t.transaction_type == "purchase":
                t.transaction_type = "subscription"
    db.flush()
    return {"new": found, "updated": updated}


def monthly_equivalent(sub: Subscription) -> float:
    return round(sub.amount * MONTHLY_FACTOR[sub.cadence], 2)


def link_mandate_merchant(db: Session, mandate: Mandate) -> None:
    """Only the user's own merchants and the global master are candidates;
    the user's own win over global ones."""
    payee = (mandate.payee or "").lower()
    rows = db.scalars(select(Merchant).where((Merchant.user_id == mandate.user_id) | (Merchant.user_id.is_(None)))
                      .order_by(Merchant.user_id.is_(None), Merchant.name)).all()
    for m in rows:
        if any(shop_in(p, payee, m.user_id is not None) for p in m.patterns) or m.name.lower() in payee:
            mandate.merchant_id = m.id
            return
