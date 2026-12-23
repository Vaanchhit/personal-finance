"""One-tap answers for the review queue: which buttons to show, in what order.

Order = a starting guess from what kind of payment it is (a small payment to a
new individual is probably a ride) + evidence from your past answers (learn.py).
These are predictions for you to confirm; nothing here writes to the ledger."""
from dataclasses import dataclass

from ..models import Transaction
from . import learn
from .engine import _display_name

SMALL, MEDIUM = 150, 400        # ₹: typical bike/auto fare; typical cab fare
MAX_OPTIONS = 5
HIGHLIGHT = 0.45                # show the first button as the likely answer above this share


@dataclass(frozen=True)
class Option:
    label: str
    direction: str
    type: str
    category: str | None = None
    subcategory: str | None = None
    merchant: str | None = None     # name in the global merchant master


OPTIONS: dict[str, Option] = {
    # money out
    "rapido": Option("Rapido", "debit", "purchase", "Transport", "Ride-hailing", "Rapido"),
    "uber": Option("Uber", "debit", "purchase", "Transport", "Ride-hailing", "Uber"),
    "auto": Option("Auto", "debit", "purchase", "Transport", "Auto"),
    "food": Option("Food", "debit", "purchase", "Food", "Restaurants"),
    "split": Option("Split with others", "debit", "shared_expense", "Food", "Restaurants"),
    "delivery": Option("Food delivery", "debit", "purchase", "Food", "Food delivery"),
    "groceries": Option("Groceries", "debit", "purchase", "Food", "Groceries"),
    "shopping": Option("Shopping", "debit", "purchase", "Shopping", "Online shopping"),
    "pharmacy": Option("Pharmacy", "debit", "purchase", "Health", "Pharmacy"),
    "poker": Option("Poker", "debit", "purchase", "Entertainment", "Poker"),
    "lent": Option("I lent money", "debit", "loan"),
    "repaid": Option("I repaid a loan", "debit", "loan_repayment"),
    "gift": Option("Gift", "debit", "gift"),
    "transfer": Option("Personal transfer", "debit", "transfer", "Transfers", "People"),
    # money in
    "cashback": Option("Cashback", "credit", "cashback", "Income", "Cashback"),
    "refund": Option("Refund", "credit", "refund"),
    "paid_back": Option("Paid me back", "credit", "reimbursement"),
    "poker_win": Option("Poker winnings", "credit", "winnings", "Entertainment", "Poker"),
    "gift_in": Option("Gift / family", "credit", "gift", "Income", "Gifts"),
    "loan_back": Option("Loan repaid to me", "credit", "loan_repayment"),
    "borrowed": Option("I borrowed", "credit", "loan"),
    "income": Option("Income", "credit", "income", "Income", "Other income"),
}
ACCEPT, LIKE = "accept", "like:"     # keep the app's guess / copy an earlier answer


def _starting_guess(t: Transaction, v: learn.Vector, repeat: bool) -> tuple[dict[str, float], str | None]:
    """Option → weight for a first-time payee, and a question that fits."""
    if t.classification_source == "keyword":
        if t.subcategory in ("Restaurants", "Cafe"):
            return {ACCEPT: 1.0, "split": 0.6}, "Looks like food. Just you, or split with others?"
        return {ACCEPT: 1.0, "shopping": 0.2}, f"Looks like {(t.subcategory or '').lower()}. Right?"
    if t.classification_source in ("order", "rule", "merchant", "llm") and t.category:
        return {ACCEPT: 1.0}, t.review_prompt
    known = t.person_id is not None
    if t.direction == "credit":
        if v.kind == "business":
            small = v.amount <= SMALL
            return ({"cashback": 0.7 if small else 0.3, "refund": 0.3 if small else 0.6, "income": 0.15},
                    "Small credit from a business. Cashback?" if small else None)
        return {"paid_back": 0.45, "poker_win": 0.2, "gift_in": 0.2, "loan_back": 0.12, "income": 0.05}, None
    if v.kind == "business":
        return {"food": 0.25, "delivery": 0.2, "shopping": 0.25, "groceries": 0.2, "pharmacy": 0.1}, None
    # paid to an individual: drivers are strangers you rarely pay twice
    ride = 0.0 if known else 0.35 if v.amount <= SMALL else 0.15 if v.amount <= MEDIUM else 0.0
    if repeat:
        ride *= 0.4
    guess = {"food": 0.2, "split": 0.12, "poker": 0.15 if v.amount > SMALL else 0.04,
             "transfer": 0.14, "lent": 0.1 if v.amount > SMALL else 0.02, "gift": 0.03}
    if ride:
        guess |= {"rapido": ride, "uber": ride * 0.98}
        if ride >= 0.35:
            guess["auto"] = 0.16
            return guess, "Small payment to someone new. Was it a ride?"
    return guess, None


