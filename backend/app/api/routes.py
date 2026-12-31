from collections import Counter
from datetime import date, datetime, timedelta
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from .. import flat
from ..assistant import checkup
from ..assistant.engine import answer
from ..cash import conversation, muse
from ..cash import service as cash
from ..cash import twilio, wallet, whatsapp
from ..cash.parser import CashItem, categorise, parse_items
from ..classification import learn, suggest
from ..classification.catalogue import CATEGORIES, FIXED_CATEGORIES
from ..classification.engine import apply_classification
from ..config import get_settings
from ..db import get_db
from ..ingestion.parsers.base import EmailMessage
from ..ingestion.pipeline import ingest_email
from ..ingestion.senders import KNOWN_BANKS, is_bank
from ..integrations import google
from ..intelligence import analytics as A
from ..intelligence import insights as I
from ..models import (Account, CashEntry, ClassificationRule, EmailEvent, Mandate, Merchant, Order, Person,
                      PersonIdentifier, Receipt, Reimbursement, ReminderHistory, Subscription, Transaction,
                      TransactionMatch, User)
from ..people.contacts import import_contacts, parse_file
from ..processing.ledger import add_manual, recheck, recheck_if_upgraded
from ..purchases.service import serialize as order_dict
from ..sync import state
from ..sync.cron import run_jobs as run_background_jobs
from ..sync.gmail_sync import UNREAD_BANKS_KEY
from . import serialize as S
from .deps import Month, current_user, interactive_user
from ..clock import now_local, to_local, today_local

router = APIRouter(prefix="/api")

TREATMENT_FOR_TYPE = {
    ("purchase", "debit"): "expense", ("subscription", "debit"): "expense", ("bill", "debit"): "expense",
    ("shared_expense", "debit"): "expense", ("gift", "debit"): "expense", ("transfer", "debit"): "expense",
    ("fee", "debit"): "expense", ("refund", "credit"): "expense_reduction",
    ("reimbursement", "credit"): "expense_reduction", ("income", "credit"): "income",
    ("gift", "credit"): "income", ("transfer", "credit"): "income", ("own_transfer", "debit"): "asset_movement",
    ("own_transfer", "credit"): "asset_movement", ("investment", "debit"): "asset_movement",
    ("investment", "credit"): "asset_movement", ("cash_withdrawal", "debit"): "asset_movement",
    ("cash_deposit", "credit"): "asset_movement",
    (flat.EXPENSE, "debit"): "expense",
    (flat.SETTLEMENT, "debit"): "liability_movement", (flat.SETTLEMENT, "credit"): "asset_movement",
    ("loan", "debit"): "asset_movement",            # you lent money: a receivable, not spend
    ("loan", "credit"): "liability_movement",       # you borrowed: a liability, not income
    ("loan_repayment", "credit"): "asset_movement",  # a friend repaid you
    ("loan_repayment", "debit"): "liability_movement",
    ("cashback", "credit"): "income",
    ("winnings", "credit"): "expense_reduction",    # poker nets out: buy-ins less winnings is what it cost you
    ("card_bill_payment", "debit"): "liability_movement", ("card_bill_payment", "credit"): "liability_movement",
}


def _get_txn(db: Session, user: User, txn_id: UUID) -> Transaction:
    t = db.get(Transaction, txn_id)
    if not t or t.user_id != user.id:
        raise HTTPException(404, "Transaction not found")
    return t


# ----------------------------------------------------------------- overview

@router.get("/overview")
def overview(month: Month = None, db: Session = Depends(get_db), user: User = Depends(current_user)):
    month = month or now_local().strftime("%Y-%m")
    s, e = A.month_bounds(month)
    txns = A.ledger(db, user.id, s, e)
    prev = A.shift_month(month, -1)
    ps, pe = A.month_bounds(prev)
    prev_txns = A.ledger(db, user.id, ps, pe)
    insights = I.latest(db, user.id, month) or I.generate(db, user.id, month)
    db.commit()
    cats = A.by_category(txns)
    return {
        "month": month, "label": s.strftime("%B %Y"),
        "totals": A.totals(txns),
        "previous_totals": A.totals(prev_txns),
        "previous_label": ps.strftime("%B"),
        "pace": A.pace(A.running(txns, s, e), A.running(prev_txns, ps, pe), complete=e < now_local()),
        "recurring": A.recurring_commitments(db, user.id),
        "daily": A.daily(txns, s, e),
        "monthly": A.monthly_series(db, user.id, 6, month),
        "categories": [{"name": k, **v} for k, v in cats.items() if v["net"] > 0],
        "insights": [{"id": str(i.id), "kind": i.kind, "message": i.message, "severity": i.severity,
                      "evidence": i.evidence} for i in insights],
        "review_count": db.scalar(select(func.count()).select_from(Transaction).where(
            Transaction.user_id == user.id, Transaction.needs_review.is_(True))),
    }


# ----------------------------------------------------------------- transactions

@router.get("/transactions")
def list_transactions(search: str | None = None, category: str | None = None, direction: str | None = None,
                      month: Month = None, needs_review: bool | None = None, person_id: UUID | None = None,
                      treatment: str | None = None, limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0, le=1_000_000),
                      db: Session = Depends(get_db), user: User = Depends(current_user)):
    q = select(Transaction).where(Transaction.user_id == user.id,       # flatmates' part belongs to its payment
                                  ~((Transaction.transaction_type == flat.SHARE) & (Transaction.direction == "credit")))
    if search:
        like = f"%{search.lower()}%"
        q = q.outerjoin(Merchant, Transaction.merchant_id == Merchant.id).outerjoin(
            Person, Transaction.person_id == Person.id).where(or_(
                func.lower(Transaction.raw_description).like(like), func.lower(Transaction.counterparty_name).like(like),
                func.lower(Transaction.counterparty_identifier).like(like), func.lower(Merchant.name).like(like),
                func.lower(Person.name).like(like), func.lower(Transaction.category).like(like)))
    if category:
        q = q.where(Transaction.category == category)
    if direction:
        q = q.where(Transaction.direction == direction)
    if treatment:
        q = q.where(Transaction.accounting_treatment == treatment)
    if month:
        q = q.where(Transaction.transaction_date.between(*A.month_bounds(month)))
    if needs_review is not None:
        q = q.where(Transaction.needs_review.is_(needs_review))
    if person_id:
        q = q.where(Transaction.person_id == person_id)
    total = db.scalar(select(func.count()).select_from(q.subquery()))
    rows = db.scalars(q.order_by(Transaction.transaction_date.desc()).limit(limit).offset(offset)).unique().all()
    return {"total": total, "items": [S.txn(t) for t in rows]}


