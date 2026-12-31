"""Cash in your pocket: money taken out or paid in at the bank, and what should be left."""
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..clock import now_local
from ..models import Transaction
from ..processing.ledger import add_manual
from ..sync import state

COUNT = "cash_count"
OUT, IN = "cash_withdrawal", "cash_deposit"
SAME_MOVE = timedelta(days=3)       # a move you noted and the bank's own alert for it


def expected(db: Session, user_id) -> dict | None:
    """What should be in your pocket now, starting from the last time you counted."""
    count = state.get(db, user_id, COUNT)
    if not count:
        return None
    at = datetime.fromisoformat(count["at"])
    total = count["amount"]
    for t in db.scalars(select(Transaction).where(Transaction.user_id == user_id, Transaction.status == "success",
                                                  Transaction.transaction_date > at)).unique():
        if t.transaction_type in (OUT, IN):
            total += t.amount if t.transaction_type == OUT else -t.amount
        elif t.payment_method == "cash":
            total += t.amount if t.direction == "credit" else -t.amount
    return {"amount": round(total, 2), "counted_at": count["at"], "counted": count["amount"]}


def set_count(db: Session, user_id, amount: float) -> None:
    state.put(db, user_id, COUNT, {"amount": round(amount, 2), "at": now_local().isoformat()})


def _same(db: Session, user_id, kind: str, amount: float, when: datetime, *conditions) -> Transaction | None:
    return db.scalar(select(Transaction).where(
        Transaction.user_id == user_id, Transaction.transaction_type == kind, Transaction.amount == amount,
        Transaction.transaction_date.between(when - SAME_MOVE, when + SAME_MOVE), *conditions).limit(1))


def move(db: Session, user_id, *, to_cash: bool, amount: float, when: datetime) -> Transaction:
    """Money between bank and pocket that no bank email told Ledger about."""
    kind = OUT if to_cash else IN
    if known := _same(db, user_id, kind, amount, when, Transaction.source_type == "email", Transaction.status == "success"):
        raise ValueError(f"Your bank already reported this on {known.transaction_date:%d %b}")
    label = "Cash withdrawal" if to_cash else "Cash deposit"
    return add_manual(db, user_id, amount=amount, direction="debit" if to_cash else "credit", when=when,
                      description=label, payment_method="bank", category="Transfers", subcategory=label,
                      transaction_type=kind, accounting_treatment="asset_movement")


def sync_noted(db: Session, t: Transaction) -> None:
    """The bank's own record of a move replaces the one you noted; if the payment turns
    out to be something else, yours comes back."""
    if t.source_type != "email":
        return
    for m in db.scalars(select(Transaction).where(
            Transaction.user_id == t.user_id, Transaction.related_transaction_id == t.id,
            Transaction.source_type == "manual", Transaction.status == "superseded",
            Transaction.transaction_type.in_((OUT, IN)))).unique().all():
        if m.transaction_type != t.transaction_type:
            m.status, m.related_transaction_id = "success", None
    if t.transaction_type in (OUT, IN) and t.status == "success" and not db.scalar(select(Transaction.id).where(
            Transaction.related_transaction_id == t.id, Transaction.status == "superseded").limit(1)):
        if noted := _same(db, t.user_id, t.transaction_type, t.amount, t.transaction_date,
                          Transaction.source_type == "manual", Transaction.status == "success"):
            noted.status, noted.related_transaction_id = "superseded", t.id
    db.flush()
