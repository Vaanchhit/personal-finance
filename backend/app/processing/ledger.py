"""Transaction processing: normalise → deduplicate → reversal/refund handling
→ classify → store. raw_description is written once and never changed."""
import hashlib
import re
import uuid
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..classification.engine import apply_classification
from ..ingestion.parsers.base import ParsedTransaction
from ..models import Account, Transaction

INSTITUTION_NAMES = {"kotak": "Kotak Bank", "hdfc": "HDFC Bank", "icici": "ICICI Bank", "sbi": "SBI", "axis": "Axis Bank",
                     "unknown": "Unknown bank", "cash": "Cash"}


def normalise_counterparty(value: str | None) -> str | None:
    if not value:
        return None
    return re.sub(r"\s+", " ", value).strip().lower()


def fingerprint(account_id, direction: str, amount: float, when: datetime, counterparty: str | None,
                reference: str | None) -> str:
    """Stable identity for a transaction when the bank reference is missing.
    Time is bucketed to 10 minutes so the same alert re-sent later collapses."""
    bucket = when.replace(minute=when.minute - when.minute % 10, second=0, microsecond=0)
    key = "|".join([str(account_id), direction, f"{amount:.2f}", bucket.isoformat(),
                    normalise_counterparty(counterparty) or "", reference or ""])
    return hashlib.sha256(key.encode()).hexdigest()[:32]


def resolve_account(db: Session, user_id, institution: str, mask: str | None, payment_method: str | None,
                    account_type: str | None = None) -> Account:
    acct_type = account_type or ("credit_card" if payment_method == "card" else
                                 ("cash" if institution == "cash" else "savings"))
    q = select(Account).where(Account.user_id == user_id, Account.institution == institution,
                              Account.account_type == acct_type)
    if mask:
        q = q.where(Account.mask == mask)
    acct = db.scalar(q)
    if acct:
        return acct
    label = INSTITUTION_NAMES.get(institution, institution.upper())
    acct = Account(user_id=user_id, institution=institution, account_type=acct_type, mask=mask,
                   name=f"{label} {'Card' if acct_type == 'credit_card' else 'Account'}" + (f" ••{mask}" if mask else ""),
                   identifiers=[])
    db.add(acct)
    db.flush()
    return acct


def find_duplicate(db: Session, user_id, account_id, reference: str | None, direction: str,
                   fp: str) -> Transaction | None:
    if reference:
        dup = db.scalar(select(Transaction).where(
            Transaction.user_id == user_id, Transaction.account_id == account_id,
            Transaction.bank_reference == reference, Transaction.direction == direction))
        if dup:
            return dup
    return db.scalar(select(Transaction).where(Transaction.user_id == user_id, Transaction.fingerprint == fp))


def _link_reversal(db: Session, t: Transaction) -> None:
    """A credit marked as a reversal cancels the original debit."""
    q = select(Transaction).where(
        Transaction.user_id == t.user_id, Transaction.account_id == t.account_id,
        Transaction.direction == "debit", Transaction.status == "success",
        Transaction.amount == t.amount, Transaction.id != t.id,
        Transaction.transaction_date >= t.transaction_date - timedelta(days=10),
        Transaction.transaction_date <= t.transaction_date)
    original = None
    if t.bank_reference:
        original = db.scalar(q.where(Transaction.bank_reference == t.bank_reference))
    original = original or db.scalar(q.order_by(Transaction.transaction_date.desc()))
    t.transaction_type = "reversal"
    t.accounting_treatment = "adjustment"
    t.category, t.subcategory = None, None
    t.confidence, t.classification_source = 0.95, "system"
    t.needs_review = original is None
    if original:
        original.status = "reversed"
        t.related_transaction_id = original.id
        t.classification_reason = [f"Bank marked this credit as a reversal of the {original.amount:,.0f} "
                                   f"debit on {original.transaction_date:%d %b}; both are excluded from spend"]
    else:
        t.classification_reason = ["Reversal credit, but no matching original debit was found"]
        t.review_prompt = "This reversal could not be matched to an original payment. Which payment was reversed?"


