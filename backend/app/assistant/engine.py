"""Question answering over the structured ledger.

Questions are mapped to explicit queries (intents) over the analytics layer;
figures are never estimated from free text. Each answer returns the query it
ran, so the UI can show its working. Only when no intent matches, and an LLM
provider is configured, the question is answered from a compact summary of
aggregates (never raw transactions); every figure in it is computed here."""
import re
from calendar import month_abbr, month_name
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..classification.catalogue import CATEGORIES
from ..intelligence.analytics import (by_category, by_merchant, is_expense, is_income, ledger, month_bounds,
                                      monthly_series, shift_month, totals)
from ..models import Merchant, Person, Subscription, Transaction
from ..clock import now_local


def _inr(x: float) -> str:
    return f"₹{x:,.0f}"


def _months_in(q: str, now: datetime) -> tuple[datetime, datetime, str] | None:
    ql = q.lower()
    if "last month" in ql:
        m = shift_month(now.strftime("%Y-%m"), -1)
        s, e = month_bounds(m)
        return s, e, s.strftime("%B %Y")
    if "this month" in ql:
        s, e = month_bounds(now.strftime("%Y-%m"))
        return s, e, s.strftime("%B %Y")
    for i in range(1, 13):
        if re.search(rf"\b({month_name[i].lower()}|{month_abbr[i].lower()})\b", ql):
            year_m = re.search(r"\b(20\d{2})\b", ql)
            year = int(year_m.group(1)) if year_m else (now.year if i <= now.month else now.year - 1)
            s, e = month_bounds(f"{year}-{i:02d}")
            return s, e, s.strftime("%B %Y")
    m = re.search(r"last (\d+|three|six|two) months", ql)
    if m:
        n = {"two": 2, "three": 3, "six": 6}.get(m.group(1)) or int(m.group(1))
        s, _ = month_bounds(shift_month(now.strftime("%Y-%m"), -(n - 1)))
        return s, now, f"the last {n} months"
    return None


def _find_category(db: Session, q: str):
    ql = q.lower()
    synonyms = {"food delivery": ("subcategory", "Food delivery"), "groceries": ("subcategory", "Groceries"),
                "rent": ("subcategory", "Rent"), "eating out": ("subcategory", "Restaurants"),
                "restaurants": ("subcategory", "Restaurants"), "subscriptions": ("category", "Subscriptions"),
                "travel": ("category", "Travel"), "shopping": ("category", "Shopping"),
                "transport": ("category", "Transport"), "bills": ("category", "Bills & Utilities"),
                "utilities": ("category", "Bills & Utilities"), "health": ("category", "Health"),
                "entertainment": ("category", "Entertainment"), "food": ("category", "Food")}
    for word, hit in synonyms.items():
        if re.search(rf"\b{word}\b", ql):
            return hit
    for cat, subs in CATEGORIES.items():
        if cat.lower() in ql:
            return ("category", cat)
        for sub in subs:
            if sub.lower() in ql:
                return ("subcategory", sub)
    return None


def _find_merchants(db: Session, user_id, q: str) -> list[Merchant]:
    ql = q.lower()
    rows = db.scalars(select(Merchant).where((Merchant.user_id == user_id) | (Merchant.user_id.is_(None)))).all()
    return [m for m in rows if re.search(rf"\b{re.escape(m.name.lower())}\b", ql)]


def _find_person(db: Session, user_id, q: str) -> Person | None:
    ql = q.lower()
    for p in db.scalars(select(Person).where(Person.user_id == user_id)).all():
        first = p.name.split()[0].lower()
        if re.search(rf"\b({re.escape(p.name.lower())}|{re.escape(first)})\b", ql):
            return p
    return None


