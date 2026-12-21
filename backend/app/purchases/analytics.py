"""Item-level analytics over the purchase journal. Cancelled orders are
excluded; amounts are what the order email says each line cost."""
from collections import defaultdict

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..intelligence.analytics import month_bounds
from ..models import Order, OrderItem


def _rows(db: Session, user_id, start_month: str, end_month: str):
    s, _ = month_bounds(start_month)
    _, e = month_bounds(end_month)
    return db.execute(select(OrderItem, Order).join(Order, Order.id == OrderItem.order_id).where(
        OrderItem.user_id == user_id, Order.status != "cancelled", Order.order_time.between(s, e))).all()


def item_categories(db: Session, user_id, start_month: str, end_month: str) -> list[dict]:
    agg: dict = defaultdict(lambda: {"amount": 0.0, "items": 0, "subcategories": defaultdict(float)})
    for item, _ in _rows(db, user_id, start_month, end_month):
        cat = item.category or "Uncategorised"
        agg[cat]["amount"] += item.total_price or 0
        agg[cat]["items"] += 1
        agg[cat]["subcategories"][item.subcategory or "Other"] += item.total_price or 0
    out = [{"category": k, "amount": round(v["amount"], 2), "items": v["items"],
            "subcategories": sorted(({"name": n, "amount": round(a, 2)} for n, a in v["subcategories"].items()),
                                    key=lambda r: -r["amount"])} for k, v in agg.items()]
    return sorted(out, key=lambda r: -r["amount"])


def top_and_repeat(db: Session, user_id, start_month: str, end_month: str, limit: int = 10) -> dict:
    groups: dict = defaultdict(lambda: {"amount": 0.0, "quantity": 0.0, "orders": set(), "name": "", "merchants": set(),
                                        "last": None, "category": None})
    for item, order in _rows(db, user_id, start_month, end_month):
        g = groups[item.normalized_name]
        g["name"] = g["name"] or item.name
        g["amount"] += item.total_price or 0
        g["quantity"] += item.quantity or 1
        g["orders"].add(order.id)
        g["merchants"].add(order.merchant)
        g["category"] = g["category"] or item.category
        g["last"] = max(g["last"], order.order_time) if g["last"] else order.order_time
    rows = [{"name": g["name"], "amount": round(g["amount"], 2), "quantity": g["quantity"], "orders": len(g["orders"]),
             "merchants": sorted(g["merchants"]), "category": g["category"],
             "last_bought": g["last"].isoformat() if g["last"] else None} for g in groups.values()]
    return {"top_items": sorted(rows, key=lambda r: -r["amount"])[:limit],
            "repeat_purchases": sorted((r for r in rows if r["orders"] >= 2),
                                       key=lambda r: (-r["orders"], -r["amount"]))[:limit]}


def by_merchant(db: Session, user_id, start_month: str, end_month: str) -> list[dict]:
    s, _ = month_bounds(start_month)
    _, e = month_bounds(end_month)
    rows = db.execute(select(Order.merchant, func.count(), func.coalesce(func.sum(Order.total), 0)).where(
        Order.user_id == user_id, Order.status != "cancelled", Order.order_time.between(s, e))
        .group_by(Order.merchant)).all()
    return sorted(({"merchant": m, "orders": n, "amount": round(float(a), 2)} for m, n, a in rows),
                  key=lambda r: -r["amount"])


def search_items(db: Session, user_id, *, search: str | None = None, merchant: str | None = None,
                 category: str | None = None, month: str | None = None, limit: int = 100, offset: int = 0):
    q = select(OrderItem, Order).join(Order, Order.id == OrderItem.order_id).where(OrderItem.user_id == user_id)
    if search:
        like = f"%{search.lower()}%"
        q = q.where(or_(func.lower(OrderItem.name).like(like), func.lower(OrderItem.brand).like(like),
                        func.lower(Order.merchant).like(like)))
    if merchant:
        q = q.where(Order.merchant == merchant)
    if category:
        q = q.where(OrderItem.category == category)
    if month:
        q = q.where(Order.order_time.between(*month_bounds(month)))
    total = db.scalar(select(func.count()).select_from(q.subquery()))
    rows = db.execute(q.order_by(Order.order_time.desc(), OrderItem.position).limit(limit).offset(offset)).all()
    return total, rows
