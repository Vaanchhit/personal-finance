"""Hybrid classification engine.

Stages run in priority order; the first stage that returns a result wins.
  1. user rules           (corrections the user turned into rules)
  2. system semantics     (own-account transfers, ATM, reversals, refunds, salary)
  2b. always for the flat (a payee you marked on the Flat page)
  3. learned              (you answered the same way for this payee every time; see learn.py)
  4. merchant mapping     (merchant master patterns)
  5. receipt matching     (a ride receipt was reconciled to this debit)
  6. order matching       (a shop's order email was reconciled to this debit)
  7. trial charge         (exactly ₹1 to a company)
  8. known people         (known person or contact → linked, but the *type* stays a question)
  9. name keywords        ('… PAV BHAJI' sells food; always confirmed once)
 10. maybe a person       (looks like someone's name; asked)
 11. token model          (tiny vote over confirmed history; always reviewed)
There is deliberately no LLM stage: an unclear transaction goes to review, where
suggest.py ranks the likely answers.

Every result carries confidence, source, evidence and a review flag. Nothing
here overwrites raw_description, and manual classifications are never touched."""
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import (Account, ClassificationRule, Merchant, Order, Person, PersonIdentifier, Transaction,
                      TransactionMatch)
from ..people.names import best_match
from .. import flat
from . import learn
from .catalogue import ALL_KEYWORDS, FIXED_CATEGORIES, NAME_KEYWORDS, PERSONAL_VPA_HANDLES, SALARY_HINT, shop_in


@dataclass
class Result:
    source: str
    confidence: float
    reasons: list[str]
    category: str | None = None
    subcategory: str | None = None
    transaction_type: str | None = None
    accounting_treatment: str | None = None
    counterparty_type: str | None = None
    merchant_id: object = None
    person_id: object = None
    review_prompt: str | None = None
    force_review: bool = False
    extra: dict = field(default_factory=dict)


def inr(x: float) -> str:
    return f"₹{x:,.0f}" if float(x).is_integer() else f"₹{x:,.2f}"


def _haystack(t: Transaction) -> str:
    return f" {t.counterparty_identifier or ''} {t.counterparty_name or ''} {t.raw_description} ".lower()


def _is_personal_vpa(identifier: str | None) -> bool:
    return bool(identifier) and identifier.lower().endswith(PERSONAL_VPA_HANDLES)


_BUSINESS_WORDS = {"pvt", "ltd", "limited", "private", "india", "services", "service", "store", "stores", "mart",
                   "enterprises", "enterprise", "traders", "trading", "upi", "pay", "payments", "technologies",
                   "technology", "digital", "foods", "food", "restaurant", "cafe", "hotel", "bank", "retail",
                   "solutions", "medical", "pharmacy", "agency", "agencies", "company", "co", "corp", "llp",
                   "international", "industries", "shop", "center", "centre", "bazaar", "kitchen", "general",
                   # payment companies: 'NPCI BHIM' is two plain words but nobody's name
                   "npci", "razorpay", "rzpx", "phonepe", "paytm", "gpay", "cashfree", "payu", "billdesk", "instamojo"}

TRIAL_AMOUNT = 1            # ₹: what brands charge to start a trial or check a payment method
APP_CASHBACK_MAX = 500      # ₹: above this a credit from a payment app is asked about


def _looks_like_person(name: str | None) -> bool:
    """Kotak UPI alerts give a payee name, not a VPA. Two or three plain
    words with no business vocabulary ('RIYA KAPOOR') are probably a person."""
    if not name:
        return False
    words = re.findall(r"[A-Za-z]+", name)
    return (2 <= len(words) <= 4 and len(words) == len(name.split())
            and not any(w.lower() in _BUSINESS_WORDS or w.lower() in ALL_KEYWORDS for w in words))


def _display_name(t: Transaction) -> str:
    name = t.counterparty_name or t.counterparty_identifier or ""
    name = name.strip(" .,-") or "an unknown recipient"      # Kotak pads single names: 'ANU .'
    return name.title() if name.isupper() else name


# --------------------------------------------------------------------------- stages

def stage_rules(db: Session, t: Transaction) -> Result | None:
    rules = db.scalars(select(ClassificationRule).where(
        ClassificationRule.user_id == t.user_id, ClassificationRule.is_active.is_(True))).all()
    for r in rules:
        value = r.match_value.lower()
        hit = ((r.match_field == "counterparty_identifier" and (t.counterparty_identifier or "").lower() == value)
               or (r.match_field == "counterparty_name" and (t.counterparty_name or "").lower() == value)
               or (r.match_field == "description_contains" and value in t.raw_description.lower()))
        if not hit:
            continue
        r.times_applied += 1
        return Result("rule", 0.99, [f"Matched your rule: {r.match_field.replace('_', ' ')} = '{r.match_value}'"],
                      r.set_category, r.set_subcategory, r.set_transaction_type, r.set_accounting_treatment,
                      "person" if r.set_person_id else ("merchant" if r.set_merchant_id else None),
                      r.set_merchant_id, r.set_person_id)
    return None