def _option_for(p: Transaction) -> str:
    """The button that means the same as an earlier answer."""
    merchant = p.merchant.name if p.merchant else None
    for key, o in OPTIONS.items():
        if (o.direction, o.type) != (p.direction, p.transaction_type):
            continue
        if o.type in learn._TYPE_ONLY or o.type in ("refund", "cashback"):
            return key
        if (o.category, o.subcategory) == (p.category, p.subcategory) and o.merchant == (
                merchant if o.subcategory == "Ride-hailing" else None):
            return key
    return f"{LIKE}{p.id}"


def _label(key: str, t: Transaction, example: Transaction | None) -> str:
    if key == ACCEPT:
        if t.classification_source == "keyword" and t.subcategory in ("Restaurants", "Cafe"):
            return "Just me"
        return f"Yes, {(t.subcategory or t.category or 'correct').lower()}"
    if key.startswith(LIKE) and example is not None:
        return example.subcategory or example.category or example.transaction_type.replace("_", " ").capitalize()
    return OPTIONS[key].label


def _same_as_guess(t: Transaction, p: Transaction) -> bool:
    return (p.transaction_type, p.category, p.subcategory) == (t.transaction_type, t.category, t.subcategory)


def suggest(t: Transaction, past: list, payees: dict[str, int] | None = None) -> dict:
    """{question, highlight, options: [{id, label, needs, why}]}"""
    if t.transaction_type == "reversal":
        return {"question": t.review_prompt, "highlight": False, "options": []}
    v = learn.vector(t)
    guess, question = _starting_guess(t, v, repeat=(payees or {}).get(v.payee, 1) >= 2)
    scores, why, examples = dict(guess), {}, {}
    best_same = (0, None)
    for e in learn.evidence(t, past).values():
        p = e["example"]
        key = ACCEPT if ACCEPT in guess and _same_as_guess(t, p) else _option_for(p)
        if ACCEPT in guess and key not in guess and not e["same"]:
            continue        # the name already says what this is: lookalike payments add nothing
        scores[key] = scores.get(key, 0) + e["score"]
        examples.setdefault(key, p)
        if e["same"]:
            why[key] = f"You chose this {e['same']}× for {_display_name(t)}"
            if e["same"] > best_same[0]:
                best_same = (e["same"], key)
    ranked = sorted(scores, key=lambda k: -scores[k])[:MAX_OPTIONS]
    total = sum(scores.values()) or 1
    if best_same[1] and ranked[0] == best_same[1]:
        label = _label(ranked[0], t, examples.get(ranked[0]))
        question = f"Last time you said “{label}”. Same again?"
    return {
        "question": question or ("What was this for?" if t.direction == "debit" else "What is this money for?"),
        "highlight": scores[ranked[0]] / total >= HIGHLIGHT,
        "options": [{"id": k, "label": _label(k, t, examples.get(k)), "why": why.get(k),
                     "needs": "people" if k == "split" else None} for k in ranked],
    }
