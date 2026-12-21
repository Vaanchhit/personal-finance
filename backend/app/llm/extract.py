"""The four places the LLM may help, each only after deterministic logic failed:

  bank_alert  an alert no parser or learned template understood
  order       an order email whose items the templates could not read
  whatsapp    a cash message the regex could not parse
  assistant   a question no intent matched (answered from aggregates only)

Each task redacts its input, asks for strict JSON, validates it with
pydantic, then sanity-checks the values against the source text."""
import hashlib
import json
import re
from typing import Literal

from dateutil import parser as dateparser
from pydantic import BaseModel, Field, model_validator
from sqlalchemy.orm import Session

from ..ingestion.parsers.base import EmailMessage, ParsedTransaction, clean, hints_for
from ..ingestion.parsers.orders.base import ParsedItem, ParsedOrder, fallback_ref, html_to_text
from . import templates
from .redact import drop_address_blocks, mask_names, redact, template_key, unmask
from .service import Outcome, format_blocked, mark_invalid, note_format_failure, run_json
from ..clock import now_local


def _numbers_in(text: str) -> list[float]:
    out = []
    for n in re.findall(r"\d[\d,]*(?:\.\d{1,2})?", text):
        try:
            out.append(float(n.replace(",", "")))
        except ValueError:
            pass
    return out


def amount_in_text(amount: float, text: str) -> bool:
    return any(abs(n - amount) < 0.005 for n in _numbers_in(text))


def _around_amount(text: str, amount: float) -> str:
    """The stretch of the alert that mentions the amount (kept as raw_description)."""
    for m in re.finditer(r"\d[\d,]*(?:\.\d{1,2})?", text):
        try:
            if abs(float(m.group(0).replace(",", "")) - amount) < 0.005:
                return text[max(0, m.start() - 80): m.end() + 160].strip()
        except ValueError:
            continue
    return text[:240].strip()


# --------------------------------------------------------------------------- bank alerts

class BankAlertExtraction(BaseModel):
    is_transaction: bool
    amount: float | None = Field(None, gt=0, lt=1e8)
    direction: Literal["debit", "credit"] | None = None
    transaction_date: str | None = Field(None, max_length=40)
    account_mask: str | None = Field(None, pattern=r"^\d{3,4}$")
    account_type: Literal["savings", "current", "credit_card", "wallet"] | None = None
    reference: str | None = Field(None, max_length=40)
    counterparty_name: str | None = Field(None, max_length=120)
    counterparty_identifier: str | None = Field(None, max_length=120)
    payment_method: Literal["upi", "card", "netbanking", "imps", "neft", "rtgs", "atm", "autopay", "wallet",
                            "other"] | None = None
    status: Literal["success", "failed", "pending"] = "success"
    institution: str | None = Field(None, max_length=40)

    @model_validator(mode="after")
    def _required_when_transaction(self):
        if self.is_transaction and (self.amount is None or self.direction is None):
            raise ValueError("amount and direction are required for a transaction")
        return self


BANK_SYSTEM = (
    "You read Indian bank alert emails and return one JSON object, nothing else. Keys: "
    "is_transaction (bool: true only if money moved or a payment failed; false for OTPs, offers, statements, "
    "balance or service notices), amount (number, rupees), direction ('debit' if money left the account, "
    "'credit' if it arrived), transaction_date (as printed, or null), account_mask (last 3-4 digits of the "
    "account or card, or null), account_type ('savings'|'current'|'credit_card'|'wallet' or null), reference "
    "(UPI RRN / transaction reference, or null), counterparty_name (payee or payer as printed, or null), "
    "counterparty_identifier (UPI ID if printed, or null), payment_method ('upi'|'card'|'netbanking'|'imps'|"
    "'neft'|'rtgs'|'atm'|'autopay'|'wallet'|'other' or null), status ('success'|'failed'|'pending'), "
    "institution (bank name, lower case, or null). Never guess: use null when a value is not in the text.")


def _institution_from_sender(sender: str) -> str:
    domain = sender.lower().split("@")[-1]
    for key in ("kotak", "hdfc", "icici", "sbi", "axis", "yes", "idfc", "indusind", "federal", "paytm", "au"):
        if key in domain:
            return "yesbank" if key == "yes" else key
    return "unknown"


def _known_people(db: Session, user_id) -> list[str]:
    from sqlalchemy import select

    from ..models import Person
    return list(db.scalars(select(Person.name).where(Person.user_id == user_id)).all())


