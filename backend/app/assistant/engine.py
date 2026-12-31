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

from .. import flat
from ..classification.catalogue import CATEGORIES
from ..intelligence.analytics import (by_category, by_merchant, is_expense, is_income, ledger, month_bounds,
                                      monthly_series, shift_month, totals)
from ..models import Merchant, Person, Reimbursement, Subscription, Transaction
from ..clock import now_local


def _inr(x: float) -> str:
    return f"₹{x:,.0f}"


def _months_in(q: str, now: datetime) -> tuple[datetime, datetime, str] | None:
    ql = q.lower()
    if "last month" in ql:
        m = shift_month(now.strftime("%Y-%m"), -1)
        s, e = month_bounds(m)
        return s, e, s.strftime("%B %Y")
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    week = day - timedelta(days=now.weekday())
    end = timedelta(days=1) - timedelta(microseconds=1)
    for words, start, stop in (("today", day, day + end), ("yesterday", day - timedelta(days=1), day - timedelta(days=1) + end),
                               ("this week", week, now), ("last week", week - timedelta(days=7), week - timedelta(microseconds=1)),
                               ("this year", day.replace(month=1, day=1), now)):
        if re.search(rf"\b{words}\b", ql):
            return start, stop, words
    if "this month" in ql:
        s, e = month_bounds(now.strftime("%Y-%m"))
        return s, e, s.strftime("%B %Y")
    for i in range(1, 13):
        if re.search(rf"\b({month_name[i].lower()}|{month_abbr[i].lower()})\b", re.sub(r"\bmay (i|have)\b", "", ql)):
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


def _when(label: str) -> str:
    return label if label in ("today", "yesterday", "this week", "last week", "this year", "in total") else f"in {label}"


def _day(d: datetime) -> str:
    return f"{d.day} {d:%B %Y}"


# Words that say when or how, not what: whatever is left after them is the thing being asked about.
_PERIOD = re.compile(rf"\b((in|during|for|over)\s+)?((the\s+)?(last|past|this)\s+(\w+\s+)?(months?|weeks?|year)|today|yesterday|"
                     rf"({'|'.join([*month_name[1:], *month_abbr[1:]]).lower()})(\s+20\d\d)?)\b")
_FILLER = {"the", "my", "a", "an", "all", "everything", "anything", "stuff", "things", "total", "so", "far", "overall", "it", "me",
           "average", "money", "month", "now", "and", "please"}


def _topic(q: str) -> str | None:
    """What "spent on X" names, once the time words are gone."""
    m = re.search(r"\b(?:on|for|at)\s+(.+?)(?:\s+(?:did|do|have|has|was|is)\b.*)?$", _PERIOD.sub(" ", q.lower()).strip(" ?.!"))
    words = [w for w in re.findall(r"[\w&'-]+", m.group(1)) if w not in _FILLER] if m else []
    return " ".join(words) or None


def _find_category(db: Session, q: str):
    ql = q.lower()
    synonyms = {"food delivery": ("subcategory", "Food delivery"), "groceries": ("subcategory", "Groceries"),
                "rent": ("subcategory", "Rent"), "eating out": ("subcategory", "Restaurants"),
                "restaurants": ("subcategory", "Restaurants"), "subscriptions": ("category", "Subscriptions"),
                "travel": ("category", "Travel"), "shopping": ("category", "Shopping"),
                "transport": ("category", "Transport"), "bills": ("category", "Bills & Utilities"),
                "utilities": ("category", "Bills & Utilities"), "health": ("category", "Health"),
                "entertainment": ("category", "Entertainment"), "food": ("category", "Food"),
                "petrol|diesel": ("subcategory", "Fuel"), "cabs?|taxis?|rides?": ("subcategory", "Ride-hailing"),
                "autos?|rickshaws?": ("subcategory", "Auto"), "coffee|chai|cafes?": ("subcategory", "Cafe"),
                "medicines?": ("subcategory", "Pharmacy"), "gym": ("subcategory", "Fitness"),
                "clothes": ("subcategory", "Clothing"), "grocery": ("subcategory", "Groceries")}
    for word, hit in synonyms.items():
        if re.search(rf"\b({word})\b", ql):
            return hit
    for cat, subs in CATEGORIES.items():
        if re.search(rf"\b{re.escape(cat.lower())}\b", ql):
            return ("category", cat)
        for sub in subs:
            if re.search(rf"\b{re.escape(sub.lower())}\b", ql):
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