def stage_system(db: Session, t: Transaction) -> Result | None:
    hay = _haystack(t)
    ident = (t.counterparty_identifier or "").lower()
    own = db.scalars(select(Account).where(Account.user_id == t.user_id)).all()
    own_ids = {i.lower() for a in own for i in (a.identifiers or [])}
    if ident and ident in own_ids:
        return Result("system", 0.97, [f"'{t.counterparty_identifier}' is one of your own accounts"],
                      "Transfers", "Own account", "own_transfer", "asset_movement", "self")
    if t.payment_method == "atm" or " atm " in hay or "cash withdrawal" in hay:
        return Result("system", 0.95, ["ATM / cash withdrawal: moves money from bank to cash, not an expense"],
                      "Transfers", "Cash withdrawal", "cash_withdrawal", "asset_movement", "self")
    if t.direction == "credit" and re.search(r"\bcash dep(?:osit(?:ed)?)?\b|\bcdm\b", hay):
        return Result("system", 0.95, ["Cash paid into your account: your own money moving, not income"],
                      "Transfers", "Cash deposit", "cash_deposit", "asset_movement", "self")
    if t.account and t.account.account_type == "credit_card" and t.direction == "credit" and (
            "payment received" in hay or "thank you for your payment" in hay):
        return Result("system", 0.95, ["Payment received on credit card: settles a liability"],
                      "Transfers", "Card bill", "card_bill_payment", "liability_movement", "self")
    if t.direction == "credit" and SALARY_HINT.search(hay):
        return Result("system", 0.93, ["Credit description mentions salary/payroll"],
                      "Income", "Salary", "income", "income", "unknown")
    if t.direction == "credit" and ("int.pd" in hay or " int pd " in hay or "interest credited" in hay):
        return Result("system", 0.9, ["Bank interest credit"], "Income", "Interest", "income", "income", "bank")
    if t.direction == "credit" and ("cashback" in hay or "cash back" in hay):
        return Result("system", 0.95, ["The bank text says cashback"], "Income", "Cashback", "cashback", "income",
                      "merchant")
    # NPCI runs BHIM and pays its rewards. 'BHIM' alone is also a first name, so it is not enough.
    if (t.direction == "credit" and t.amount <= APP_CASHBACK_MAX
            and "npci" in re.findall(r"[a-z]+", (t.counterparty_name or "").lower())):
        return Result("system", 0.92, ["Small credit from NPCI, which pays BHIM app rewards"], "Income", "Cashback",
                      "cashback", "income", "merchant")
    return None


def stage_flat(db: Session, t: Transaction) -> Result | None:
    p = flat.always_for(db, t)
    if not p:
        return None
    _, category, sub = flat.KINDS[p["kind"]]
    return Result("rule", 0.99, [f"You said {p['name']} is always for the flat"], category, sub, flat.EXPENSE, "expense",
                  extra={"flat": True})


def stage_learned(db: Session, t: Transaction) -> Result | None:
    """Your own past answers, only when they leave no doubt (learn.certain)."""
    hit = learn.certain(db, t)
    if not hit:
        return None
    # a receipt or order found for this very payment is better evidence than habit
    if (db.scalar(select(TransactionMatch.id).where(TransactionMatch.transaction_id == t.id,
                                                    TransactionMatch.status != "rejected"))
            or db.scalar(select(Order.id).where(Order.transaction_id == t.id))):
        return None
    prior, n = hit
    what = prior.subcategory or prior.category or prior.transaction_type.replace("_", " ")
    return Result("learned", 0.95, [f"You answered '{what}' all {n} times for {_display_name(t)}, "
                                    f"for similar amounts"],
                  prior.category, prior.subcategory, prior.transaction_type, prior.accounting_treatment,
                  prior.counterparty_type, prior.merchant_id, prior.person_id)


_UPI_HANDLE = re.compile(r"@[a-z0-9.\-]+", re.I)      # '@airtel' in a UPI ID is the payment app, not the shop


