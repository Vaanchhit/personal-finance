"""The flat you share: what you buy for it, what flatmates buy for you, and who owes whom.

Only your own share is your spending. The flat works like a small account of its own
(payment_method 'flat'), so every total and category is right without special cases:

  you paid ₹400 for four     the bank payment stays ₹400, and a ₹300 'flat_share' credit takes
                             the others' part off in the same category
  a flatmate paid ₹400       a ₹100 'flat_share' debit: your spending, though no bank saw it
  settling up                'flat_settlement', a movement between you, never spending again

Who shares each item is kept with it (sync_state 'flat:<payment id>'), so someone moving in
or out later never rewrites the past."""
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from .classification.catalogue import FIXED_CATEGORIES, MERCHANTS, shop_in
from .classification.learn import name_key
from .clock import now_local
from .models import Person, SyncState, Transaction
from .sync import state

KEY, ITEM = "flat", "flat:"
METHOD = "flat"
EXPENSE, SHARE, SETTLEMENT = "flat_expense", "flat_share", "flat_settlement"
OWN = "flat_own"                # payments you said were only yours, so they are not offered again
KINDS: dict[str, tuple[str, str, str]] = {
    "groceries": ("Groceries", "Food", "Groceries"), "household": ("Household things", "Housing", "Household"),
    "househelp": ("Househelp", "Housing", "Househelp"), "food": ("Food", "Food", "Restaurants"),
    "electricity": ("Electricity", "Bills & Utilities", "Electricity"),
    "internet": ("Internet", "Bills & Utilities", "Internet"), "gas": ("Gas", "Bills & Utilities", "Gas"),
    "rent": ("Rent", "Housing", "Rent"), "maintenance": ("Maintenance", "Housing", "Maintenance"),
}
LIKELY = {("Food", "Groceries"), ("Bills & Utilities", "Electricity"), ("Bills & Utilities", "Internet"),
          ("Bills & Utilities", "Gas"), ("Housing", "Rent"), ("Housing", "Maintenance"), ("Housing", "Household"),
          ("Housing", "Househelp")}


# ------------------------------------------------------------------ who and what

def members(db: Session, user_id) -> list[Person]:
    ids = state.get(db, user_id, KEY).get("members", [])
    if not ids:
        return []
    found = {str(p.id): p for p in db.scalars(select(Person).where(Person.user_id == user_id)) if str(p.id) in ids}
    return [found[i] for i in ids if i in found]


def always(db: Session, user_id) -> list[dict]:
    """[{name, kind}]: payees whose every payment is for the flat, because you said so."""
    return state.get(db, user_id, KEY).get("always", [])


def save(db: Session, user_id, people: list[Person], payees: list[dict]) -> None:
    seen = {name_key(p["name"]): p for p in payees if name_key(p["name"])}
    state.put(db, user_id, KEY, {"members": [str(p.id) for p in people], "always": list(seen.values())})


def _written_by_you(t: Transaction) -> bool:
    return t.source_type in ("cash", "whatsapp", "manual")


def always_for(db: Session, t: Transaction) -> dict | None:
    """The payee you marked, when this payment is certainly to them. A longer or shorter
    bank name could be somebody else, so a person must match in full."""
    if t.direction != "debit" or t.payment_method == METHOD:
        return None
    payees = always(db, t.user_id)
    if not payees or not members(db, t.user_id):
        return None
    paid = t.counterparty_name or ""
    for p in payees:
        key = name_key(p["name"])
        shop = next((m for m in MERCHANTS if name_key(m[0]) == key), None)
        if (key == name_key(paid)
                or (shop and any(shop_in(x, paid) for x in shop[3]))
                or (_written_by_you(t) and f" {key} " in f" {name_key(paid)} ")):
            return p
    return None


# ------------------------------------------------------------------ splitting your payments

def _companion(db: Session, t: Transaction) -> Transaction | None:
    return db.scalar(select(Transaction).where(Transaction.user_id == t.user_id, Transaction.fingerprint == f"flat:{t.id}"))


def _account(db: Session, user_id):
    from .processing.ledger import resolve_account
    return resolve_account(db, user_id, "flat", None, METHOD, "wallet")


def _row(db: Session, user_id, *, fingerprint: str, direction: str) -> Transaction:
    acct = _account(db, user_id)
    c = Transaction(user_id=user_id, account_id=acct.id, source_type="manual", fingerprint=fingerprint, amount=0,
                    direction=direction, payment_method=METHOD, transaction_type=SHARE, status="success", confidence=1.0,
                    accounting_treatment="expense" if direction == "debit" else "expense_reduction",
                    classification_source="manual" if direction == "debit" else "system", needs_review=False, raw_description="", classification_reason=[],
                    transaction_date=now_local())
    c.account = acct
    db.add(c)
    return c