def _friends(db: Session, user_id, s: datetime, e: datetime, label: str) -> dict:
    """Money to and from people. Rent and other bills paid to a person are left out, and
    payments still waiting in Review are named separately rather than guessed at."""
    rows = [t for t in ledger(db, user_id, s, e) if t.counterparty_type == "person" or t.person_id]
    waiting = [t for t in rows if t.needs_review and t.direction == "debit"]
    known = [t for t in rows if not t.needs_review and t.transaction_type not in ("bill", "subscription", "own_transfer")
             and (t.person_id or t.transaction_type not in ("purchase", "shared_expense"))]     # those went to a shop
    names = {p.id: p.name for p in db.scalars(select(Person).where(Person.user_id == user_id)).all()}
    people: dict[str, dict] = {}
    for t in known:
        row = people.setdefault(names.get(t.person_id) or t.counterparty_name or "Someone", {"sent": 0.0, "received": 0.0})
        row["sent" if t.direction == "debit" else "received"] += t.amount
    ranked = sorted(({"person": n, **{k: round(v, 2) for k, v in x.items()}} for n, x in people.items()),
                    key=lambda x: -(x["sent"] + x["received"]))
    sent, received = sum(x["sent"] for x in ranked), sum(x["received"] for x in ranked)
    if ranked:
        to = [x for x in ranked if x["sent"]]
        text = f"You've sent {_inr(sent)} to friends {_when(label)}"
        if to:
            text += ": " + ", ".join(f"{x['person']} {_inr(x['sent'])}" for x in to[:5])
            text += f" and {len(to) - 5} more" if len(to) > 5 else ""
        text += f". They've sent you {_inr(received)}." if received else "."
    else:
        text = f"I found no confirmed payments to friends {_when(label)}."
    if waiting:
        n = len(waiting)
        text += (f" {n} more payment{'s' if n > 1 else ''} to people ({_inr(sum(t.amount for t in waiting))}) "
                 f"{'are' if n > 1 else 'is'} waiting for your answer in Review, so this may go up.")
    return {"answer": text, "intent": "friends", "data": ranked}


def _owed(db: Session, user_id, now: datetime) -> dict:
    names = {p.id: p.name for p in db.scalars(select(Person).where(Person.user_id == user_id)).all()}
    net: dict[str, float] = {}
    for r in db.scalars(select(Reimbursement).where(Reimbursement.user_id == user_id,
                                                    Reimbursement.status.in_(("outstanding", "partial")))).all():
        n = names.get(r.person_id, "Someone")
        net[n] = net.get(n, 0) + r.amount_expected - r.amount_received
    for t in ledger(db, user_id, datetime(2000, 1, 1), now):
        if t.transaction_type in ("loan", "loan_repayment"):
            n = names.get(t.person_id) or t.counterparty_name or "Someone"
            net[n] = net.get(n, 0) + (t.amount if t.direction == "debit" else -t.amount)
    for pid, v in flat.balances(db, user_id, now).items():
        n = next((x for i, x in names.items() if str(i) == pid), "Someone")
        net[n] = net.get(n, 0) + v
    rows = sorted(({"person": n, "owes_you": round(v, 2)} for n, v in net.items() if abs(v) >= 1), key=lambda x: -x["owes_you"])
    owed, owe = [x for x in rows if x["owes_you"] > 0], [x for x in rows if x["owes_you"] < 0]
    parts = []
    if owed:
        parts.append("You're owed " + ", ".join(f"{_inr(x['owes_you'])} by {x['person']}" for x in owed) + ".")
    if owe:
        parts.append("You owe " + ", ".join(f"{_inr(-x['owes_you'])} to {x['person']}" for x in owe) + ".")
    return {"answer": " ".join(parts) or "Everything is settled: no one owes you, and you owe no one.", "intent": "owed", "data": rows}