@router.get("/transactions/{txn_id}")
def get_transaction(txn_id: UUID, db: Session = Depends(get_db), user: User = Depends(current_user)):
    t = _get_txn(db, user, txn_id)
    out = S.txn(t, detail=True)
    if t.source_id:
        ev = db.get(EmailEvent, t.source_id)
        out["source"] = {"provider": ev.provider, "message_id": ev.message_id, "sender": ev.sender,
                         "subject": ev.subject, "received_at": S.iso(ev.received_at), "parser": ev.parser} if ev else None
    match = db.scalar(select(TransactionMatch).where(TransactionMatch.transaction_id == t.id))
    out["receipt"] = {"provider": match.receipt.provider, "fare": match.receipt.fare,
                      "receipt_time": S.iso(match.receipt.receipt_time), "amount_difference": match.amount_difference,
                      "minutes_apart": match.minutes_apart, "details": match.receipt.details} if match else None
    reims = db.scalars(select(Reimbursement).where(or_(Reimbursement.expense_transaction_id == t.id,
                                                       Reimbursement.reimbursement_transaction_id == t.id))).all()
    out["reimbursements"] = [{"id": str(r.id), "expense_transaction_id": str(r.expense_transaction_id),
                              "reimbursement_transaction_id": str(r.reimbursement_transaction_id) if r.reimbursement_transaction_id else None,
                              "person": db.get(Person, r.person_id).name if r.person_id else None,
                              "amount_expected": r.amount_expected, "amount_received": r.amount_received,
                              "status": r.status} for r in reims]
    received = sum(r.amount_received for r in reims if r.expense_transaction_id == t.id)
    out["net_cost"] = round(t.amount - received, 2) if t.accounting_treatment == "expense" else None
    if t.transaction_type == flat.EXPENSE:
        note = state.get(db, user.id, f"{flat.ITEM}{t.id}")
        others = note.get("each", 0) * len(note.get("with", []))
        out["flat"] = {"your_share": round(t.amount - others, 2), "ways": len(note.get("with", [])) + 1}
        out["net_cost"] = None
    out["flat_ready"] = t.direction == "debit" and t.payment_method != flat.METHOD and bool(flat.members(db, user.id))
    if t.related_transaction_id:
        rel = db.get(Transaction, t.related_transaction_id)
        out["related"] = S.txn(rel) if rel else None
    order = db.scalar(select(Order).where(Order.user_id == user.id, Order.transaction_id == t.id))
    out["order"] = order_dict(order) if order else None
    if not order and t.direction == "debit":
        # only orders placed near this payment can list it as a candidate (see matching.orders.window)
        ambiguous = db.scalars(select(Order).where(
            Order.user_id == user.id, Order.match_status == "ambiguous",
            Order.order_time.between(t.transaction_date - timedelta(hours=3),
                                     t.transaction_date + timedelta(hours=48)))).all()
        out["order_candidates"] = [order_dict(o, with_items=False) for o in ambiguous
                                   if str(t.id) in (o.details or {}).get("candidates", [])]
    return out


Treatment = Literal["expense", "expense_reduction", "income", "asset_movement", "liability_movement",
                    "adjustment", "unclassified"]


class Share(BaseModel):
    person_id: UUID | None = None
    name: str | None = Field(None, max_length=80)
    amount: float = Field(gt=0, lt=1e8)

    @model_validator(mode="after")
    def _who(self):
        if not self.person_id and not (self.name or "").strip():
            raise ValueError("each share needs a person_id or a name")
        return self


class Correction(BaseModel):
    category: str | None = None
    subcategory: str | None = None
    transaction_type: str | None = Field(None, max_length=40)
    accounting_treatment: Treatment | None = None
    person_id: UUID | None = None
    new_person_name: str | None = None
    notes: str | None = None
    create_rule: bool = False
    # shared expense: how much others owe you, and who
    shared_with: list[Share] = Field(default_factory=list)
    # reimbursement: which expense it settles
    expense_transaction_id: UUID | None = None


@router.patch("/transactions/{txn_id}")
def correct_transaction(txn_id: UUID, body: Correction, db: Session = Depends(get_db),
                        user: User = Depends(current_user)):
    t = _get_txn(db, user, txn_id)
    rule = _correct(db, user, t, body)
    db.commit()
    return {"transaction": S.txn(t, detail=True), "rule": _rule_dict(rule) if rule else None}