def split(db: Session, t: Transaction) -> None:
    """Take the flatmates' part of this payment off your spending. Safe to call again."""
    saved = state.get(db, t.user_id, f"{ITEM}{t.id}")
    who = saved.get("with") or [str(p.id) for p in members(db, t.user_id)]
    if not who:
        raise ValueError("Add your flatmates on the Flat page first")
    if t.direction != "debit" or t.payment_method == METHOD:
        raise ValueError("Only a payment you made can be split with the flat")
    back = sum(r.amount for r in db.scalars(select(Transaction).where(
        Transaction.user_id == t.user_id, Transaction.related_transaction_id == t.id,
        Transaction.transaction_type == "refund", Transaction.status == "success")))
    each = round(max(t.amount - back, 0) / (len(who) + 1), 2)
    t.transaction_type, t.accounting_treatment = EXPENSE, "expense"
    t.fixed_or_variable = "fixed" if t.category in FIXED_CATEGORIES else "variable"
    db.flush()          # a new payment needs its id
    c = _companion(db, t)
    if c is None:
        c = _row(db, t.user_id, fingerprint=f"flat:{t.id}", direction="credit")
    c.amount, c.transaction_date = round(each * len(who), 2), t.transaction_date
    c.category, c.subcategory, c.related_transaction_id = t.category, t.subcategory, t.id
    c.raw_description = c.counterparty_name = "Flatmates’ share"
    state.put(db, t.user_id, f"{ITEM}{t.id}", {"with": who, "each": each})


def clear(db: Session, t: Transaction) -> None:
    """This payment is not (or no longer) for the flat."""
    row = db.get(SyncState, (t.user_id, f"{ITEM}{t.id}")) if t.id else None
    if row is None:
        return
    if c := _companion(db, t):
        db.delete(c)
    db.delete(row)
    db.flush()


def refresh(db: Session, t: Transaction | None) -> None:
    """A refund changed what this payment cost: the flatmates' part shrinks with it."""
    if t is not None and t.transaction_type == EXPENSE:
        split(db, t)


def auto(db: Session, t: Transaction) -> bool:
    """For payments you wrote down yourself: apply 'always for the flat'."""
    p = always_for(db, t)
    if not p:
        return False
    _, t.category, t.subcategory = KINDS[p["kind"]]
    split(db, t)
    t.classification_reason = list(t.classification_reason or []) + [f"You said {p['name']} is always for the flat"]
    return True


# ------------------------------------------------------------------ what flatmates paid

def add_theirs(db: Session, user_id, payer: Person, amount: float, kind: str, note: str | None, when: datetime,
               share_only: bool) -> Transaction:
    label, category, sub = KINDS[kind]
    n = len(members(db, user_id)) + 1
    mine = round(amount if share_only else amount / n, 2)
    if mine <= 0:
        raise ValueError("That amount is too small to split")
    import uuid
    t = _row(db, user_id, fingerprint=uuid.uuid4().hex, direction="debit")
    t.amount, t.transaction_date, t.category, t.subcategory = mine, when, category, sub
    t.fixed_or_variable = "fixed" if category in FIXED_CATEGORIES else "variable"
    t.counterparty_name = note or label
    t.raw_description = f"{payer.name} paid for the flat: {note or label}"
    t.classification_reason = [f"{payer.name} paid, and you owe this part" if share_only else
                               f"{payer.name} paid ₹{amount:,.2f}, split {n} ways"]
    db.flush()
    state.put(db, user_id, f"{ITEM}{t.id}", {"paid_by": str(payer.id), "total": None if share_only else round(amount, 2)})
    return t


# ------------------------------------------------------------------ who owes whom

def _items(db: Session, user_id, until: datetime | None):
    """(payment, what is saved about it) for everything that moves a balance."""
    notes = {r.key.removeprefix(ITEM): r.value for r in db.scalars(select(SyncState).where(
        SyncState.user_id == user_id, SyncState.key.like(f"{ITEM}%")))}
    q = select(Transaction).where(Transaction.user_id == user_id, Transaction.status == "success",
                                  Transaction.transaction_type.in_((EXPENSE, SHARE, SETTLEMENT)))
    if until:
        q = q.where(Transaction.transaction_date <= until)
    return [(t, notes.get(str(t.id), {})) for t in db.scalars(q.order_by(Transaction.transaction_date.desc())).unique()
            if not (t.transaction_type == SHARE and t.direction == "credit")]