def bank_alert(db: Session, user_id, msg: EmailMessage) -> tuple[ParsedTransaction | None, str]:
    """Learned template first (free), then the LLM. Returns (parsed, how)."""
    text = redact(clean(msg.body))
    learned = templates.apply(db, user_id, msg.sender, text, msg.received_at)
    if learned:
        return learned, "learned_template"
    # Values are cached per exact email only (a retry of the same message); per
    # layout we keep just the learned template and a failure count.
    layout = template_key(msg.sender, text)
    if format_blocked(db, user_id, "bank_alert", layout):
        return None, "format_blocked"
    key = "c:" + hashlib.sha256(f"{msg.sender.lower()}|{text}".encode()).hexdigest()[:40]
    # the user's people never leave the server: names become PERSON_n and are put back below
    sent, people = mask_names(text, _known_people(db, user_id))
    out: Outcome = run_json(db, user_id, purpose="bank_alert", cache_key=key, system=BANK_SYSTEM,
                            prompt=f"Sender: {msg.sender}\nSubject: {msg.subject[:150]}\n\n{sent}",
                            schema=BankAlertExtraction, max_tokens=400)
    if not out.usable:
        if out.status == "invalid":
            note_format_failure(db, user_id, "bank_alert", layout)
        return None, out.status
    x: BankAlertExtraction = out.value.model_copy()
    x.counterparty_name = unmask(x.counterparty_name, people)
    x.counterparty_identifier = unmask(x.counterparty_identifier, people)
    if not x.is_transaction:
        return None, "llm_not_transaction"
    if not amount_in_text(x.amount, text) or (x.reference and x.reference not in text):
        mark_invalid(db, user_id, "bank_alert", key)
        note_format_failure(db, user_id, "bank_alert", layout)
        return None, "llm_rejected"
    when = msg.received_at
    if x.transaction_date:
        try:
            parsed = dateparser.parse(x.transaction_date, dayfirst=True)
            if parsed.tzinfo is not None:
                parsed = parsed.replace(tzinfo=None)
            if abs((parsed - msg.received_at).days) <= 7:
                when = parsed if (parsed.hour or parsed.minute) else msg.received_at
        except (ValueError, OverflowError):
            pass
    fields = x.model_dump()
    fields["institution"] = (x.institution or _institution_from_sender(msg.sender)).lower().replace(" bank", "")
    if out.status == "ok":   # first sight of this format: try to make it deterministic next time
        templates.learn(db, user_id, msg.sender, text, fields)
    sentence = _around_amount(text, x.amount)
    p = ParsedTransaction(fields["institution"], round(x.amount, 2), x.direction, when, sentence[:1000],
                          x.account_mask, x.reference, x.counterparty_identifier or x.counterparty_name,
                          x.counterparty_name, x.payment_method, status=x.status, account_type=x.account_type,
                          hints=hints_for(text) + ["llm_parsed"] + (["failed"] if x.status == "failed" else []))
    return p, out.status


# --------------------------------------------------------------------------- orders

