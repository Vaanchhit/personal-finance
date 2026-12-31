"""Financial semantics in one place. Every figure on every page goes through
these functions so 'expenditure' means the same thing everywhere:

  gross expenditure = successful debits whose accounting treatment is 'expense'
  reductions        = refunds + reimbursements (credits treated 'expense_reduction')
  flatmates' share  = their part of what you paid for the flat (app/flat.py)
  net expenditure   = gross − reductions − flatmates' share
  income            = credits treated 'income'
Transfers, investments, card-bill payments, ATM withdrawals, reversals and
failed payments are never expenditure."""
from calendar import monthrange
from collections import defaultdict
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Subscription, Transaction
from ..clock import now_local, today_local


def month_bounds(month: str | None = None) -> tuple[datetime, datetime]:
    d = datetime.strptime(month, "%Y-%m") if month else now_local()
    start = datetime(d.year, d.month, 1)
    end = datetime(d.year, d.month, monthrange(d.year, d.month)[1], 23, 59, 59)
    return start, end


def shift_month(month: str, delta: int) -> str:
    y, m = map(int, month.split("-"))
    m += delta
    while m < 1:
        m, y = m + 12, y - 1
    while m > 12:
        m, y = m - 12, y + 1
    return f"{y:04d}-{m:02d}"


def ledger(db: Session, user_id, start: datetime, end: datetime) -> list[Transaction]:
    return db.scalars(select(Transaction).where(
        Transaction.user_id == user_id, Transaction.status == "success",
        Transaction.transaction_date.between(start, end)).order_by(Transaction.transaction_date)).all()


def is_expense(t: Transaction) -> bool:
    return t.direction == "debit" and t.accounting_treatment == "expense"


def is_reduction(t: Transaction) -> bool:
    return t.direction == "credit" and t.accounting_treatment == "expense_reduction"


def is_income(t: Transaction) -> bool:
    return t.direction == "credit" and t.accounting_treatment == "income"


def totals(txns: list[Transaction]) -> dict:
    gross = sum(t.amount for t in txns if is_expense(t))
    refunds = sum(t.amount for t in txns if is_reduction(t) and t.transaction_type == "refund")
    reimb = sum(t.amount for t in txns if is_reduction(t) and t.transaction_type not in ("refund", "flat_share"))
    flatmates = sum(t.amount for t in txns if is_reduction(t) and t.transaction_type == "flat_share")
    income = sum(t.amount for t in txns if is_income(t))
    fixed = sum(t.amount for t in txns if is_expense(t) and t.fixed_or_variable == "fixed")
    net = gross - refunds - reimb - flatmates
    return {"gross_expenditure": round(gross, 2), "refunds": round(refunds, 2),
            "reimbursements": round(reimb, 2), "flatmates_share": round(flatmates, 2), "net_expenditure": round(net, 2),
            "income": round(income, 2), "savings": round(income - net, 2),
            "fixed": round(fixed, 2), "variable": round(gross - fixed, 2),
            "unreviewed": sum(1 for t in txns if t.needs_review)}


def by_category(txns: list[Transaction], level: str = "category") -> dict[str, dict]:
    out: dict = defaultdict(lambda: {"gross": 0.0, "reductions": 0.0, "net": 0.0, "count": 0})
    for t in txns:
        key = (getattr(t, level) or "Uncategorised")
        if is_expense(t):
            out[key]["gross"] += t.amount
            out[key]["count"] += 1
        elif is_reduction(t):
            out[key]["reductions"] += t.amount
    for v in out.values():
        v["net"] = round(v["gross"] - v["reductions"], 2)
        v["gross"], v["reductions"] = round(v["gross"], 2), round(v["reductions"], 2)
    return dict(sorted(out.items(), key=lambda kv: -kv[1]["net"]))


def by_merchant(txns: list[Transaction], limit: int = 12) -> list[dict]:
    out: dict = defaultdict(lambda: {"amount": 0.0, "count": 0, "category": None})
    for t in txns:
        if is_expense(t) and t.counterparty_type == "merchant":
            name = t.merchant.name if t.merchant else (t.counterparty_name or "Unknown")
            out[name]["amount"] += t.amount
            out[name]["count"] += 1
            out[name]["category"] = t.category
    rows = [{"merchant": k, **v, "amount": round(v["amount"], 2)} for k, v in out.items()]
    return sorted(rows, key=lambda r: -r["amount"])[:limit]


