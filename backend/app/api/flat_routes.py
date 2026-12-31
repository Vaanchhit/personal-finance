"""The Flat page: who lives there, what was bought for it, who owes whom."""
from datetime import date, datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .. import flat
from ..cash import service as cash
from ..cash.parser import CashItem
from ..clock import now_local, today_local
from ..db import get_db
from ..intelligence.analytics import month_bounds
from ..models import Person, Transaction, User
from ..processing.ledger import add_manual, recheck
from . import serialize as S
from .deps import Month, current_user
from .routes import _get_or_create_person, _get_txn

router = APIRouter(prefix="/api/flat")
Kind = Literal[tuple(flat.KINDS)]


def _when(on: date | None) -> datetime:
    return now_local().replace(microsecond=0) if on in (None, today_local()) else \
        datetime.combine(on, datetime.min.time()).replace(hour=12)


def _flatmate(db: Session, user: User, person_id: UUID) -> Person:
    p = db.get(Person, person_id)
    # someone who moved out can still settle what is open
    if not p or p.user_id != user.id or str(p.id) not in flat.balances(db, user.id):
        raise HTTPException(404, "That isn’t one of your flatmates")
    return p


@router.get("")
def overview(month: Month = None, db: Session = Depends(get_db), user: User = Depends(current_user)):
    s, e = month_bounds(month)
    return flat.overview(db, user.id, s, e)


class Payee(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    kind: Kind = "househelp"


class Setup(BaseModel):
    members: list[str] = Field(max_length=12)       # names, without you
    always: list[Payee] = Field(default_factory=list, max_length=30)


@router.put("")
def setup(body: Setup, db: Session = Depends(get_db), user: User = Depends(current_user)):
    names = list({n.strip().lower(): n.strip()[:80] for n in body.members if n.strip()}.values())
    if body.always and not names:
        raise HTTPException(422, "Add your flatmates first")
    flat.save(db, user.id, [_get_or_create_person(db, user, n) for n in names], [p.model_dump() for p in body.always])
    cleared = recheck(db, user.id) if body.always else 0      # waiting payments to these payees are answered now
    db.commit()
    s, e = month_bounds(None)
    return {**flat.overview(db, user.id, s, e), "cleared": cleared}


class ItemIn(BaseModel):
    amount: float = Field(gt=0, lt=1e8)
    paid_by: UUID | None = None         # None: you, in cash
    kind: Kind = "groceries"
    note: str | None = Field(None, max_length=80)
    on: date | None = None
    share_only: bool = False            # the amount is just your part


@router.post("/items")
def add_item(body: ItemIn, db: Session = Depends(get_db), user: User = Depends(current_user)):
    if not flat.members(db, user.id):
        raise HTTPException(422, "Add your flatmates first")
    note = (body.note or "").strip() or None
    try:
        if body.paid_by:
            t = flat.add_theirs(db, user.id, _flatmate(db, user, body.paid_by), body.amount, body.kind, note, _when(body.on),
                                body.share_only)
        else:
            label, category, sub = flat.KINDS[body.kind]
            e = cash.record_items(db, user.id, [CashItem(note or label, round(body.amount, 2), category, sub)],
                                  body.on or today_local(), "dashboard")[0]
            t = db.get(Transaction, e.transaction_id)
            t.category, t.subcategory = category, sub
            flat.split(db, t)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    db.commit()
    return S.txn(t)


class SettleIn(BaseModel):
    person_id: UUID
    amount: float = Field(gt=0, lt=1e8)
    received: bool                      # they gave you cash; otherwise you gave them


@router.post("/settle")
def settle_in_cash(body: SettleIn, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Cash between you and a flatmate. UPI payments arrive from the bank and are answered in Review."""
    p = _flatmate(db, user, body.person_id)
    t = add_manual(db, user.id, amount=body.amount, direction="credit" if body.received else "debit",
                   when=now_local().replace(microsecond=0), description=p.name, category="Transfers", subcategory="Flat",
                   transaction_type=flat.SETTLEMENT,
                   accounting_treatment="asset_movement" if body.received else "liability_movement")
    t.person_id, t.counterparty_type = p.id, "person"
    db.commit()
    return S.txn(t)


@router.post("/mine/{txn_id}")
def only_mine(txn_id: UUID, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Not for the flat: stop offering it."""
    flat.only_mine(db, _get_txn(db, user, txn_id))
    db.commit()
    return {"ok": True}
