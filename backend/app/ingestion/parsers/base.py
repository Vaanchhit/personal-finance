"""Shared types and helpers for email parsers.

Each bank gets its own parser module: bank alert formats differ and change
over time, so a parser only claims messages it recognises and returns None
otherwise. Nothing here stores the email body."""
import re
from dataclasses import dataclass, field
from datetime import datetime

from dateutil import parser as dateparser

AMOUNT = r"(?:Rs\.?|INR|₹)\s?([\d,]+(?:\.\d{1,2})?)"
LINK = re.compile(r"(?:https?://|www\.)\S+", re.I)
# Help text printed under real alerts: "never share your OTP", "if the payment failed, call us".
ADVICE = re.compile(r"\b(?:if|in case|unless|never|do not|don['’]?t)\b[^.!?]{0,160}", re.I)
MOVED = re.compile(r"\b(debited|credited|spent|received|paid|withdrawn|transferred|charged|deducted|"
                   r"made an? (?:\w+ )?payment|payment of [^.]{0,12}\d(?:\.\d+)? (?:is |was )?successful)\b", re.I)
NOT_YET = re.compile(r"\b(?:be|not|not been|yet to be|get)\s*$", re.I)
A_REQUEST = re.compile(r"\s+(?:an? )?(?:\w+ )?request", re.I)
BARE_AMOUNT = r"(?<![\d.])(\d[\d,]*\.\d{2})(?![\d.])"     # 'debited for amount 649.00'
NEAR = 80       # characters between an amount and the words saying it moved
OTP_PATTERN = re.compile(r"\b(OTP|one[- ]time password|verification code)\b", re.I)


@dataclass
class EmailMessage:
    message_id: str
    sender: str
    subject: str
    body: str
    received_at: datetime
    doubt: str | None = None            # why the sender may not be who it says; such mail is shown, never booked


@dataclass
class ParsedTransaction:
    institution: str
    amount: float
    direction: str                      # debit | credit
    transaction_date: datetime
    raw_description: str
    account_mask: str | None = None
    bank_reference: str | None = None
    counterparty_identifier: str | None = None   # VPA or descriptor
    counterparty_name: str | None = None
    payment_method: str | None = None
    status: str = "success"             # pending (authorisation) | success | failed | reversed
    account_type: str | None = None     # savings | credit_card; debit-card spends hit the savings account
    is_reversal: bool = False
    hints: list[str] = field(default_factory=list)  # e.g. 'refund', 'autopay', 'atm'


@dataclass
class ParsedReceipt:
    provider: str
    fare: float
    receipt_time: datetime
    details: dict = field(default_factory=dict)


@dataclass
class ParsedMandate:
    payee: str
    max_amount: float | None
    frequency: str | None
    umrn: str | None
    start_date: datetime | None
    status: str = "active"


def to_amount(text: str) -> float:
    return round(float(text.replace(",", "")), 2)


def parse_date(text: str, fallback: datetime) -> datetime:
    """Bank alerts use dd-mm-yy, dd-Mon-yy, ddMonyy … always day-first."""
    try:
        compact = re.fullmatch(r"(\d{2})([A-Za-z]{3})(\d{2,4})", text.strip())
        if compact:
            text = " ".join(compact.groups())
        dt = dateparser.parse(text, dayfirst=True, fuzzy=True)
        if dt.hour == 0 and dt.minute == 0 and dt.date() == fallback.date():
            return fallback  # date-only alert on the same day: email time is more precise
        if dt.hour == 0 and dt.minute == 0:
            return dt.replace(hour=12)
        return dt
    except (ValueError, OverflowError):
        return fallback


def clean(text: str) -> str:
    text = re.sub(r"<[^<>]+>", " ", text)         # strip HTML tags
    text = re.sub(r"&nbsp;|&#160;", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def without_advice(text: str) -> str:
    """The text without links and help sentences, so words in a footer never
    decide what an email is. ('FraudPreLogin' in a link once hid real payments.)"""
    return ADVICE.sub(" ", LINK.sub(" ", text))


def moved_money(text: str, amount_pattern: str = AMOUNT) -> tuple[re.Match, str] | None:
    """(amount, verb) for the first amount that the text says has moved."""
    verbs = [m for m in MOVED.finditer(text) if not NOT_YET.search(text[max(0, m.start() - 20):m.start()])
             and not A_REQUEST.match(text[m.end():m.end() + 40])]
    for amount in re.finditer(amount_pattern, text, re.I):
        gap, verb = min(((max(v.start() - amount.end(), amount.start() - v.end(), 0), v.group(1).lower())
                         for v in verbs), default=(NEAR + 1, ""))
        if gap <= NEAR:
            return amount, verb
    return None


def hints_for(text: str) -> list[str]:
    t = without_advice(text).lower()
    hints = []
    for word, hint in [("refund", "refund"), ("reversed", "reversal"), ("reversal", "reversal"),
                       ("autopay", "autopay"), ("mandate", "autopay"), ("e-mandate", "autopay"),
                       ("atm", "atm"), ("cash withdrawal", "atm"), ("salary", "salary"),
                       ("failed", "failed"), ("declined", "failed")]:
        if word in t and hint not in hints:
            hints.append(hint)
    return hints