def answer(db: Session, user_id, question: str, now: datetime | None = None) -> dict:
    now = now or now_local()
    q = question.strip()
    ql = q.lower()
    period = _months_in(q, now)

    # --- upcoming recurring payments
    if re.search(r"upcoming|recurring|renewal|due", ql) and "spend" not in ql:
        subs = db.scalars(select(Subscription).where(
            Subscription.user_id == user_id, Subscription.status.in_(("active", "failing")),
            Subscription.next_expected_at.between(now, now + timedelta(days=30)))
            .order_by(Subscription.next_expected_at)).all()
        if not subs:
            return {"answer": "No recurring payments are expected in the next 30 days.", "intent": "upcoming_recurring",
                    "data": []}
        rows = [{"name": s.name, "amount": s.amount, "due": s.next_expected_at.strftime("%d %b"),
                 "cadence": s.cadence} for s in subs]
        lines = "; ".join(f"{r['name']} {_inr(r['amount'])} on {r['due']}" for r in rows)
        return {"answer": f"{len(rows)} recurring payments in the next 30 days, {_inr(sum(s.amount for s in subs))} "
                          f"total: {lines}.", "intent": "upcoming_recurring", "data": rows}

    # --- savings target / budget
    m = re.search(r"save\s*(?:₹|rs\.?|inr)?\s*([\d,]+)\s*(k|thousand|lakh)?", ql)
    if m and ("how much can i spend" in ql or "budget" in ql or "spend" in ql):
        target = float(m.group(1).replace(",", "")) * {"k": 1e3, "thousand": 1e3, "lakh": 1e5}.get(m.group(2) or "", 1)
        cur = now.strftime("%Y-%m")
        s, e = month_bounds(cur)
        t = totals(ledger(db, user_id, s, e))
        hist = monthly_series(db, user_id, 4, shift_month(cur, -1))
        incomes = [h["income"] for h in hist if h["income"]]
        income = max(t["income"], sum(incomes) / len(incomes) if incomes else 0)
        remaining_recurring = sum(x.amount for x in db.scalars(select(Subscription).where(
            Subscription.user_id == user_id, Subscription.status.in_(("active", "failing")),
            Subscription.next_expected_at.between(now, e))).all())
        left = income - target - t["net_expenditure"] - remaining_recurring
        days_left = max((e.date() - now.date()).days + 1, 1)
        msg = (f"Based on {_inr(income)} income this month, you've spent {_inr(t['net_expenditure'])} (net) and have "
               f"{_inr(remaining_recurring)} of recurring payments still due. To save {_inr(target)}, you can spend "
               f"about {_inr(max(left, 0))} more this month" +
               (f" — roughly {_inr(max(left, 0) / days_left)} a day for the remaining {days_left} days." if left > 0 else
                f". You're already {_inr(-left)} over that target."))
        return {"answer": msg, "intent": "budget", "data": {"income": income, "spent_net": t["net_expenditure"],
                "recurring_remaining": remaining_recurring, "target": target, "available": round(left, 2)}}

    # --- category growth
    if re.search(r"grown|grew|increase[d]? the most|growing", ql):
        n = 3
        cur = now.strftime("%Y-%m")
        first = by_category(ledger(db, user_id, *month_bounds(shift_month(cur, -n))))
        last = by_category(ledger(db, user_id, *month_bounds(shift_month(cur, -1))))
        growth = sorted(((k, last[k]["net"] - first.get(k, {}).get("net", 0)) for k in last), key=lambda kv: -kv[1])
        if not growth or growth[0][1] <= 0:
            return {"answer": "No category has grown over the last three months.", "intent": "category_growth", "data": []}
        k, d = growth[0]
        before = first.get(k, {}).get("net", 0)
        return {"answer": f"{k} has grown the most: {_inr(before)} in {month_bounds(shift_month(cur, -n))[0]:%B} → "
                          f"{_inr(last[k]['net'])} in {month_bounds(shift_month(cur, -1))[0]:%B} (+{_inr(d)}).",
                "intent": "category_growth", "data": [{"category": c, "change": round(v, 2)} for c, v in growth[:5]]}

    # --- transfers to / from a person
    person = _find_person(db, user_id, q)
    if person:
        s, e, label = period or (datetime(2000, 1, 1), now, "in total")
        rows = db.scalars(select(Transaction).where(Transaction.user_id == user_id, Transaction.person_id == person.id,
                                                    Transaction.status == "success",
                                                    Transaction.transaction_date.between(s, e))).all()
        sent = sum(t.amount for t in rows if t.direction == "debit")
        recv = sum(t.amount for t in rows if t.direction == "credit")
        span = label if label == "in total" else f"in {label}"
        return {"answer": f"You've sent {person.name} {_inr(sent)} and received {_inr(recv)} {span} "
                          f"({len(rows)} transactions; net {_inr(sent - recv)} {'out' if sent >= recv else 'in'}).",
                "intent": "person_flows", "data": {"person": person.name, "sent": sent, "received": recv}}

    # --- spend on merchants
    merchants = _find_merchants(db, user_id, q)
    if merchants:
        s, e, label = period or (*month_bounds(now.strftime("%Y-%m")), now.strftime("%B %Y"))
        ids = [m.id for m in merchants]
        txns = [t for t in ledger(db, user_id, s, e) if t.merchant_id in ids]
        parts = []
        for m in merchants:
            amt = sum(t.amount for t in txns if t.merchant_id == m.id and is_expense(t))
            cnt = sum(1 for t in txns if t.merchant_id == m.id and is_expense(t))
            parts.append((m.name, amt, cnt))
        total = sum(p[1] for p in parts)
        detail = ", ".join(f"{n} {_inr(a)} ({c} payment{'s' if c != 1 else ''})" for n, a, c in parts)
        return {"answer": f"You spent {_inr(total)} on {' and '.join(m.name for m in merchants)} in {label}: {detail}.",
                "intent": "merchant_spend", "data": [{"merchant": n, "amount": a, "count": c} for n, a, c in parts]}

    # --- spend on a category
    cat = _find_category(db, q)
    if cat or re.search(r"how much did i spend|total spend|spent", ql):
        s, e, label = period or (*month_bounds(now.strftime("%Y-%m")), now.strftime("%B %Y"))
        txns = ledger(db, user_id, s, e)
        if cat:
            level, name = cat
            row = by_category(txns, level).get(name, {"gross": 0, "reductions": 0, "net": 0, "count": 0})
            extra = f" (gross {_inr(row['gross'])}, less {_inr(row['reductions'])} refunds/reimbursements)" \
                if row["reductions"] else ""
            return {"answer": f"You spent {_inr(row['net'])} on {name.lower()} in {label}{extra} across "
                              f"{row['count']} transactions.", "intent": "category_spend",
                    "data": {"level": level, "name": name, **row, "period": label}}
        t = totals(txns)
        return {"answer": f"In {label} you spent {_inr(t['net_expenditure'])} net ({_inr(t['gross_expenditure'])} gross, "
                          f"less {_inr(t['refunds'] + t['reimbursements'])} refunds and reimbursements).",
                "intent": "total_spend", "data": t}

    if re.search(r"income|earn|salary", ql):
        s, e, label = period or (*month_bounds(now.strftime("%Y-%m")), now.strftime("%B %Y"))
        inc = sum(t.amount for t in ledger(db, user_id, s, e) if is_income(t))
        return {"answer": f"Income received in {label}: {_inr(inc)}.", "intent": "income", "data": {"income": inc}}

    if "review" in ql:
        n = db.scalar(select(func.count()).select_from(Transaction).where(
            Transaction.user_id == user_id, Transaction.needs_review.is_(True)))
        return {"answer": f"{n} transactions are waiting in the review queue.", "intent": "review_count", "data": n}

    fallback = _llm_fallback(db, user_id, q, now)
    if fallback:
        return fallback
    return {"answer": "I can answer questions about spending by category, merchant or month, transfers with people, "
                      "recurring payments, income, and how much you can spend to hit a savings goal. "
                      "Try: 'How much did I spend on food in November?'",
            "intent": "unknown", "data": None}


