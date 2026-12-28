"""Purchase journal: orders, their line items and item-level analytics."""
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..intelligence.analytics import shift_month
from ..matching.orders import link_manually
from ..models import Order, Transaction, User
from ..purchases import analytics as PA
from ..purchases.service import serialize
from .deps import Month, current_user
from ..clock import now_local

router = APIRouter(prefix="/api")


@router.get("/purchases")
def purchases(search: str | None = None, merchant: str | None = None, category: str | None = None,
              month: Month = None, limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0, le=1_000_000),
              db: Session = Depends(get_db), user: User = Depends(current_user)):
    total, rows = PA.search_items(db, user.id, search=search, merchant=merchant, category=category, month=month,
                                  limit=limit, offset=offset)
    merchants = sorted(set(db.scalars(select(Order.merchant).where(Order.user_id == user.id).distinct()).all()))
    return {"total": total, "merchants": merchants, "items": [{
        "id": str(i.id), "name": i.name, "quantity": i.quantity, "unit_price": i.unit_price,
        "total_price": i.total_price, "brand": i.brand, "category": i.category, "subcategory": i.subcategory,
        "order_id": str(o.id), "order_ref": o.order_ref, "merchant": o.merchant, "order_time": o.order_time.isoformat(),
        "order_status": o.status, "transaction_id": str(o.transaction_id) if o.transaction_id else None,
        "match_status": o.match_status} for i, o in rows]}


@router.get("/purchases/summary")
def purchases_summary(months: int = Query(6, ge=1, le=24), month: Month = None,
                      db: Session = Depends(get_db), user: User = Depends(current_user)):
    end = month or now_local().strftime("%Y-%m")
    start = shift_month(end, -(months - 1))
    return {"range": {"from": start, "to": end, "months": months},
            "categories": PA.item_categories(db, user.id, start, end),
            "merchants": PA.by_merchant(db, user.id, start, end),
            **PA.top_and_repeat(db, user.id, start, end)}


@router.get("/orders/{order_id}")
def get_order(order_id: UUID, db: Session = Depends(get_db), user: User = Depends(current_user)):
    o = db.get(Order, order_id)
    if not o or o.user_id != user.id:
        raise HTTPException(404, "Order not found")
    return serialize(o)


class LinkIn(BaseModel):
    transaction_id: UUID | None = None


@router.put("/orders/{order_id}/transaction")
def link_order(order_id: UUID, body: LinkIn, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Confirm which payment an order belongs to (or unlink with null)."""
    o = db.get(Order, order_id)
    if not o or o.user_id != user.id:
        raise HTTPException(404, "Order not found")
    t = None
    if body.transaction_id:
        t = db.get(Transaction, body.transaction_id)
        if not t or t.user_id != user.id:
            raise HTTPException(404, "Transaction not found")
    try:
        link_manually(db, o, t)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    db.commit()
    return serialize(o)