def running(txns: list[Transaction], start: datetime, end: datetime) -> list[float]:
    """Net spend so far at the end of each day, up to today for the month in progress."""
    days: dict[date, float] = defaultdict(float)
    for t in txns:
        if is_expense(t):
            days[t.transaction_date.date()] += t.amount
        elif is_reduction(t):
            days[t.transaction_date.date()] -= t.amount
    last = min(end.date(), today_local()) if start.date() <= today_local() else end.date()
    out, total, d = [], 0.0, start.date()
    while d <= last:
        total += days[d]
        out.append(round(total, 2))
        d += timedelta(days=1)
    return out


def pace(current: list[float], previous: list[float], complete: bool) -> dict:
    """This month's running spend beside last month's. A month in progress is
    compared at the same day, never against the whole of last month."""
    at = lambda xs, i: xs[i] if i < len(xs) else None  # noqa: E731
    if not current or not previous:
        same = 0.0
    else:
        same = previous[-1] if complete else previous[min(len(current), len(previous)) - 1]
    return {"days": [{"day": i + 1, "current": at(current, i), "previous": at(previous, i)}
                     for i in range(max(len(current), len(previous)))],
            "through_day": len(current), "complete": complete, "previous_same_point": same}


def daily(txns: list[Transaction], start: datetime, end: datetime) -> list[dict]:
    days: dict[date, float] = defaultdict(float)
    for t in txns:
        if is_expense(t):
            days[t.transaction_date.date()] += t.amount
        elif is_reduction(t):
            days[t.transaction_date.date()] -= t.amount
    last = min(end.date(), today_local()) if start.date() <= today_local() else end.date()
    out, d = [], start.date()
    while d <= last:
        out.append({"date": d.isoformat(), "day": d.day, "amount": round(max(days[d], 0), 2)})
        d += timedelta(days=1)
    return out


def day_of_week(txns: list[Transaction]) -> list[dict]:
    names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    sums, dates = defaultdict(float), defaultdict(set)
    for t in txns:
        if is_expense(t):
            wd = t.transaction_date.weekday()
            sums[wd] += t.amount
            dates[wd].add(t.transaction_date.date())
    return [{"day": names[i], "total": round(sums[i], 2),
             "average_per_spending_day": round(sums[i] / len(dates[i]), 2) if dates[i] else 0}
            for i in range(7)]


def monthly_series(db: Session, user_id, months: int = 6, end_month: str | None = None) -> list[dict]:
    end_month = end_month or now_local().strftime("%Y-%m")
    rows = []
    for i in range(months - 1, -1, -1):
        m = shift_month(end_month, -i)
        s, e = month_bounds(m)
        rows.append({"month": m, "label": s.strftime("%b %Y"), **totals(ledger(db, user_id, s, e))})
    return rows


def people_flows(txns: list[Transaction]) -> list[dict]:
    out: dict = defaultdict(lambda: {"sent": 0.0, "received": 0.0, "count": 0})
    for t in txns:
        if t.person_id:
            key = t.person.name
            out[key]["sent" if t.direction == "debit" else "received"] += t.amount
            out[key]["count"] += 1
    return sorted(({"person": k, **{kk: round(vv, 2) if isinstance(vv, float) else vv for kk, vv in v.items()}}
                   for k, v in out.items()), key=lambda r: -(r["sent"] + r["received"]))


def transport(txns: list[Transaction]) -> dict:
    rows: dict = defaultdict(lambda: {"amount": 0.0, "count": 0})
    for t in txns:
        if is_expense(t) and t.category == "Transport":
            key = t.merchant.name if t.merchant else (t.subcategory or "Other")
            rows[key]["amount"] += t.amount
            rows[key]["count"] += 1
    return {k: {"amount": round(v["amount"], 2), "count": v["count"]} for k, v in
            sorted(rows.items(), key=lambda kv: -kv[1]["amount"])}


def recurring_commitments(db: Session, user_id) -> dict:
    from ..subscriptions.detector import monthly_equivalent
    subs = db.scalars(select(Subscription).where(Subscription.user_id == user_id,
                                                 Subscription.status.in_(("active", "failing")))).all()
    monthly = sum(monthly_equivalent(s) for s in subs)
    return {"monthly": round(monthly, 2), "annual": round(monthly * 12, 2), "count": len(subs)}