def _correct(db: Session, user: User, t: Transaction, body: Correction) -> ClassificationRule | None:
    """Write the user's answer onto the transaction (not committed)."""
    if t.payment_method == flat.METHOD:
        raise HTTPException(409, "A flatmate paid this. Delete it and add it again on the Flat page.")
    before = f"{t.category or 'uncategorised'} / {t.transaction_type}"
    if body.new_person_name:
        p = _get_or_create_person(db, user, body.new_person_name)
        body.person_id = p.id
    elif body.person_id:
        _get_person(db, user, body.person_id)
    if body.person_id:
        t.person_id, t.counterparty_type = body.person_id, "person"
        t.merchant_id = None
        _link_identifier(db, body.person_id, t)
    if body.transaction_type:
        t.transaction_type = body.transaction_type
    t.accounting_treatment = body.accounting_treatment or TREATMENT_FOR_TYPE.get(
        (t.transaction_type, t.direction), t.accounting_treatment)
    if body.category is not None:
        t.category, t.subcategory = body.category or None, body.subcategory
    elif t.transaction_type in ("own_transfer", "card_bill_payment", "cash_withdrawal", "cash_deposit", "loan",
                                "loan_repayment", flat.SETTLEMENT):
        t.category, t.subcategory = "Transfers", {"own_transfer": "Own account", "card_bill_payment": "Card bill",
                                                  "cash_withdrawal": "Cash withdrawal",
                                                  "cash_deposit": "Cash deposit", flat.SETTLEMENT: "Flat"}.get(t.transaction_type, "People")
    elif t.transaction_type == "investment":
        t.category, t.subcategory = "Investments", t.subcategory
    elif t.transaction_type == "cashback":
        t.category, t.subcategory = "Income", "Cashback"
    elif t.transaction_type == "winnings":
        t.category, t.subcategory = "Entertainment", "Poker"
    elif t.transaction_type == "income" and not t.category:
        t.category, t.subcategory = "Income", "Other income"
    if body.notes is not None:
        t.notes = body.notes

    # reimbursement: inherits the category of the expense it reduces
    if t.transaction_type == "reimbursement" and body.expense_transaction_id:
        exp = _get_txn(db, user, body.expense_transaction_id)
        if exp.transaction_type in (flat.EXPENSE, flat.SHARE):
            raise HTTPException(409, "That was for the flat, so choose “Settling the flat” instead")
        t.category, t.subcategory = exp.category, exp.subcategory
        t.related_transaction_id = exp.id
        _apply_reimbursement(db, user, t, exp)

    # shared expense: record what each person owes back (one row per person; re-saving updates it)
    for share in body.shared_with:
        pid = _get_person(db, user, share.person_id).id if share.person_id else \
            _get_or_create_person(db, user, share.name).id
        r = db.scalar(select(Reimbursement).where(Reimbursement.user_id == user.id,
                                                  Reimbursement.expense_transaction_id == t.id,
                                                  Reimbursement.person_id == pid))
        if r:
            r.amount_expected = share.amount
            r.status = _reim_status(r)
        else:
            db.add(Reimbursement(user_id=user.id, expense_transaction_id=t.id, person_id=pid,
                                 amount_expected=share.amount))
    if body.shared_with and t.transaction_type in ("purchase", flat.EXPENSE):
        t.transaction_type = "shared_expense"

    t.fixed_or_variable = (("fixed" if t.category in FIXED_CATEGORIES else "variable")
                           if t.accounting_treatment == "expense" else None)
    proposed = db.scalar(select(Order).where(Order.transaction_id == t.id, Order.match_status == "proposed"))
    if proposed:   # reviewing the payment confirms the order it was matched to
        proposed.match_status, proposed.match_confidence = "matched", 0.99
    t.classification_source, t.confidence = "manual", 1.0
    t.needs_review, t.review_prompt = False, None
    t.classification_reason = [f"Corrected by you on {today_local():%d %b %Y} (was {before})"]
    if t.transaction_type == flat.SETTLEMENT and not t.person_id:
        raise HTTPException(422, "Which flatmate was this with?")
    if t.transaction_type == flat.EXPENSE:
        if db.scalar(select(Reimbursement.id).where(Reimbursement.expense_transaction_id == t.id).limit(1)):
            raise HTTPException(409, "This is already split with someone. Undo that first.")
        try:
            flat.split(db, t)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
    else:
        flat.clear(db, t)
    if t.related_transaction_id:        # this refund now counts, or no longer does
        db.flush()
        flat.refresh(db, db.get(Transaction, t.related_transaction_id))
    wallet.sync_noted(db, t)

    return _rule_from(db, user, t) if body.create_rule else None


class Resolve(BaseModel):
    option: str = Field(max_length=60)
    split_with: list[str] = Field(default_factory=list, max_length=30)   # names; the bill is split equally
    flatmate: UUID | None = None        # settling the flat: with whom