def _link_refund(db: Session, t: Transaction) -> None:
    if t.transaction_type != "refund" or t.related_transaction_id:
        return
    original = db.scalar(select(Transaction).where(
        Transaction.user_id == t.user_id, Transaction.direction == "debit",
        Transaction.merchant_id == t.merchant_id, Transaction.amount >= t.amount,
        Transaction.transaction_date >= t.transaction_date - timedelta(days=60),
        Transaction.transaction_date <= t.transaction_date).order_by(Transaction.transaction_date.desc()))
    if original:
        t.related_transaction_id = original.id
        t.classification_reason = list(t.classification_reason) + [
            f"Linked to the original {original.amount:,.0f} purchase on {original.transaction_date:%d %b}"]


def ingest_parsed(db: Session, user_id: uuid.UUID, p: ParsedTransaction, source_type: str = "email",
                  source_id=None) -> tuple[Transaction, bool]:
    """Returns (transaction, created). Idempotent: re-ingesting the same alert
    returns the existing row."""
    acct = resolve_account(db, user_id, p.institution, p.account_mask, p.payment_method, p.account_type)
    fp = fingerprint(acct.id, p.direction, p.amount, p.transaction_date,
                     p.counterparty_identifier or p.raw_description, p.bank_reference)
    dup = find_duplicate(db, user_id, acct.id, p.bank_reference, p.direction, fp)
    if dup:
        return dup, False
    t = Transaction(user_id=user_id, account_id=acct.id, source_type=source_type, source_id=source_id,
                    bank_reference=p.bank_reference, fingerprint=fp, transaction_date=p.transaction_date,
                    amount=p.amount, direction=p.direction, raw_description=p.raw_description,
                    counterparty_identifier=normalise_counterparty(p.counterparty_identifier),
                    counterparty_name=p.counterparty_name, payment_method=p.payment_method,
                    status="failed" if "failed" in p.hints else p.status, classification_reason=[])
    t.account = acct
    db.add(t)
    db.flush()
    if "reversal" in p.hints and p.direction == "credit":
        _link_reversal(db, t)
    elif t.status == "failed":
        t.transaction_type, t.accounting_treatment = "failed_payment", "adjustment"
        t.classification_reason = ["Bank reported this payment as failed; no money moved"]
        t.confidence, t.classification_source = 0.95, "system"
    else:
        apply_classification(db, t)
        if "generic_parser" in p.hints:
            t.needs_review = True
            t.confidence = min(t.confidence, 0.5)
            t.classification_reason = list(t.classification_reason) + [
                "Parsed by the generic fallback parser — the bank format is not recognised yet"]
            t.review_prompt = t.review_prompt or "This alert came from an unrecognised bank format. Please check the details."
        if "autopay" in p.hints and t.transaction_type in ("purchase", "unknown"):
            t.payment_method = "autopay"
        _link_refund(db, t)
    db.flush()
    return t, True


def add_manual(db: Session, user_id, *, amount: float, direction: str, when: datetime, description: str,
               source_type: str = "manual", payment_method: str = "cash", category: str | None = None,
               subcategory: str | None = None, transaction_type: str | None = None,
               accounting_treatment: str | None = None) -> Transaction:
    acct = resolve_account(db, user_id, "cash" if payment_method == "cash" else "manual", None, None)
    t = Transaction(user_id=user_id, account_id=acct.id, source_type=source_type,
                    fingerprint=uuid.uuid4().hex, transaction_date=when, amount=round(amount, 2),
                    direction=direction, raw_description=description, counterparty_name=description,
                    payment_method=payment_method, classification_reason=[])
    t.account = acct
    db.add(t)
    db.flush()
    if category:
        t.category, t.subcategory = category, subcategory
        t.transaction_type = transaction_type or ("purchase" if direction == "debit" else "income")
        t.accounting_treatment = accounting_treatment or ("expense" if direction == "debit" else "income")
        t.confidence, t.classification_source = 1.0, "manual"
        t.classification_reason = [f"Entered manually ({source_type})"]
        from ..classification.catalogue import FIXED_CATEGORIES
        t.fixed_or_variable = ("fixed" if category in FIXED_CATEGORIES else "variable") \
            if t.accounting_treatment == "expense" else None
    else:
        apply_classification(db, t)
    return t