def _flat(db: Session, user_id, s: datetime, e: datetime, label: str) -> dict:
    v = flat.overview(db, user_id, s, e)
    if not v["members"]:
        return {"answer": "Your flat isn't set up yet. Add your flatmates on the Flat page.", "intent": "flat", "data": None}
    m, net = v["month"], v["net"]
    text = f"The flat cost {_inr(m['flat_total'])} {_when(label)}, and your share is {_inr(m['your_share'])}."
    text += f" Overall you owe your flatmates {_inr(-net)}." if net <= -1 else \
        f" Overall your flatmates owe you {_inr(net)}." if net >= 1 else " You're all even."
    return {"answer": text, "intent": "flat", "data": [{"person": p["name"], "owes_you": p["owes_you"]} for p in v["people"]]}


def answer(db: Session, user_id, question: str, now: datetime | None = None) -> dict:
    """The answer, plus an honest word when the question reaches back before Ledger's first record."""
    now = now or now_local()
    out = _answer(db, user_id, question, now)
    period = _months_in(question, now)
    if not period or out["intent"] in ("unknown", "llm_fallback", "budget", "upcoming_recurring", "category_growth", "owed", "flat", "review_count"):
        return out
    s, e, label = period
    first = db.scalar(select(func.min(Transaction.transaction_date)).where(
        Transaction.user_id == user_id, Transaction.status == "success"))
    if first is None:
        return {"answer": "Ledger has no payments yet, so there is nothing to add up.", "intent": "no_records", "data": None}
    if e < first:
        return {"answer": f"I can't say: Ledger has no records {'for' if _when(label).startswith('in ') else 'from'} {label}. "
                          f"The first payment it knows about is from {_day(first)}.",
                "intent": "no_records", "data": None}
    if (first - s).days > 3:
        out["answer"] += f" Ledger's records only start on {_day(first)}."
    return out


