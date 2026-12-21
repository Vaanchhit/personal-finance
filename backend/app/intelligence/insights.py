"""Insights generated only from the ledger. Each one stores the numbers that
produced it (evidence), so the UI can show why it was said."""
from collections import defaultdict
from datetime import timedelta
from statistics import mean, pstdev

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..models import Insight, Subscription
from .analytics import by_category, is_expense, ledger, month_bounds, shift_month
from ..clock import now_local


def _inr(x: float) -> str:
    return f"₹{x:,.0f}"


def _pct(a: float, b: float) -> float:
    return (a - b) / b * 100 if b else 0.0


def generate(db: Session, user_id, month: str | None = None) -> list[Insight]:
    now = now_local()
    month = month or now.strftime("%Y-%m")
    s, e = month_bounds(month)
    prev = shift_month(month, -1)
    ps, pe = month_bounds(prev)
    cur_txns, prev_txns = ledger(db, user_id, s, e), ledger(db, user_id, ps, pe)

    # Compare like with like: if the month is in progress, compare against the
    # same number of days of last month.
    elapsed = min((now - s).days + 1, (e - s).days + 1) if s <= now <= e else (e - s).days + 1
    prev_cut = ps + timedelta(days=elapsed)
    prev_same = [t for t in prev_txns if t.transaction_date < prev_cut]
    partial = elapsed < (e - s).days + 1
    span = f"in the first {elapsed} days of the month" if partial else "this month"

    out: list[Insight] = []

    def add(kind, message, evidence, severity="info"):
        out.append(Insight(user_id=user_id, kind=kind, message=message, evidence=evidence,
                           severity=severity, period=month))

    # 1. category / subcategory movements
    cur_sub, prev_sub = by_category(cur_txns, "subcategory"), by_category(prev_same, "subcategory")
    for name, v in cur_sub.items():
        before = prev_sub.get(name, {}).get("net", 0)
        if before >= 500 and abs(v["net"] - before) >= 500 and abs(_pct(v["net"], before)) >= 20:
            pct = _pct(v["net"], before)
            word = "higher" if pct > 0 else "lower"
            add("category_change",
                f"Your {name.lower()} expenditure is {abs(pct):.0f}% {word} than last month "
                f"({_inr(v['net'])} vs {_inr(before)} {span}).",
                {"subcategory": name, "current": v["net"], "previous": before, "days_compared": elapsed},
                "notice" if pct > 0 else "info")

    # 2. transport in absolute terms
    cur_cat, prev_cat = by_category(cur_txns), by_category(prev_same)
    tc, tp = cur_cat.get("Transport", {}).get("net", 0), prev_cat.get("Transport", {}).get("net", 0)
    if tc and tp and abs(tc - tp) >= 300:
        add("transport", f"You've spent {_inr(tc)} on transport {span}, compared with {_inr(tp)} "
                         f"over the same period last month.", {"current": tc, "previous": tp})

    # 3. upcoming recurring payments
    subs = db.scalars(select(Subscription).where(
        Subscription.user_id == user_id, Subscription.status.in_(("active", "failing")),
        Subscription.next_expected_at.between(now, now + timedelta(days=7)))).all()
    if subs:
        total = sum(x.amount for x in subs)
        names = ", ".join(x.name for x in subs[:4])
        n = len(subs)
        add("upcoming_recurring",
            f"{'One recurring payment is' if n == 1 else f'{n} recurring payments are'} expected in the next "
            f"seven days ({names}; {_inr(total)} total).",
            {"subscriptions": [{"name": x.name, "amount": x.amount, "due": x.next_expected_at.isoformat()}
                               for x in subs]})

    # 4. price increases
    for sub in db.scalars(select(Subscription).where(Subscription.user_id == user_id,
                                                     Subscription.previous_amount.is_not(None))).all():
        if sub.amount > sub.previous_amount:
            add("price_increase", f"{sub.name} now charges {_inr(sub.amount)}, up from {_inr(sub.previous_amount)}.",
                {"subscription": sub.name, "amount": sub.amount, "previous": sub.previous_amount}, "notice")

    # 5. first-week concentration across the last three complete months
    shares = []
    for i in range(1, 4):
        m = shift_month(month, -i)
        ms, me = month_bounds(m)
        txns = [t for t in ledger(db, user_id, ms, me) if is_expense(t) and t.fixed_or_variable == "variable"]
        total = sum(t.amount for t in txns)
        if total:
            shares.append(sum(t.amount for t in txns if t.transaction_date.day <= 7) / total)
    if len(shares) == 3 and min(shares) > 0.3:
        avg = mean(shares) * 100
        add("timing_pattern",
            f"Your spending typically increases during the first week of the month — {avg:.0f}% of "
            f"discretionary spend over the last three months happened in days 1–7.",
            {"first_week_shares": [round(x, 3) for x in shares]})

    # 6. weekend food delivery
    food = [t for t in prev_txns + cur_txns if is_expense(t) and t.subcategory == "Food delivery"]
    if len(food) >= 8:
        days_span = max((max(t.transaction_date for t in food) - min(t.transaction_date for t in food)).days, 1)
        weeks = max(days_span / 7, 1)
        wkend = sum(t.amount for t in food if t.transaction_date.weekday() >= 5) / (2 * weeks)
        wkday = sum(t.amount for t in food if t.transaction_date.weekday() < 5) / (5 * weeks)
        if wkday and wkend > 1.4 * wkday:
            add("weekend_pattern", f"Food delivery spending is higher on weekends: about {_inr(wkend)} per weekend "
                                   f"day vs {_inr(wkday)} per weekday.", {"weekend_daily": wkend, "weekday_daily": wkday})

    # 7. unusual transactions (z-score within category, last 90 days)
    hist = ledger(db, user_id, now - timedelta(days=120), now)
    groups = defaultdict(list)
    for t in hist:
        if is_expense(t) and t.category:
            groups[t.category].append(t)
    for cat, items in groups.items():
        if len(items) < 8:
            continue
        amounts = [t.amount for t in items]
        mu, sd = mean(amounts), pstdev(amounts)
        for t in items:
            if t.transaction_date >= s and sd and (t.amount - mu) / sd > 3 and t.amount > 1000:
                add("anomaly", f"{_inr(t.amount)} at {t.counterparty_name or 'an unknown merchant'} on "
                               f"{t.transaction_date:%d %b} is unusually large for {cat} (typical: {_inr(mu)}).",
                    {"transaction_id": str(t.id), "amount": t.amount, "mean": mu, "stdev": sd}, "warning")

    # 8. failing subscriptions
    for sub in db.scalars(select(Subscription).where(Subscription.user_id == user_id,
                                                     Subscription.status == "failing")).all():
        add("failed_payment", f"The last {sub.name} renewal failed ({sub.failed_attempts} attempt"
                              f"{'s' if sub.failed_attempts != 1 else ''}).", {"subscription": sub.name}, "warning")

    db.execute(delete(Insight).where(Insight.user_id == user_id, Insight.period == month,
                                     Insight.dismissed.is_(False)))
    db.add_all(out)
    db.flush()
    return out


def latest(db: Session, user_id, month: str) -> list[Insight]:
    return db.scalars(select(Insight).where(Insight.user_id == user_id, Insight.period == month,
                                            Insight.dismissed.is_(False))).all()