@router.post("/transactions/{txn_id}/resolve")
def resolve(txn_id: UUID, body: Resolve, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """One-tap answer from the review queue. Never creates a rule: repeated
    identical answers are what teach the classifier (classification.learn)."""
    t = _get_txn(db, user, txn_id)
    if t.classification_source == muse.SOURCE and body.option in (suggest.ACCEPT, suggest.REMOVE):
        try:
            muse.answer(db, t, keep=body.option == suggest.ACCEPT)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        db.commit()
        db.refresh(t)
        return {"transaction": S.txn(t), "also_resolved": 0}
    c, merchant_id = Correction(), None
    if body.option == suggest.ACCEPT:
        if not t.category or t.accounting_treatment == "unclassified":
            raise HTTPException(422, "There is no suggestion to accept")
        c.transaction_type, c.category, c.subcategory = t.transaction_type, t.category, t.subcategory
        c.accounting_treatment, merchant_id = t.accounting_treatment, t.merchant_id
    elif body.option.startswith(suggest.LIKE):
        try:
            p = _get_txn(db, user, UUID(body.option.removeprefix(suggest.LIKE)))
        except ValueError:
            raise HTTPException(422, "Unknown option") from None
        if p.classification_source != "manual" or p.direction != t.direction:
            raise HTTPException(422, "That answer cannot be reused here")
        c.transaction_type, c.category, c.subcategory = p.transaction_type, p.category, p.subcategory
        c.accounting_treatment, merchant_id = p.accounting_treatment, p.merchant_id
    else:
        o = suggest.OPTIONS.get(body.option)
        if not o or o.direction != t.direction:
            raise HTTPException(422, "Unknown option")
        c.transaction_type, c.category, c.subcategory = o.type, o.category, o.subcategory
        if o.type == "refund":
            c.category, c.subcategory = ("Other", "Uncategorised") if t.category in (None, "Transfers") else (
                t.category, t.subcategory)
        if o.type == flat.EXPENSE:
            c.category, c.subcategory = ("Housing", "Household") if t.category in (None, "Transfers", "Other") else (
                t.category, t.subcategory)
        if o.type == flat.SETTLEMENT:
            mates = {p.id for p in flat.members(db, user.id)}
            c.person_id = body.flatmate or (t.person_id if t.person_id in mates else None)
            if c.person_id is None:
                raise HTTPException(422, "Which flatmate was this with?")
        if o.type == "shared_expense" and t.category not in (None, "Transfers"):
            c.category, c.subcategory = t.category, t.subcategory
        if o.merchant:
            merchant_id = db.scalar(select(Merchant.id).where(Merchant.name == o.merchant,
                                                              Merchant.user_id.is_(None)))
        if o.type == "reimbursement":
            c.expense_transaction_id = _debt_repaid_by(db, user, t)
    if c.transaction_type == "shared_expense":
        names = list({n.strip().lower(): n.strip() for n in body.split_with if n.strip()}.values())
        if not names:
            raise HTTPException(422, "Who did you split it with?")
        share = round(t.amount / (len(names) + 1), 2)
        if share <= 0:
            raise HTTPException(422, "This amount is too small to split")
        c.shared_with = [Share(name=n, amount=share) for n in names]
    if merchant_id:
        t.merchant_id, t.counterparty_type, t.person_id = merchant_id, "merchant", None
    _correct(db, user, t, c)
    db.flush()
    also = recheck(db, user.id, t.counterparty_name) if t.counterparty_name else 0
    db.commit()
    db.refresh(t)       # merchant / person were set by id
    return {"transaction": S.txn(t), "also_resolved": also}


def _debt_repaid_by(db: Session, user: User, t: Transaction) -> UUID | None:
    """The shared bill this credit settles, when exactly one open share fits."""
    if not t.person_id:
        return None
    fits = [r for r in db.scalars(select(Reimbursement).where(
        Reimbursement.user_id == user.id, Reimbursement.person_id == t.person_id,
        Reimbursement.status.in_(("outstanding", "partial")))).all()
        if abs(r.amount_expected - (r.amount_received or 0) - t.amount) <= 1]
    return fits[0].expense_transaction_id if len(fits) == 1 else None


@router.post("/transactions/{txn_id}/reopen")
def reopen(txn_id: UUID, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Undo an answer: back to the review queue, with what it recorded removed."""
    t = _get_txn(db, user, txn_id)
    cash_entry = t.source_type == "whatsapp" and t.payment_method == "cash"
    if t.classification_source != "manual" or not (t.source_type == "email" or cash_entry):
        raise HTTPException(409, "Only an answered bank transaction can be undone")
    for r in db.scalars(select(Reimbursement).where(Reimbursement.user_id == user.id, or_(
            Reimbursement.expense_transaction_id == t.id, Reimbursement.reimbursement_transaction_id == t.id))).all():
        if r.reimbursement_transaction_id == t.id:      # this credit had repaid a share
            r.amount_received = max(0.0, (r.amount_received or 0) - t.amount)
            r.reimbursement_transaction_id = None
            r.status = _reim_status(r)
        elif not r.amount_received:
            db.delete(r)
        else:
            raise HTTPException(409, "Someone has already paid you back for this. Edit it instead.")
    flat.clear(db, t)
    if cash_entry:
        if not muse.ask_again(db, t):
            raise HTTPException(409, "Only an answered bank transaction can be undone")
        db.commit()
        db.refresh(t)
        return S.txn(t)
    t.classification_source = t.category = t.subcategory = t.merchant_id = t.person_id = None
    t.related_transaction_id, t.counterparty_type, t.transaction_type = None, "unknown", "unknown"
    db.flush()
    apply_classification(db, t)
    t.needs_review = True
    wallet.sync_noted(db, t)
    if t.counterparty_name:
        recheck(db, user.id, t.counterparty_name)       # answers copied from this one are asked again
        t.needs_review = True
    db.commit()
    db.refresh(t)
    return S.txn(t)


def _reim_status(r: Reimbursement) -> str:
    if r.status == "written_off":
        return r.status
    received = r.amount_received or 0
    return "settled" if received >= r.amount_expected - 0.5 else ("partial" if received > 0 else "outstanding")


def _apply_reimbursement(db: Session, user: User, t: Transaction, exp: Transaction) -> None:
    """Record that payment `t` repays expense `exp`. Idempotent: saving the
    same correction twice, or pointing it at a different expense, never counts
    the money twice."""
    previous = db.scalar(select(Reimbursement).where(Reimbursement.user_id == user.id,
                                                     Reimbursement.reimbursement_transaction_id == t.id))
    if previous and previous.expense_transaction_id == exp.id:
        return
    if previous:   # moved to another expense: take the money off the old one
        previous.amount_received = max(0.0, (previous.amount_received or 0) - t.amount)
        previous.reimbursement_transaction_id = None
        previous.status = _reim_status(previous)
    r = db.scalar(select(Reimbursement).where(Reimbursement.user_id == user.id,
                                              Reimbursement.expense_transaction_id == exp.id,
                                              Reimbursement.person_id == t.person_id,
                                              Reimbursement.status.in_(("outstanding", "partial"))))
    if not r:
        r = Reimbursement(user_id=user.id, expense_transaction_id=exp.id, person_id=t.person_id,
                          amount_expected=t.amount, amount_received=0)
        db.add(r)
    r.reimbursement_transaction_id = t.id
    r.amount_received = (r.amount_received or 0) + t.amount
    r.status = _reim_status(r)


def _get_person(db: Session, user: User, person_id) -> Person:
    p = db.get(Person, person_id)
    if not p or p.user_id != user.id:
        raise HTTPException(404, "Person not found")
    return p


def _get_or_create_person(db: Session, user: User, name: str) -> Person:
    p = db.scalar(select(Person).where(Person.user_id == user.id, func.lower(Person.name) == name.strip().lower()))
    if not p:
        p = Person(user_id=user.id, name=name.strip())
        db.add(p)
        db.flush()
    return p


def _link_identifier(db: Session, person_id, t: Transaction) -> None:
    value = t.counterparty_identifier
    if value and not db.scalar(select(PersonIdentifier).where(PersonIdentifier.user_id == t.user_id,
                                                              PersonIdentifier.value == value)):
        kind = "upi" if "@" in value else "alias"
        db.add(PersonIdentifier(user_id=t.user_id, person_id=person_id, kind=kind, value=value))
        db.flush()


def _rule_from(db: Session, user: User, t: Transaction) -> ClassificationRule | None:
    """Turn a correction into a reusable rule — where appropriate. For people
    the identifier→person link is the rule; the *type* of each transfer is
    still asked, because a ₹500 to a friend can mean different things."""
    field, value = ("counterparty_identifier", t.counterparty_identifier) if t.counterparty_identifier \
        else ("counterparty_name", t.counterparty_name)
    if not value or t.counterparty_type == "person":
        return None
    rule = db.scalar(select(ClassificationRule).where(ClassificationRule.user_id == user.id,
                                                      ClassificationRule.match_field == field,
                                                      ClassificationRule.match_value == value))
    if not rule:
        rule = ClassificationRule(user_id=user.id, match_field=field, match_value=value,
                                  created_from_transaction_id=t.id)
        db.add(rule)
    rule.set_category, rule.set_subcategory = t.category, t.subcategory
    rule.set_transaction_type, rule.set_accounting_treatment = t.transaction_type, t.accounting_treatment
    rule.set_merchant_id = t.merchant_id
    db.flush()
    # apply to everything else from this counterparty that isn't manually set
    others = db.scalars(select(Transaction).where(
        Transaction.user_id == user.id, Transaction.id != t.id,
        getattr(Transaction, field) == value,
        or_(Transaction.classification_source.is_(None), Transaction.classification_source != "manual"))).all()
    for o in others:
        apply_classification(db, o)
    return rule


def _rule_dict(r: ClassificationRule) -> dict:
    return {"id": str(r.id), "match_field": r.match_field, "match_value": r.match_value, "category": r.set_category,
            "subcategory": r.set_subcategory, "transaction_type": r.set_transaction_type,
            "accounting_treatment": r.set_accounting_treatment, "times_applied": r.times_applied,
            "is_active": r.is_active}


@router.get("/review")
def review_queue(db: Session = Depends(get_db), user: User = Depends(current_user)):
    rows = db.scalars(select(Transaction).where(Transaction.user_id == user.id, Transaction.needs_review.is_(True))
                      .order_by(Transaction.transaction_date.desc())).unique().all()
    past = learn.history(db, user.id)
    names = db.scalars(select(Transaction.counterparty_name).where(
        Transaction.user_id == user.id, Transaction.direction == "debit")).all()
    payees = Counter(learn.name_key(n) for n in names)
    owes = flat.balances(db, user.id) if flat.members(db, user.id) else {}
    return [{**S.txn(t), "suggest": suggest.suggest(t, past, payees, owes)} for t in rows]


@router.post("/review/recheck")
def review_recheck(db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Called when the queue opens; does work only after the classifier was upgraded."""
    cleared = recheck_if_upgraded(db, user.id)
    db.commit()
    return {"cleared": cleared}


class ManualTxn(BaseModel):
    amount: float = Field(gt=0)
    direction: str = "debit"
    date: datetime
    description: str
    payment_method: str = "cash"
    category: str | None = None
    subcategory: str | None = None
    transaction_type: str | None = None


@router.post("/transactions")
def create_manual(body: ManualTxn, db: Session = Depends(get_db), user: User = Depends(current_user)):
    t = add_manual(db, user.id, amount=body.amount, direction=body.direction, when=body.date,
                   description=body.description, payment_method=body.payment_method, category=body.category,
                   subcategory=body.subcategory, transaction_type=body.transaction_type)
    db.commit()
    return S.txn(t, detail=True)


@router.delete("/transactions/{txn_id}")
def delete_manual(txn_id: UUID, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Only what you typed in yourself. A bank's record is never deleted."""
    t = _get_txn(db, user, txn_id)
    if t.source_type not in ("manual", "cash") or (t.transaction_type == flat.SHARE and t.direction == "credit"):
        raise HTTPException(409, "Only something you added yourself can be deleted")
    if muse._in_use(db, t) or db.scalar(select(Order.id).where(Order.transaction_id == t.id)):
        raise HTTPException(409, "This is split with someone or linked to a receipt. Change that first.")
    flat.clear(db, t)
    db.execute(delete(CashEntry).where(CashEntry.transaction_id == t.id))
    db.delete(t)
    db.commit()
    return {"ok": True}


# ----------------------------------------------------------------- analytics

@router.get("/analytics")
def analytics(months: int = Query(6, ge=1, le=24), month: Month = None, db: Session = Depends(get_db),
              user: User = Depends(current_user)):
    month = month or now_local().strftime("%Y-%m")
    s, _ = A.month_bounds(A.shift_month(month, -(months - 1)))
    _, e = A.month_bounds(month)
    txns = A.ledger(db, user.id, s, e)
    cats = A.by_category(txns)
    subcats = A.by_category(txns, "subcategory")
    gross = sum(t.amount for t in txns if A.is_expense(t))
    net_rows = A.monthly_series(db, user.id, months, month)
    return {
        "range": {"from": s.date().isoformat(), "to": e.date().isoformat(), "months": months},
        "monthly": net_rows,
        "categories": [{"name": k, **v} for k, v in cats.items()],
        "subcategories": [{"name": k, **v} for k, v in subcats.items()][:15],
        "merchants": A.by_merchant(txns),
        "day_of_week": A.day_of_week(txns),
        "people": A.people_flows(txns),
        "transport": A.transport(txns),
        "net_personal_expenditure": {"gross": round(gross, 2),
                                     "reductions": round(sum(t.amount for t in txns if A.is_reduction(t)), 2),
                                     "net": round(sum(r["net_expenditure"] for r in net_rows), 2)},
        "shared_examples": _shared_examples(db, user, s, e),
    }


def _shared_examples(db: Session, user: User, s: datetime, e: datetime) -> list[dict]:
    rows = db.execute(select(Reimbursement, Transaction, Person.name)
                      .join(Transaction, Transaction.id == Reimbursement.expense_transaction_id)
                      .outerjoin(Person, Person.id == Reimbursement.person_id)
                      .where(Reimbursement.user_id == user.id, Transaction.user_id == user.id,
                             Transaction.transaction_date.between(s, e))).all()
    return [{"transaction_id": str(exp.id), "counterparty": S.txn(exp)["counterparty"],
             "date": S.iso(exp.transaction_date), "outflow": exp.amount,
             "reimbursed": r.amount_received, "net_cost": round(exp.amount - r.amount_received, 2),
             "person": name, "status": r.status} for r, exp, name in rows]


# ----------------------------------------------------------------- people

@router.get("/people")
def people(include_contacts: bool = False, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """People you have transacted with (plus manually added ones). Imported
    contacts with no transactions are only listed with include_contacts=true."""
    txns_by: dict = {}
    for t in db.scalars(select(Transaction).where(Transaction.user_id == user.id,
                                                  Transaction.person_id.is_not(None))).unique().all():
        txns_by.setdefault(t.person_id, []).append(t)
    reims_by: dict = {}
    for r in db.scalars(select(Reimbursement).where(Reimbursement.user_id == user.id,
                                                    Reimbursement.person_id.is_not(None))).all():
        reims_by.setdefault(r.person_id, []).append(r)
    out = []
    for p in db.scalars(select(Person).where(Person.user_id == user.id).order_by(Person.name)).all():
        if p.id not in txns_by and p.source == "contacts" and not include_contacts:
            continue
        out.append({**S.person(p), **(_stats(txns_by.get(p.id, []), reims_by.get(p.id, []))
                                      if p.id in txns_by else _EMPTY_STATS)})
    return sorted(out, key=lambda r: (-(r["total_sent"] + r["total_received"]), r["name"]))


_EMPTY_STATS = {"total_sent": 0, "total_received": 0, "shared_expenses": 0, "outstanding_reimbursements": 0,
                "they_owe_you_loans": 0, "you_owe_them_loans": 0, "by_type": {}, "transaction_count": 0,
                "unreviewed": 0}


@router.post("/people/import")
async def people_import(file: UploadFile = File(...), db: Session = Depends(get_db),
                        user: User = Depends(current_user)):
    """Import contacts from a .vcf (vCard 3/4) or .csv export, then re-check
    transactions waiting in review: payee names may now match a contact."""
    data = await file.read()
    if len(data) > 5_000_000:
        raise HTTPException(413, "File too large (5 MB max)")
    contacts = parse_file(file.filename or "", data)
    if not contacts:
        raise HTTPException(422, "No contacts found. Upload a .vcf or a .csv with a name column.")
    summary = import_contacts(db, user.id, contacts)
    relinked = 0
    for t in db.scalars(select(Transaction).where(
            Transaction.user_id == user.id, Transaction.needs_review.is_(True), Transaction.person_id.is_(None),
            Transaction.classification_source != "manual")).all():
        apply_classification(db, t)
        relinked += 1 if t.person_id else 0
    db.commit()
    return {**summary, "transactions_linked": relinked}


def _stats(all_txns: list[Transaction], reims: list[Reimbursement]) -> dict:
    txns = [t for t in all_txns if t.status == "success"]
    by_type: dict[str, float] = {}
    for t in txns:
        by_type[t.transaction_type] = round(by_type.get(t.transaction_type, 0) + t.amount, 2)
    lent = sum(t.amount for t in txns if t.transaction_type == "loan" and t.direction == "debit")
    repaid_to_you = sum(t.amount for t in txns if t.transaction_type == "loan_repayment" and t.direction == "credit")
    borrowed = sum(t.amount for t in txns if t.transaction_type == "loan" and t.direction == "credit")
    repaid_by_you = sum(t.amount for t in txns if t.transaction_type == "loan_repayment" and t.direction == "debit")
    return {
        "total_sent": round(sum(t.amount for t in txns if t.direction == "debit"), 2),
        "total_received": round(sum(t.amount for t in txns if t.direction == "credit"), 2),
        "shared_expenses": round(sum(r.amount_expected for r in reims), 2),
        "outstanding_reimbursements": round(sum(r.amount_expected - r.amount_received for r in reims
                                                if r.status in ("outstanding", "partial")), 2),
        "they_owe_you_loans": round(lent - repaid_to_you, 2),
        "you_owe_them_loans": round(borrowed - repaid_by_you, 2),
        "by_type": by_type, "transaction_count": len(txns),
        "unreviewed": sum(1 for t in txns if t.needs_review),
    }


@router.get("/people/{person_id}")
def person_detail(person_id: UUID, db: Session = Depends(get_db), user: User = Depends(current_user)):
    p = db.get(Person, person_id)
    if not p or p.user_id != user.id:
        raise HTTPException(404, "Person not found")
    txns = db.scalars(select(Transaction).where(Transaction.user_id == user.id, Transaction.person_id == p.id)
                      .order_by(Transaction.transaction_date.desc())).unique().all()
    reims = db.scalars(select(Reimbursement).where(Reimbursement.user_id == user.id,
                                                   Reimbursement.person_id == p.id)).all()
    return {**S.person(p), **_stats(txns, reims), "transactions": [S.txn(t) for t in txns],
            "reimbursements": [{"id": str(r.id), "expense": S.txn(r.expense) if r.expense else None,
                                "amount_expected": r.amount_expected, "amount_received": r.amount_received,
                                "status": r.status} for r in reims]}


class PersonIn(BaseModel):
    name: str
    identifiers: list[str] = []
    notes: str | None = None


@router.post("/people")
def create_person(body: PersonIn, db: Session = Depends(get_db), user: User = Depends(current_user)):
    p = _get_or_create_person(db, user, body.name)
    p.notes = body.notes
    for v in body.identifiers:
        v = v.strip().lower()
        if v and not db.scalar(select(PersonIdentifier).where(PersonIdentifier.user_id == user.id,
                                                              PersonIdentifier.value == v)):
            db.add(PersonIdentifier(user_id=user.id, person_id=p.id, kind="upi" if "@" in v else "alias", value=v))
    db.flush()
    # re-run classification on unreviewed transfers that now resolve to this person
    for t in db.scalars(select(Transaction).where(Transaction.user_id == user.id,
                                                  Transaction.counterparty_identifier.in_(
                                                      [i.lower() for i in body.identifiers]),
                                                  Transaction.classification_source != "manual")).all():
        apply_classification(db, t)
    db.commit()
    db.refresh(p)
    return S.person(p)


@router.post("/reimbursements/{reimbursement_id}/settle")
def settle(reimbursement_id: UUID, status: Literal["outstanding", "partial", "settled", "written_off"] = "settled",
           db: Session = Depends(get_db),
           user: User = Depends(current_user)):
    r = db.get(Reimbursement, reimbursement_id)
    if not r or r.user_id != user.id:
        raise HTTPException(404)
    r.status = status
    db.commit()
    return {"ok": True}


# ----------------------------------------------------------------- subscriptions

@router.get("/subscriptions")
def subscriptions(db: Session = Depends(get_db), user: User = Depends(current_user)):
    subs = db.scalars(select(Subscription).where(Subscription.user_id == user.id)
                      .order_by(Subscription.next_expected_at)).unique().all()
    mandates = db.scalars(select(Mandate).where(Mandate.user_id == user.id)).all()
    active = [s for s in subs if s.status in ("active", "failing")]
    now = now_local()
    by_sub = {}
    for s in active:
        by_sub.setdefault(s.merchant.subcategory if s.merchant else "Other", []).append(s.name)
    overlaps = [{"subcategory": k, "names": v} for k, v in by_sub.items() if len(v) > 1 and k in ("Streaming", "Music", "Cloud storage", "Software")]
    mandate_only = [S.mandate(m) for m in mandates if m.status == "active"
                    and not any(s.mandate_id == m.id for s in subs)]
    return {
        "summary": {"active": len(active), "monthly": round(sum(S.subscription(s)["monthly_equivalent"] for s in active), 2),
                    "annual": round(sum(S.subscription(s)["annual_equivalent"] for s in active), 2)},
        "subscriptions": [S.subscription(s) for s in subs],
        "upcoming": [S.subscription(s) for s in active if s.next_expected_at and now <= s.next_expected_at <= now + timedelta(days=14)],
        "price_increases": [S.subscription(s) for s in subs if s.previous_amount and s.amount > s.previous_amount],
        "failed": [S.subscription(s) for s in subs if s.status == "failing"],
        "possibly_unused_or_duplicate": overlaps,
        "mandates": [S.mandate(m) for m in mandates],
        "mandates_without_subscription": mandate_only,
    }


class SubUpdate(BaseModel):
    status: str | None = None
    user_marked_unused: bool | None = None


@router.patch("/subscriptions/{sub_id}")
def update_subscription(sub_id: UUID, body: SubUpdate, db: Session = Depends(get_db),
                        user: User = Depends(current_user)):
    s = db.get(Subscription, sub_id)
    if not s or s.user_id != user.id:
        raise HTTPException(404)
    if body.status:
        s.status = body.status
    if body.user_marked_unused is not None:
        s.user_marked_unused = body.user_marked_unused
    db.commit()
    return S.subscription(s)


# ----------------------------------------------------------------- cash

class CashIn(BaseModel):
    text: str | None = None                 # free text: "₹80 auto, ₹150 lunch"
    description: str | None = None
    amount: float | None = None
    spent_on: date | None = None


@router.get("/cash")
def cash_overview(db: Session = Depends(get_db), user: User = Depends(current_user)):
    rows = db.execute(select(CashEntry, Transaction.needs_review).outerjoin(
        Transaction, CashEntry.transaction_id == Transaction.id).where(
            CashEntry.user_id == user.id, func.coalesce(Transaction.status, "") != muse.REMOVED)
                         .order_by(CashEntry.spent_on.desc(), CashEntry.created_at.desc()).limit(200)).all()
    entries = [x for x, _ in rows]
    history = db.scalars(select(ReminderHistory).where(ReminderHistory.user_id == user.id)
                         .order_by(ReminderHistory.sent_at.desc()).limit(20)).all()
    s, e = A.month_bounds()
    moved = {kind: float(db.scalar(select(func.coalesce(func.sum(Transaction.amount), 0)).where(
        Transaction.user_id == user.id, Transaction.transaction_type == kind, Transaction.status == "success",
        Transaction.transaction_date.between(s, e)))) for kind in (wallet.OUT, wallet.IN)}
    withdrawals = moved[wallet.OUT] - moved[wallet.IN]
    reported = sum(x.amount for x in entries if s.date() <= x.spent_on <= e.date())
    schedule = cash.due_reminder(db, user.id)
    db.commit()
    return {
        "entries": [{"id": str(x.id), "description": x.description, "amount": x.amount, "category": x.category,
                     "spent_on": x.spent_on.isoformat(), "channel": x.channel, "needs_review": bool(ask)}
                    for x, ask in rows],
        "wallet": wallet.expected(db, user.id),
        "month": {"withdrawn": moved[wallet.OUT], "deposited": moved[wallet.IN], "reported": round(reported, 2),
                  "unaccounted": round(max(withdrawals - reported, 0), 2)},
        "muse": muse.overview(db, user.id),
        "reminders": {**schedule, "whatsapp_configured": bool(user.whatsapp_number) and
                      (twilio.configured() or whatsapp.configured()),
                      "history": [{"sent_at": S.iso(h.sent_at), "status": h.status, "interval_days": h.interval_days_used,
                                   "entries_recorded": h.entries_recorded} for h in history]},
    }


@router.post("/cash")
def add_cash(body: CashIn, db: Session = Depends(get_db), user: User = Depends(current_user)):
    spent_on = body.spent_on or today_local()
    if body.text:
        items = parse_items(body.text)
    elif body.description and body.amount:
        items = [CashItem(body.description, body.amount, *categorise(body.description))]
    else:
        raise HTTPException(422, "Provide text, or description and amount")
    if not items:
        raise HTTPException(422, "No amounts found in that text")
    entries = cash.record_items(db, user.id, items, spent_on, "dashboard", raw=body.text)
    db.commit()
    return {"recorded": [{"description": e.description, "amount": e.amount, "category": e.category} for e in entries],
            "total": sum(e.amount for e in entries)}


class MoveIn(BaseModel):
    to_cash: bool
    amount: float = Field(gt=0, lt=1e8)
    on: date | None = None


@router.post("/cash/move")
def cash_move(body: MoveIn, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Bank to pocket, or pocket to bank. Your own money moving: never spending or income."""
    when = now_local() if body.on in (None, today_local()) else datetime.combine(body.on, datetime.min.time()).replace(hour=12)
    try:
        t = wallet.move(db, user.id, to_cash=body.to_cash, amount=round(body.amount, 2), when=when)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None
    db.commit()
    return S.txn(t)


class CountIn(BaseModel):
    amount: float = Field(ge=0, lt=1e8)
    note_gap: bool = False      # record the missing cash as spent


@router.post("/cash/count")
def cash_count(body: CountIn, db: Session = Depends(get_db), user: User = Depends(current_user)):
    was = wallet.expected(db, user.id)
    gap = round(was["amount"] - body.amount, 2) if was else 0
    if body.note_gap and gap > 0:
        cash.record_items(db, user.id, [CashItem("Cash I didn’t note", gap, "Other", "Uncategorised")], today_local(), "dashboard")
    wallet.set_count(db, user.id, body.amount)
    db.commit()
    return {"wallet": wallet.expected(db, user.id), "gap": gap}


class MuseIn(BaseModel):
    address: str = Field(max_length=120)


@router.post("/cash/muse")
def link_muse(body: MuseIn, db: Session = Depends(get_db), user: User = Depends(interactive_user)):
    """This Muse address is mine: read its cash logs, starting with those already received."""
    try:
        muse.link(db, user.id, body.address)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    db.commit()
    return muse.overview(db, user.id)


@router.delete("/cash/muse")
def unlink_muse(db: Session = Depends(get_db), user: User = Depends(interactive_user)):
    muse.unlink(db, user.id)
    db.commit()
    return muse.overview(db, user.id)


class ChatIn(BaseModel):
    text: str


@router.post("/cash/chat")
def cash_chat(body: ChatIn, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """The WhatsApp conversation, driven from the dashboard (also used for testing)."""
    reply = conversation.respond(db, user.id, body.text)
    db.commit()
    return {"reply": reply}


@router.post("/cash/reminders/send")
def cash_send_reminder(db: Session = Depends(get_db), user: User = Depends(current_user)):
    h = cash.send_reminder(db, user.id)
    sent = conversation.send(db, user, cash.REMINDER_TEXT) if user.whatsapp_number else {"ok": False}
    db.commit()
    return {"message": cash.REMINDER_TEXT, "sent_via_whatsapp": bool(sent.get("ok")), "error": sent.get("error"),
            "sent_at": S.iso(h.sent_at)}


# ----------------------------------------------------------------- assistant & insights

class Ask(BaseModel):
    question: str


@router.post("/assistant")
def ask(body: Ask, db: Session = Depends(get_db), user: User = Depends(current_user)):
    out = answer(db, user.id, body.question)
    db.commit()   # LLM fallback bookkeeping, if it ran
    return out


@router.post("/checkup")
def check_my_money(db: Session = Depends(get_db), user: User = Depends(current_user)):
    out = checkup.run(db, user.id)
    db.commit()     # the call log and daily cap
    return out


@router.post("/jobs/run")
def run_jobs(db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Background work on demand (the cron tick runs it too): receipt and order
    matching, subscription detection, insights, cash reminder expiry."""
    out = run_background_jobs(db, user.id)
    db.commit()
    return out


# ----------------------------------------------------------------- ingestion

class RawEmail(BaseModel):
    sender: str
    subject: str = ""
    body: str
    received_at: datetime | None = None
    message_id: str | None = None


@router.post("/ingest/email")
def ingest_raw(body: RawEmail, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Paste a bank alert or receipt (useful for testing parsers or forwarding)."""
    import hashlib
    mid = body.message_id or "manual-" + hashlib.sha256((body.sender + body.body).encode()).hexdigest()[:16]
    msg = EmailMessage(mid, body.sender.strip().lower(), body.subject, body.body,
                       to_local(body.received_at) if body.received_at else now_local())
    return ingest_email(db, user.id, msg, provider="manual")


@router.get("/emails/skipped")
def skipped_emails(db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Bank emails of the last 60 days that added nothing, and any that could
    not be read, so a missed payment can be spotted."""
    rows = db.scalars(select(EmailEvent).where(
        EmailEvent.user_id == user.id, EmailEvent.status.in_(("ignored", "failed")),
        EmailEvent.received_at >= now_local() - timedelta(days=60)).order_by(EmailEvent.received_at.desc())
        .limit(500)).all()

    def reason(e: EmailEvent) -> str:
        if e.status != "failed":
            return e.error or "Not a payment"
        plain = e.message_kind == "cash_log" or e.error in (google.IN_SPAM, google.UNPROVEN)
        return e.error if plain and e.error else "Ledger couldn’t read it"
    return [{"id": str(e.id), "sender": e.sender, "subject": e.subject, "received_at": S.iso(e.received_at),
             "unread": e.status == "failed", "reason": reason(e),
             "gmail_id": e.message_id if e.provider == "gmail" else None}
            for e in rows if e.status == "failed" or is_bank(e.sender or "")][:50]


# ----------------------------------------------------------------- settings

@router.get("/settings")
def settings(db: Session = Depends(get_db), user: User = Depends(current_user)):
    s = get_settings()
    rules = db.scalars(select(ClassificationRule).where(ClassificationRule.user_id == user.id)
                       .order_by(ClassificationRule.created_at.desc())).all()
    events = db.execute(select(EmailEvent.status, func.count()).where(EmailEvent.user_id == user.id)
                        .group_by(EmailEvent.status)).all()
    return {
        "accounts": [{"id": str(a.id), "name": a.name, "institution": a.institution, "type": a.account_type,
                      "mask": a.mask, "identifiers": a.identifiers} for a in
                     db.scalars(select(Account).where(Account.user_id == user.id)).all()],
        "rules": [_rule_dict(r) for r in rules],
        "categories": CATEGORIES,
        "merchants": [{"id": str(m.id), "name": m.name, "category": m.category, "subcategory": m.subcategory,
                       "patterns": m.patterns, "custom": m.user_id is not None}
                      for m in db.scalars(select(Merchant).where(
                          (Merchant.user_id == user.id) | (Merchant.user_id.is_(None))).order_by(Merchant.name)).all()],
        "ingestion": {"events": {k: v for k, v in events}, "receipts": db.scalar(
            select(func.count()).select_from(Receipt).where(Receipt.user_id == user.id)),
            "orders": db.scalar(select(func.count()).select_from(Order).where(Order.user_id == user.id)),
            "banks": KNOWN_BANKS, "unread_banks": sorted(state.get(db, user.id, UNREAD_BANKS_KEY))},
        "config": {"review_confidence_threshold": s.review_confidence_threshold,
                   "receipt_amount_tolerance": s.receipt_amount_tolerance,
                   "receipt_time_window_minutes": s.receipt_time_window_minutes,
                   "order_amount_tolerance": s.order_amount_tolerance,
                   "contact_match_threshold": s.contact_match_threshold,
                   "auth_mode": s.auth_mode, "database": s.database_url.split(":")[0].split("+")[0]},
    }


class AccountUpdate(BaseModel):
    identifiers: list[str]


@router.patch("/accounts/{account_id}")
def update_account(account_id: UUID, body: AccountUpdate, db: Session = Depends(get_db),
                   user: User = Depends(current_user)):
    a = db.get(Account, account_id)
    if not a or a.user_id != user.id:
        raise HTTPException(404)
    a.identifiers = [i.strip().lower() for i in body.identifiers if i.strip()]
    db.commit()
    return {"ok": True}


class RuleUpdate(BaseModel):
    is_active: bool


@router.patch("/rules/{rule_id}")
def update_rule(rule_id: UUID, body: RuleUpdate, db: Session = Depends(get_db), user: User = Depends(current_user)):
    r = db.get(ClassificationRule, rule_id)
    if not r or r.user_id != user.id:
        raise HTTPException(404)
    r.is_active = body.is_active
    db.commit()
    return _rule_dict(r)


class MerchantIn(BaseModel):
    name: str
    category: str
    subcategory: str | None = None
    patterns: list[str]


@router.post("/merchants")
def create_merchant(body: MerchantIn, db: Session = Depends(get_db), user: User = Depends(current_user)):
    m = Merchant(user_id=user.id, name=body.name, category=body.category, subcategory=body.subcategory,
                 patterns=[p.lower() for p in body.patterns])
    db.add(m)
    db.flush()
    for t in db.scalars(select(Transaction).where(Transaction.user_id == user.id,
                                                  Transaction.needs_review.is_(True))).all():
        apply_classification(db, t)
    db.commit()
    return {"id": str(m.id)}