def _money_back(db: Session, t: Transaction, m: Merchant, conf: float, reasons: list[str]) -> Result:
    """Money in from a shop: a refund when the bank says so or it equals an
    earlier payment there. Otherwise it may be cashback, so it is asked."""
    if re.search(r"\b(?:refund\w*|revers\w+)\b", t.raw_description, re.I):
        why = "The bank text says refund"
    elif bought := db.scalar(select(Transaction).where(
            Transaction.user_id == t.user_id, Transaction.merchant_id == m.id, Transaction.direction == "debit",
            Transaction.status == "success", Transaction.amount == t.amount,
            Transaction.transaction_date.between(t.transaction_date - timedelta(days=60), t.transaction_date))
            .order_by(Transaction.transaction_date.desc()).limit(1)):
        why = f"Same amount as your payment to {m.name} on {bought.transaction_date:%d %b}"
    else:
        return Result("merchant", 0.6, reasons + ["Money in from a shop can be a refund or cashback"], m.category,
                      m.subcategory, None, None, "merchant", m.id, force_review=True,
                      review_prompt=f"{inr(t.amount)} from {m.name}. Refund or cashback?")
    return Result("merchant", conf, reasons + [f"{why}: a refund that reduces spend"], m.category, m.subcategory,
                  "refund", "expense_reduction", "merchant", m.id)


def stage_merchant(db: Session, t: Transaction) -> Result | None:
    merchants = db.scalars(select(Merchant).where(
        (Merchant.user_id == t.user_id) | (Merchant.user_id.is_(None)))).all()
    # user merchants first, then longer patterns first (more specific)
    candidates = sorted(((m, p) for m in merchants for p in m.patterns),
                        key=lambda mp: (mp[0].user_id is None, -len(mp[1])))
    ident = _UPI_HANDLE.sub(" ", t.counterparty_identifier or "")
    upi_id = "" if _is_personal_vpa(t.counterparty_identifier) or ident == t.counterparty_identifier else ident
    primary = f"{ident} {t.counterparty_name or ''}"
    for scope, hay, conf in ((True, primary, 0.95), (False, _UPI_HANDLE.sub(" ", t.raw_description), 0.88)):
        for m, pattern in candidates:
            own = m.user_id is not None
            if shop_in(pattern, hay, own) or (scope and upi_id and shop_in(pattern, upi_id, own, joined=True)):
                where = "recipient" if scope else "bank description"
                reasons = [f"Merchant pattern '{pattern}' found in {where} → {m.name}"]
                card_bill = m.category == "Transfers" and t.account and t.account.account_type == "credit_card"
                if t.direction == "credit" and m.category != "Investments" and not card_bill:
                    return _money_back(db, t, m, conf, reasons)
                return Result("merchant", conf, reasons, m.category, m.subcategory, _merchant_type(m),
                              _merchant_treatment(m), "merchant", m.id)
    return None


def _merchant_type(m: Merchant) -> str:
    return m.default_transaction_type or ("subscription" if m.is_subscription_merchant else "purchase")


def _merchant_treatment(m: Merchant) -> str:
    return m.default_accounting_treatment or "expense"


def stage_receipt(db: Session, t: Transaction) -> Result | None:
    match = db.scalar(select(TransactionMatch).where(
        TransactionMatch.transaction_id == t.id, TransactionMatch.status != "rejected"))
    if not match:
        return None
    r = match.receipt
    provider = r.provider.title()
    reasons = [f"{provider} receipt found", f"Receipt fare: {inr(r.fare)}", f"Bank debit: {inr(t.amount)}",
               f"Transactions occurred {match.minutes_apart:.0f} minutes apart",
               f"Difference {inr(match.amount_difference)} is within the permitted "
               f"{inr(get_settings().receipt_amount_tolerance)} tolerance"]
    provider_merchant = db.scalar(select(Merchant).where(Merchant.name == provider, Merchant.user_id.is_(None)))
    return Result("receipt", match.confidence, reasons, "Transport", "Ride-hailing", "purchase", "expense",
                  "merchant", provider_merchant.id if provider_merchant else None,
                  extra={"fare": r.fare, "receipt_id": str(r.id)})