class OrderItemX(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    quantity: float = Field(1, gt=0, le=1000)
    unit_price: float | None = Field(None, ge=0, lt=1e7)
    total_price: float | None = Field(None, ge=0, lt=1e7)
    brand: str | None = Field(None, max_length=60)


class OrderExtraction(BaseModel):
    is_order: bool
    merchant: str | None = Field(None, max_length=80)
    order_id: str | None = Field(None, max_length=60)
    total: float | None = Field(None, ge=0, lt=1e7)
    status: Literal["placed", "delivered", "cancelled"] = "placed"
    items: list[OrderItemX] = Field(default_factory=list, max_length=60)


ORDER_SYSTEM = (
    "You read Indian e-commerce / food-delivery order emails and return one JSON object, nothing else. Keys: "
    "is_order (bool: false for promotions or newsletters), merchant (store name), order_id, total (final amount "
    "paid, rupees), status ('placed'|'delivered'|'cancelled'), items (list of {name, quantity, unit_price, "
    "total_price, brand}). Only list purchased products; never list fees, taxes, discounts or delivery charges "
    "as items. Use null for anything not printed.")


def order(db: Session, user_id, msg: EmailMessage, partial: ParsedOrder | None) -> tuple[ParsedOrder | None, str]:
    text = redact(drop_address_blocks(html_to_text(msg.body)), max_chars=2500)
    flat = re.sub(r"\s+", " ", text)
    key = "o:" + hashlib.sha256(f"{msg.sender.lower()}|{flat}".encode()).hexdigest()[:40]
    out = run_json(db, user_id, purpose="order", cache_key=key, system=ORDER_SYSTEM,
                   prompt=f"Sender: {msg.sender}\nSubject: {msg.subject[:150]}\n\n{text}",
                   schema=OrderExtraction, max_tokens=900)
    if not out.usable:
        return None, out.status
    x: OrderExtraction = out.value
    if not x.is_order:
        return None, "llm_not_order"
    item_sum = sum((i.total_price if i.total_price is not None else (i.unit_price or 0) * i.quantity) for i in x.items)
    if (x.total and not amount_in_text(x.total, text)) or (x.total and item_sum > x.total * 1.6 + 50):
        mark_invalid(db, user_id, "order", key)
        return None, "llm_rejected"
    items = [ParsedItem(i.name.strip(), i.quantity, i.unit_price if i.unit_price is not None else
                        (round(i.total_price / i.quantity, 2) if i.total_price is not None else None),
                        i.total_price if i.total_price is not None else
                        (round(i.unit_price * i.quantity, 2) if i.unit_price is not None else None), i.brand)
             for i in x.items]
    base = partial or ParsedOrder(merchant=(x.merchant or "").strip() or "Unknown merchant", order_ref="",
                                  order_time=msg.received_at, total=x.total, status=x.status)
    base.items = items or base.items
    base.total = base.total if base.total is not None else x.total
    base.order_ref = base.order_ref or x.order_id or fallback_ref(base.merchant, base.total, msg.received_at)
    base.parser = (base.parser + "+llm") if partial else "order:llm"
    base.confidence = 0.75
    return base, out.status


# --------------------------------------------------------------------------- WhatsApp cash messages

class CashItemX(BaseModel):
    description: str = Field(min_length=1, max_length=60)
    amount: float = Field(gt=0, lt=1e6)
    category: str | None = Field(None, max_length=40)


class CashExtraction(BaseModel):
    items: list[CashItemX] = Field(default_factory=list, max_length=20)
    user_is_done: bool = False


CASH_SYSTEM = (
    "You read a short WhatsApp message in which a person in India reports cash they spent. Return one JSON "
    "object, nothing else: {\"items\": [{\"description\", \"amount\", \"category\"}], \"user_is_done\": bool}. "
    "amount is in rupees ('2k' = 2000, 'two fifty' = 250). description is a few words (e.g. 'auto', 'vegetables'). "
    "category is one of Food, Transport, Shopping, Health, Personal care, Entertainment, Other. "
    "user_is_done is true when they say there is nothing (more) to add. If the message reports no spending, "
    "return an empty items list.")


def cash_message(db: Session, user_id, message: str) -> tuple[CashExtraction | None, str]:
    text = redact(message, max_chars=600)
    key = "w:" + hashlib.sha256(re.sub(r"\s+", " ", text.lower()).encode()).hexdigest()[:40]
    out = run_json(db, user_id, purpose="whatsapp", cache_key=key, system=CASH_SYSTEM, prompt=text,
                   schema=CashExtraction, max_tokens=300)
    if not out.usable:
        return None, out.status
    x: CashExtraction = out.value
    if re.search(r"\d", text) and any(not amount_in_text(i.amount, text) and not re.search(r"\d+\s*k\b", text, re.I)
                                      for i in x.items):
        mark_invalid(db, user_id, "whatsapp", key)
        return None, "llm_rejected"
    return x, out.status


# --------------------------------------------------------------------------- assistant

class AssistantAnswer(BaseModel):
    answerable: bool
    answer: str = Field(min_length=1, max_length=900)


ASSISTANT_SYSTEM = (
    "You answer a person's question about their own spending using ONLY the JSON summary provided (rupee "
    "figures, computed by their ledger). Return one JSON object: {\"answerable\": bool, \"answer\": string}. "
    "Quote figures exactly as given; never estimate, invent or extrapolate numbers. If the summary does not "
    "contain what is needed, set answerable=false and say which kind of question you can answer instead. "
    "Keep the answer under 80 words. This is not financial advice.")


def assistant(db: Session, user_id, question: str, summary: dict) -> tuple[AssistantAnswer | None, str]:
    q = redact(question, max_chars=400)
    data = json.dumps(summary, separators=(",", ":"), default=str)[:6000]
    key = "a:" + hashlib.sha256(f"{q.lower().strip()}|{data}|{now_local():%Y-%m-%d}".encode()).hexdigest()[:40]
    out = run_json(db, user_id, purpose="assistant", cache_key=key, system=ASSISTANT_SYSTEM,
                   prompt=f"Summary: {data}\n\nQuestion: {q}", schema=AssistantAnswer, max_tokens=400)
    return (out.value if out.usable else None), out.status