def balances(db: Session, user_id, until: datetime | None = None, items=None) -> dict[str, float]:
    """person id → what they owe you (minus: what you owe them)."""
    out: dict[str, float] = {str(p.id): 0.0 for p in members(db, user_id)}
    for t, note in items if items is not None else _items(db, user_id, until):
        if t.transaction_type == EXPENSE:
            for pid in note.get("with", []):
                out[pid] = out.get(pid, 0) + note["each"]
        elif t.transaction_type == SHARE:
            pid = note.get("paid_by")
            if pid:
                out[pid] = out.get(pid, 0) - t.amount
        elif t.person_id:
            pid = str(t.person_id)
            out[pid] = out.get(pid, 0) + (t.amount if t.direction == "debit" else -t.amount)
    return {k: round(v, 2) for k, v in out.items()}


def overview(db: Session, user_id, start: datetime, end: datetime) -> dict:
    from .api import serialize as S
    items = _items(db, user_id, end)
    owes = balances(db, user_id, items=items)
    here = members(db, user_id)
    names = {str(i): n for i, n in db.execute(select(Person.id, Person.name).where(Person.user_id == user_id))}
    rows, spent, mine = [], 0.0, 0.0
    for t, note in items:
        if t.transaction_date < start:
            continue
        who = S.txn(t)["counterparty"]
        if t.transaction_type == SETTLEMENT:
            rows.append({"id": str(t.id), "date": S.iso(t.transaction_date), "what": f"Settled with {who}", "paid_by": None,
                         "total": t.amount, "your_share": None, "settled": "paid" if t.direction == "debit" else "received"})
            continue
        if t.transaction_type == EXPENSE:
            others = note.get("each", 0) * len(note.get("with", []))
            total, share, payer = t.amount, round(t.amount - others, 2), None
            if refunds := _refunded(db, t):
                total, share = round(total - refunds, 2), round(share - refunds, 2)
        else:
            total, share, payer = note.get("total"), t.amount, names.get(note.get("paid_by"), "A flatmate")
        spent, mine = spent + (total or share), mine + share
        rows.append({"id": str(t.id), "date": S.iso(t.transaction_date), "what": who, "paid_by": payer, "total": total,
                     "your_share": share, "settled": None})
    current = {str(p.id) for p in here}
    return {
        "members": [{"id": str(p.id), "name": p.name} for p in here], "always": always(db, user_id),
        "kinds": [{"id": k, "label": v[0]} for k, v in KINDS.items()],
        "due": end.date().isoformat(), "net": round(sum(owes.values()), 2),
        "people": [{"id": pid, "name": names.get(pid, "Someone"), "owes_you": v, "moved_out": pid not in current}
                   for pid, v in owes.items() if pid in current or abs(v) >= 1],
        "month": {"flat_total": round(spent, 2), "your_share": round(mine, 2)},
        "items": rows, "maybe": [S.txn(t) for t in maybe(db, user_id, start, end)] if here else [],
    }


def _refunded(db: Session, t: Transaction) -> float:
    return sum(db.scalars(select(Transaction.amount).where(
        Transaction.user_id == t.user_id, Transaction.related_transaction_id == t.id,
        Transaction.transaction_type == "refund", Transaction.status == "success")))


def maybe(db: Session, user_id, start: datetime, end: datetime) -> list[Transaction]:
    """Groceries and house bills you paid alone so far: was any of it for the flat?"""
    own = set(state.get(db, user_id, OWN).get("ids", []))
    rows = db.scalars(select(Transaction).where(
        Transaction.user_id == user_id, Transaction.status == "success", Transaction.direction == "debit",
        Transaction.transaction_type.in_(("purchase", "bill")), Transaction.payment_method.is_distinct_from(METHOD),
        Transaction.needs_review.is_(False),
        Transaction.transaction_date.between(start, end)).order_by(Transaction.transaction_date.desc())).unique()
    return [t for t in rows if (t.category, t.subcategory) in LIKELY and str(t.id) not in own][:30]


def only_mine(db: Session, t: Transaction) -> None:
    ids = state.get(db, t.user_id, OWN).get("ids", [])
    state.put(db, t.user_id, OWN, {"ids": [*ids, str(t.id)][-500:]})


def end_of_month(now: datetime) -> datetime:
    first = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return (first + timedelta(days=32)).replace(day=1) - timedelta(seconds=1)