def _answer(db: Session, user_id, question: str, now: datetime) -> dict:
    q = question.strip()
    ql = q.lower()
    period = _months_in(q, now)

    # --- upcoming recurring payments
    if re.search(r"\b(upcoming|recurring|renewals?|due)\b", ql) and "spend" not in ql:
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
        if not first:
            return {"answer": "I can't compare yet: that needs payments from at least three months back.",
                    "intent": "category_growth", "data": []}
        growth = sorted(((k, last[k]["net"] - first.get(k, {}).get("net", 0)) for k in last), key=lambda kv: -kv[1])
        if not growth or growth[0][1] <= 0:
            return {"answer": "No category has grown over the last three months.", "intent": "category_growth", "data": []}
        k, d = growth[0]
        before = first.get(k, {}).get("net", 0)
        return {"answer": f"{k} has grown the most: {_inr(before)} in {month_bounds(shift_month(cur, -n))[0]:%B} → "
                          f"{_inr(last[k]['net'])} in {month_bounds(shift_month(cur, -1))[0]:%B} (+{_inr(d)}).",
                "intent": "category_growth", "data": [{"category": c, "change": round(v, 2)} for c, v in growth[:5]]}

    if re.search(r"\b(flat|flatmates?|roommates?|household)\b", ql):
        return _flat(db, user_id, *(period or (*month_bounds(now.strftime("%Y-%m")), now.strftime("%B %Y"))))

    if re.search(r"\b(owes?|owed|owing)\b", ql) and not _find_person(db, user_id, q):
        return _owed(db, user_id, now)

    # --- transfers to / from a person
    person = _find_person(db, user_id, q)
    if person:
        s, e, label = period or (datetime(2000, 1, 1), now, "in total")
        rows = db.scalars(select(Transaction).where(Transaction.user_id == user_id, Transaction.person_id == person.id,
                                                    Transaction.status == "success",
                                                    Transaction.transaction_date.between(s, e))).all()
        sent = sum(t.amount for t in rows if t.direction == "debit")
        recv = sum(t.amount for t in rows if t.direction == "credit")
        span = _when(label)
        return {"answer": f"You've sent {person.name} {_inr(sent)} and received {_inr(recv)} {span} "
                          f"({len(rows)} transactions; net {_inr(sent - recv)} {'out' if sent >= recv else 'in'}).",
                "intent": "person_flows", "data": {"person": person.name, "sent": sent, "received": recv}}

    # --- friends and family together
    cat = _find_category(db, q)
    if (re.search(r"\b(friends?|family|people|mates?)\b", ql) and (not cat or cat[1] in ("Transfers", "People", "Gifts"))) or \
            re.search(r"\b(transferred|sent)\b", ql) and not cat:
        s, e, label = period or (datetime(2000, 1, 1), now, "in total")
        return _friends(db, user_id, s, e, label)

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
        return {"answer": f"You spent {_inr(total)} on {' and '.join(m.name for m in merchants)} {_when(label)}: {detail}.",
                "intent": "merchant_spend", "data": [{"merchant": n, "amount": a, "count": c} for n, a, c in parts]}

    # --- spend on a category
    if cat or re.search(r"did i spend|total spend|spent|spending|expenses", ql):
        s, e, label = period or (*month_bounds(now.strftime("%Y-%m")), now.strftime("%B %Y"))
        txns = ledger(db, user_id, s, e)
        if cat:
            level, name = cat
            row = by_category(txns, level).get(name, {"gross": 0, "reductions": 0, "net": 0, "count": 0})
            if not row["count"] and not row["net"]:
                return {"answer": f"I found no {name.lower()} payments {_when(label)}.", "intent": "category_spend",
                        "data": {"name": name, "count": 0, "period": label}}
            extra = f" ({_inr(row['gross'])} before {_inr(row['reductions'])} came back or was others' share)" \
                if row["reductions"] else ""
            return {"answer": f"You spent {_inr(row['net'])} on {name.lower()} {_when(label)}{extra} across "
                              f"{row['count']} payment{'s' if row['count'] != 1 else ''}.", "intent": "category_spend",
                    "data": {"level": level, "name": name, **row, "period": label}}
        topic = _topic(q)
        if topic:       # a named thing Ledger has no category for: look for it by name, never answer with the total instead
            hits = [t for t in txns if is_expense(t) and topic in (t.counterparty_name or "").lower()]
            if not hits:
                return {"answer": f"I found no payments for “{topic}” {_when(label)}. Try a shop's name, or a category like food or transport.",
                        "intent": "not_found", "data": None}
            total = sum(t.amount for t in hits)
            return {"answer": f"You spent {_inr(total)} on {topic} {_when(label)} across {len(hits)} payment{'s' if len(hits) != 1 else ''}.",
                    "intent": "name_spend", "data": {"name": topic, "amount": round(total, 2), "count": len(hits)}}
        t = totals(txns)
        back = t["refunds"] + t["reimbursements"] + t["flatmates_share"]
        how = "came back or was your flatmates' share" if t["flatmates_share"] else "came back"
        return {"answer": f"{_when(label)[0].upper()}{_when(label)[1:]} you spent {_inr(t['net_expenditure'])}"
                          + (f" ({_inr(t['gross_expenditure'])} before {_inr(back)} {how})." if back else "."),
                "intent": "total_spend", "data": t}

    if re.search(r"income|earn|salary", ql):
        s, e, label = period or (*month_bounds(now.strftime("%Y-%m")), now.strftime("%B %Y"))
        inc = sum(t.amount for t in ledger(db, user_id, s, e) if is_income(t))
        return {"answer": f"Income received {_when(label)}: {_inr(inc)}.", "intent": "income", "data": {"income": inc}}

    if "review" in ql:
        n = db.scalar(select(func.count()).select_from(Transaction).where(
            Transaction.user_id == user_id, Transaction.needs_review.is_(True)))
        return {"answer": f"{n} transactions are waiting in the review queue.", "intent": "review_count", "data": n}

    fallback = _llm_fallback(db, user_id, q, now)
    if fallback:
        return fallback
    return {"answer": "I didn't follow that one. I can add up what you spent on a shop or category, what you sent to friends, "
                      "who owes you, your income, and what's due next. Try one of these:",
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

