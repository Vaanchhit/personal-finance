"""Store parsed orders. One row per (merchant, order id): the 'placed' and
'delivered' emails for the same order update a single record."""
import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..ingestion.parsers.orders import ParsedOrder
from ..models import Order, OrderItem
from .categorize import brand_of, categorize, normalize_name

STATUS_RANK = {"placed": 0, "delivered": 1, "cancelled": 2}


def _items(user_id, order: Order, po: ParsedOrder) -> list[OrderItem]:
    out = []
    for n, it in enumerate(po.items):
        cat, sub = categorize(it.name, po.merchant)
        out.append(OrderItem(user_id=user_id, order_id=order.id, position=n, name=it.name[:200],
                             normalized_name=normalize_name(it.name) or it.name.lower()[:120],
                             quantity=it.quantity or 1, unit_price=it.unit_price, total_price=it.total_price,
                             brand=it.brand or brand_of(it.name), category=cat, subcategory=sub))
    return out


def normalize_ref(ref: str) -> str:
    """How an order reference is stored and looked up: trimmed, inner spaces removed, 80 chars max."""
    return re.sub(r"\s+", "", ref or "")[:80]


def record_order(db: Session, user_id, po: ParsedOrder, source_id=None) -> tuple[Order, bool]:
    po.order_ref = normalize_ref(po.order_ref)
    existing = db.scalar(select(Order).where(Order.user_id == user_id, Order.merchant == po.merchant,
                                             Order.order_ref == po.order_ref))
    if existing:
        if STATUS_RANK.get(po.status, 0) > STATUS_RANK.get(existing.status, 0):
            existing.status = po.status
        existing.order_time = min(existing.order_time, po.order_time)
        if existing.total is None and po.total is not None:
            existing.total = po.total
        if not existing.items and po.items:
            existing.items = _items(user_id, existing, po)
            existing.parser, existing.confidence = po.parser, po.confidence
        emails = list((existing.details or {}).get("emails", []))
        if source_id and str(source_id) not in emails:
            existing.details = {**(existing.details or {}), "emails": emails + [str(source_id)]}
        db.flush()
        return existing, False
    order = Order(user_id=user_id, merchant=po.merchant, order_ref=po.order_ref, order_time=po.order_time,
                  total=po.total, currency=po.currency, status=po.status, source_id=source_id, parser=po.parser,
                  confidence=po.confidence,
                  details={**po.details, "emails": [str(source_id)] if source_id else []}, match_reason=[])
    db.add(order)
    db.flush()
    order.items = _items(user_id, order, po)
    db.flush()
    return order, True


def serialize(o: Order, with_items: bool = True) -> dict:
    out = {"id": str(o.id), "merchant": o.merchant, "order_ref": o.order_ref,
           "order_time": o.order_time.isoformat() if o.order_time else None, "total": o.total,
           "status": o.status, "parser": o.parser, "confidence": o.confidence, "match_status": o.match_status,
           "match_confidence": o.match_confidence, "match_reason": o.match_reason or [],
           "transaction_id": str(o.transaction_id) if o.transaction_id else None,
           "fees": (o.details or {}).get("fees", {}), "discounts": (o.details or {}).get("discounts", {})}
    if with_items:
        out["items"] = [{"id": str(i.id), "name": i.name, "quantity": i.quantity, "unit_price": i.unit_price,
                         "total_price": i.total_price, "brand": i.brand, "category": i.category,
                         "subcategory": i.subcategory} for i in o.items]
    return out
