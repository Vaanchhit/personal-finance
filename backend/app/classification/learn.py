"""Learning from your answers in the review queue.

Every transaction is described by a small decision vector (who, how much, when,
what kind of payee). Two things use it:

  rank evidence   Each past answer votes for the outcome you chose, weighted by
                  how alike the two vectors are. This only *orders* the buttons.
  certain()       Fills an answer in without asking, and only when there is no
                  doubt: same payee, same direction, every past answer
                  identical, enough of them, and an amount in the usual range.

Only answers you gave yourself count. Automatic results never feed back in, so
a wrong guess cannot reinforce itself."""
import math
import re
from collections import defaultdict
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import Transaction
from .catalogue import MERCHANTS, shop_in

MIN_ANSWERS_BUSINESS = 3
MIN_ANSWERS_PERSON = 5      # the same friend can mean dinner one day and a loan the next
AMOUNT_SLACK = 1.5          # how far outside the past amounts still counts as usual
HISTORY_LIMIT = 1000

# Need a second fact each time (which bill, who owes what), so never automatic.
ALWAYS_ASK = {"reimbursement", "shared_expense", "loan", "loan_repayment", "flat_expense", "flat_settlement",
              "cash_withdrawal", "cash_deposit", "unknown"}
# One meaning whatever the category.
_TYPE_ONLY = {"reimbursement", "shared_expense", "loan", "loan_repayment", "own_transfer", "gift", "transfer",
              "flat_expense", "flat_settlement", "cash_withdrawal", "cash_deposit"}

WEIGHTS = {"payee": 0.60, "amount": 0.20, "kind": 0.10, "time": 0.06, "weekend": 0.04}
# A UPI ID collected through a payment gateway ('shop.payu@axisbank') belongs to a business.
_GATEWAY = re.compile(r"\b(?:payu|razorpay|rzp|cashfree|billdesk|ccavenue)\b", re.I)
_WORD = re.compile(r"[a-z0-9]+")


def name_key(name: str | None) -> str:
    return " ".join(_WORD.findall((name or "").lower()))


def payee_key(t: Transaction) -> str:
    return name_key(t.counterparty_name or t.counterparty_identifier)


def outcome(t: Transaction) -> tuple:
    """What an answer means. Rides also keep the merchant, so Uber ≠ Rapido."""
    if t.transaction_type in _TYPE_ONLY:
        return (t.transaction_type,)
    return (t.transaction_type, t.category, t.subcategory, t.merchant_id if t.category == "Transport" else None)


@dataclass
class Vector:
    payee: str
    direction: str
    amount: float
    kind: str           # person | business (by name, so your answer does not change it)
    time: int           # 0 night, 1 morning, 2 afternoon, 3 evening
    weekend: bool


def vector(t: Transaction) -> Vector:
    from .engine import _looks_like_person
    when = t.transaction_date
    name = (t.counterparty_name or "").strip(" .,-")
    person = _looks_like_person(name) or (bool(name) and "@" not in name and len(name.split()) == 1)
    if any(shop_in(p, name) for shop in MERCHANTS for p in shop[3]):
        person = False          # 'Flipkart' is one word but nobody's name
    person = person and not _GATEWAY.search(t.counterparty_identifier or "")
    return Vector(payee_key(t), t.direction, float(t.amount), "person" if person else "business",
                  when.hour // 6, when.weekday() >= 5)


def similarity(a: Vector, b: Vector) -> float:
    """0..1. Money in never resembles money out."""
    if a.direction != b.direction:
        return 0.0
    closeness = math.exp(-abs(math.log(max(a.amount, 1) / max(b.amount, 1))))
    return (WEIGHTS["payee"] * (bool(a.payee) and a.payee == b.payee) + WEIGHTS["amount"] * closeness
            + WEIGHTS["kind"] * (a.kind == b.kind) + WEIGHTS["time"] * (a.time == b.time)
            + WEIGHTS["weekend"] * (a.weekend == b.weekend))


def _answers(user_id):
    return select(Transaction).where(Transaction.user_id == user_id, Transaction.classification_source == "manual",
                                     Transaction.source_type == "email", Transaction.status == "success")


def history(db: Session, user_id) -> list[tuple[Vector, Transaction]]:
    rows = db.scalars(_answers(user_id).order_by(Transaction.transaction_date.desc()).limit(HISTORY_LIMIT)).unique()
    return [(vector(p), p) for p in rows]


def evidence(t: Transaction, past: list[tuple[Vector, Transaction]]) -> dict[tuple, dict]:
    """outcome → {score, same: answers for this payee, example}. Squaring the
    similarity lets one answer for the same payee outweigh several lookalikes."""
    v = vector(t)
    out: dict = defaultdict(lambda: {"score": 0.0, "same": 0, "example": None})
    for pv, p in past:
        if p.id == t.id or not (s := similarity(v, pv)):
            continue
        e = out[outcome(p)]
        e["score"] += s * s
        e["same"] += bool(v.payee) and pv.payee == v.payee
        e["example"] = e["example"] or p
    return dict(out)


def certain(db: Session, t: Transaction) -> tuple[Transaction, int] | None:
    """(a past answer to copy, how many agreed), or None when there is any doubt."""
    if not t.counterparty_name:
        return None
    v = vector(t)
    if v.kind == "person" and len(v.payee.split()) < 2:
        return None         # 'ANU' could be anyone
    past = [p for p in db.scalars(_answers(t.user_id).where(
        Transaction.direction == t.direction, Transaction.id != t.id,
        func.lower(Transaction.counterparty_name) == t.counterparty_name.lower())
        .order_by(Transaction.transaction_date.desc())).unique()]
    if len(past) < (MIN_ANSWERS_PERSON if v.kind == "person" else MIN_ANSWERS_BUSINESS):
        return None
    if len({outcome(p) for p in past}) != 1 or past[0].transaction_type in ALWAYS_ASK:
        return None
    amounts = [float(p.amount) for p in past]
    if not min(amounts) / AMOUNT_SLACK <= v.amount <= max(amounts) * AMOUNT_SLACK:
        return None
    return past[0], len(past)