def stage_order(db: Session, t: Transaction) -> Result | None:
    order = db.scalar(select(Order).where(Order.user_id == t.user_id, Order.transaction_id == t.id))
    if not order or order.match_status not in ("matched", "proposed"):
        return None
    names = [order.merchant, order.merchant.split()[0]]
    known = db.scalars(select(Merchant).where((Merchant.user_id == t.user_id) | (Merchant.user_id.is_(None)),
                                              Merchant.name.in_(names))).all()
    merchant = next((m for n in names for m in sorted(known, key=lambda m: m.user_id is None) if m.name == n), None)
    items = order.items
    cats = Counter(i.category for i in items if i.category)
    top = f"; mostly {cats.most_common(1)[0][0].lower()}" if cats else ""
    reasons = [f"{order.merchant} order {order.order_ref}: {len(items)} item{'s' if len(items) != 1 else ''}{top}"]
    reasons += list(order.match_reason or [])
    category, sub = (merchant.category, merchant.subcategory) if merchant else ("Shopping", "Online shopping")
    if order.match_status == "proposed":
        return Result("order", 0.7, reasons, category, sub, "purchase", "expense", "merchant",
                      merchant.id if merchant else None, force_review=True,
                      review_prompt=f"Is this {inr(t.amount)} payment your {order.merchant} order "
                                    f"{order.order_ref} ({inr(order.total)})?")
    return Result("order", order.match_confidence or 0.9, reasons, category, sub, "purchase", "expense", "merchant",
                  merchant.id if merchant else None)


def stage_trial(db: Session, t: Transaction) -> Result | None:
    """Exactly ₹1 to a company that no shop, receipt or order explains."""
    if t.direction != "debit" or t.amount != TRIAL_AMOUNT or t.person_id or learn.vector(t).kind != "business":
        return None
    if _is_personal_vpa(t.counterparty_identifier):
        return None
    return Result("system", 0.9, ["Brands charge ₹1 to start a trial or check a payment method"],
                  "Subscriptions", "Trials", "purchase", "expense", "merchant")


def _people_prompt(t: Transaction, who: str) -> str:
    amount = inr(t.amount)
    return (f"{amount} paid to {who}. Is this your share of a shared expense, a loan, a gift, "
            f"or a personal transfer?" if t.direction == "debit" else
            f"{amount} received from {who}. Is this a reimbursement, a loan repayment, a gift, or income?")


def _contact_match(db: Session, t: Transaction) -> tuple[Person, float] | None:
    """Fuzzy-match a printed payee name ('RIYA KAPOOR') to the user's people and
    imported contacts. Only person-like names are considered."""
    name = t.counterparty_name
    if not name or "@" in name or not _looks_like_person(name):
        return None
    # plain columns, not objects: an address book can hold thousands of people
    cands = [tuple(r) for r in db.execute(select(Person.id, Person.name).where(Person.user_id == t.user_id))]
    if not cands:
        return None
    cands += [tuple(r) for r in db.execute(select(PersonIdentifier.person_id, PersonIdentifier.value).where(
        PersonIdentifier.user_id == t.user_id, PersonIdentifier.kind.in_(("name", "alias")))) if "@" not in r[1]]
    hit = best_match(name, cands, get_settings().contact_match_threshold)
    person = db.get(Person, hit[0]) if hit else None
    return (person, hit[1]) if person else None


def stage_known_people(db: Session, t: Transaction) -> Result | None:
    ident = (t.counterparty_identifier or "").lower()
    name = (t.counterparty_name or "").lower()
    pid = None
    if ident or name:
        pid = db.scalar(select(PersonIdentifier).join(Person, Person.id == PersonIdentifier.person_id).where(
            Person.user_id == t.user_id, PersonIdentifier.value.in_([v for v in (ident, name) if v])))
    if pid:
        person = pid.person
        return Result("people", 0.9, [f"'{pid.value}' is linked to {person.name}",
                                      "A transfer to a person is not automatically an expense — type needs confirming"],
                      "Transfers", "People", None, None, "person", person_id=person.id,
                      review_prompt=_people_prompt(t, person.name), force_review=True)
    if contact := _contact_match(db, t):
        person, score = contact
        return Result("people", 0.85, [f"Payee name '{t.counterparty_name}' matches your contact {person.name} "
                                       f"(similarity {score:.2f})",
                                       "A transfer to a person is not automatically an expense — type needs confirming"],
                      "Transfers", "People", None, None, "person", person_id=person.id,
                      review_prompt=_people_prompt(t, person.name), force_review=True)
    return None


def stage_keywords(db: Session, t: Transaction) -> Result | None:
    """'SHARMA PAV BHAJI' is no known merchant, but its name says food.
    Only a suggestion: it is confirmed with one tap, and eating out also asks
    whether the bill was shared."""
    if t.direction != "debit":
        return None
    words = {w.lower() for w in re.findall(r"[A-Za-z]+", t.counterparty_name or "")}
    for category, sub, keys in NAME_KEYWORDS:
        if hit := sorted(words & keys):
            who, eating = _display_name(t), sub in ("Restaurants", "Cafe")
            return Result("keyword", 0.75, [f"The name contains '{hit[0]}' → {category} / {sub}"],
                          category, sub, "purchase", "expense", "merchant", force_review=True,
                          review_prompt=f"{inr(t.amount)} at {who}. " + (
                              "Just you, or split with others?" if eating else f"Looks like {sub.lower()}. Right?"))
    return None