def summary_for_llm(db: Session, user_id, now: datetime) -> dict:
    """Aggregates only: totals, categories, merchants, item categories and
    recurring payments. No transaction rows, descriptions or people."""
    from ..purchases.analytics import item_categories
    cur = now.strftime("%Y-%m")
    months = monthly_series(db, user_id, 6, cur)
    this = ledger(db, user_id, *month_bounds(cur))
    last = ledger(db, user_id, *month_bounds(shift_month(cur, -1)))
    six_months_start = month_bounds(shift_month(cur, -5))[0]

    def cats(txns):
        return {k: v["net"] for k, v in sorted(by_category(txns).items(), key=lambda kv: -kv[1]["net"]) if v["net"] > 0}
    subs = db.scalars(select(Subscription).where(Subscription.user_id == user_id,
                                                 Subscription.status.in_(("active", "failing")))).all()
    return {
        "today": now.date().isoformat(), "currency": "INR",
        "months": [{k: m[k] for k in ("month", "income", "gross_expenditure", "net_expenditure", "savings", "fixed",
                                      "variable") if k in m} for m in months],
        "this_month_by_category": cats(this), "last_month_by_category": cats(last),
        "this_month_by_subcategory": {k: v["net"] for k, v in by_category(this, "subcategory").items() if v["net"] > 0},
        "top_merchants_6m": by_merchant(ledger(db, user_id, six_months_start, month_bounds(cur)[1]), 10),
        "item_categories_3m": item_categories(db, user_id, shift_month(cur, -2), cur)[:10],
        "subscriptions": [{"name": x.name, "amount": x.amount, "cadence": x.cadence,
                           "next": x.next_expected_at.date().isoformat() if x.next_expected_at else None} for x in subs],
    }


def _llm_fallback(db: Session, user_id, question: str, now: datetime) -> dict | None:
    from ..llm import extract as llm
    from ..llm.providers import get_provider
    if not get_provider().enabled:
        return None
    summary = summary_for_llm(db, user_id, now)
    out, how = llm.assistant(db, user_id, question, summary)
    if not out or not out.answerable:
        return None
    return {"answer": out.answer, "intent": "llm_fallback", "data": {"source": "summary of your ledger", "llm": how},
            "llm": True}

