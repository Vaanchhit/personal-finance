"""Transport reconciliation: link ride receipts to bank debits.

Rules: debit only, close in time, bank amount within tolerance of the fare,
recognised provider, a receipt is matched at most once. One candidate →
matched; several → ambiguous (review). Unmatched receipts are retried until
receipt_retry_hours have passed, since receipts and alerts arrive out of order.
The ledger keeps the bank outflow as the amount; the fare is metadata."""
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..classification.engine import apply_classification
from ..config import get_settings
from ..models import Receipt, Transaction, TransactionMatch
from ..clock import now_local

PROVIDERS = {"uber", "rapido", "ola"}


def candidates(db: Session, r: Receipt) -> list[tuple[Transaction, float, float]]:
    s = get_settings()
    window = timedelta(minutes=s.receipt_time_window_minutes)
    already = select(TransactionMatch.transaction_id).where(TransactionMatch.status != "rejected")
    rows = db.scalars(select(Transaction).where(
        Transaction.user_id == r.user_id, Transaction.direction == "debit", Transaction.status == "success",
        Transaction.transaction_date.between(r.receipt_time - window, r.receipt_time + window),
        Transaction.id.not_in(already), Transaction.classification_source != "manual")).all()
    out = []
    for t in rows:
        diff = round(t.amount - r.fare, 2)
        if abs(diff) <= s.receipt_amount_tolerance:
            minutes = abs((t.transaction_date - r.receipt_time).total_seconds()) / 60
            out.append((t, diff, minutes))
    return out


def match_receipt(db: Session, r: Receipt) -> str:
    if r.provider not in PROVIDERS or r.match_status == "matched":
        return r.match_status
    found = candidates(db, r)
    if len(found) == 1:
        t, diff, minutes = found[0]
        conf = round(max(0.8, 0.95 - 0.01 * minutes - 0.01 * abs(diff)), 2)
        db.add(TransactionMatch(transaction_id=t.id, receipt_id=r.id, amount_difference=diff,
                                minutes_apart=round(minutes, 1), confidence=conf, status="confirmed"))
        r.match_status = "matched"
        db.flush()
        apply_classification(db, t)
    elif len(found) > 1:
        r.match_status = "ambiguous"
        for t, _, _ in found:
            t.needs_review = True
            t.review_prompt = (f"A {r.provider.title()} receipt for ₹{r.fare:,.0f} at {r.receipt_time:%H:%M} could "
                               f"match {len(found)} payments. Is this one the ride?")
    elif now_local() - (r.created_at or r.receipt_time) > timedelta(hours=get_settings().receipt_retry_hours):
        r.match_status = "expired"
    return r.match_status


def run_matching(db: Session, user_id) -> dict:
    pending = db.scalars(select(Receipt).where(
        Receipt.user_id == user_id, Receipt.match_status.in_(("unmatched", "ambiguous")))).all()
    stats: dict[str, int] = {}
    for r in pending:
        status = match_receipt(db, r)
        stats[status] = stats.get(status, 0) + 1
    return stats


def confirm_match(db: Session, transaction: Transaction, receipt: Receipt) -> None:
    """User resolved an ambiguous match from the review queue."""
    diff = round(transaction.amount - receipt.fare, 2)
    minutes = abs((transaction.transaction_date - receipt.receipt_time).total_seconds()) / 60
    db.add(TransactionMatch(transaction_id=transaction.id, receipt_id=receipt.id, amount_difference=diff,
                            minutes_apart=round(minutes, 1), confidence=0.99, status="confirmed"))
    receipt.match_status = "matched"
    db.flush()
    apply_classification(db, transaction)