def stage_maybe_person(db: Session, t: Transaction) -> Result | None:
    ident = (t.counterparty_identifier or "").lower()
    if _is_personal_vpa(ident) or "p2p" in t.raw_description.lower() or _looks_like_person(t.counterparty_name):
        who = _display_name(t)
        prompt = (f"{inr(t.amount)} paid to {who}. Is this your share of dinner, a loan, or a personal transfer?"
                  if t.direction == "debit" else
                  f"{inr(t.amount)} received from {who}. Is this a reimbursement, a loan repayment, a gift, or income?")
        return Result("people", 0.5, [f"'{t.counterparty_identifier or who}' looks like a person, not a merchant"],
                      "Transfers", "People", "transfer", None, "person", review_prompt=prompt, force_review=True)
    return None


_TOKEN = re.compile(r"[a-z]{3,}")
_STOP = {"debited", "credited", "account", "from", "your", "upi", "transaction", "reference", "number",
         "has", "been", "the", "vpa", "bank", "dear", "customer", "with", "for", "and", "ref"}


def stage_model(db: Session, t: Transaction) -> Result | None:
    tokens = set(_TOKEN.findall(_haystack(t))) - _STOP
    if not tokens:
        return None
    confirmed = db.scalars(select(Transaction).where(
        Transaction.user_id == t.user_id, Transaction.classification_source.in_(("manual", "rule")),
        Transaction.category.is_not(None)).limit(2000)).all()
    votes: Counter = Counter()
    for c in confirmed:
        overlap = tokens & (set(_TOKEN.findall(_haystack(c))) - _STOP)
        for _ in overlap:
            votes[(c.category, c.subcategory)] += 1
    if not votes:
        return None
    (cat, sub), score = votes.most_common(1)[0]
    total = sum(votes.values())
    conf = round(min(0.65, 0.4 + 0.25 * score / total), 2)
    return Result("model", conf, [f"Words in the description resemble your earlier {cat} transactions"],
                  cat, sub, "purchase" if t.direction == "debit" else None,
                  "expense" if t.direction == "debit" else None)


STAGES = [stage_rules, stage_system, stage_flat, stage_learned, stage_merchant, stage_receipt, stage_order, stage_trial,
          stage_known_people,
          stage_keywords, stage_maybe_person, stage_model]


# --------------------------------------------------------------------------- apply

def classify(db: Session, t: Transaction) -> Result:
    for stage in STAGES:
        r = stage(db, t)
        if r:
            return r
    return Result("none", 0.0, ["No rule, merchant, receipt or pattern matched"],
                  review_prompt=f"{inr(t.amount)} {'paid to' if t.direction == 'debit' else 'received from'} "
                                f"{_display_name(t)}. What was this for?", force_review=True)


def apply_classification(db: Session, t: Transaction, force: bool = False) -> Transaction:
    """Classify and write the result onto the transaction. Manual
    classifications are preserved unless force=True."""
    if t.classification_source == "manual" and not force:
        return t
    if t.transaction_type == "reversal" or t.status in ("reversed", "failed"):
        t.needs_review = False
        return t
    r = classify(db, t)
    t.category = r.category
    t.subcategory = r.subcategory
    t.transaction_type = r.transaction_type or ("unknown" if r.force_review else
                                                ("purchase" if t.direction == "debit" else "unknown"))
    t.accounting_treatment = r.accounting_treatment or "unclassified"
    if r.counterparty_type:
        t.counterparty_type = r.counterparty_type
    if r.merchant_id:
        t.merchant_id = r.merchant_id
    if r.person_id:
        t.person_id = r.person_id
    t.confidence = r.confidence
    t.classification_source = r.source
    t.classification_reason = r.reasons
    threshold = get_settings().review_confidence_threshold
    t.needs_review = r.force_review or r.confidence < threshold or t.accounting_treatment == "unclassified"
    t.review_prompt = r.review_prompt if t.needs_review else None
    if t.needs_review and not t.review_prompt:
        t.review_prompt = (f"{inr(t.amount)} {'paid to' if t.direction == 'debit' else 'received from'} "
                           f"{_display_name(t)} looks like {t.category or 'unknown'}. Is that right?")
    t.fixed_or_variable = (("fixed" if t.category in FIXED_CATEGORIES else "variable")
                           if t.accounting_treatment == "expense" else None)
    if r.extra.get("flat"):
        flat.split(db, t)
    else:
        flat.clear(db, t)
    return t
