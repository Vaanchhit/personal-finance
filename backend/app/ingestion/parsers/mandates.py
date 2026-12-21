"""UPI AutoPay / e-mandate registration notices. A mandate is permission to
collect money — it is stored apart from any subscription."""
import re

from .base import AMOUNT, EmailMessage, ParsedMandate, clean, to_amount

MANDATE = re.compile(r"(?:UPI[- ]AutoPay|e-?mandate|standing instruction)", re.I)
PAYEE = re.compile(r"(?:towards|for|in favour of|merchant|payee)\s*:?\s*([A-Z][A-Za-z0-9 &.\-]{2,40}?)(?:\s+(?:for|of|with|has|is|on|UMRN)|[.,])", re.I)
MAX = re.compile(r"(?:max(?:imum)? amount|up to|upto|amount)\s*(?:of)?\s*:?\s*" + AMOUNT, re.I)
FREQ = re.compile(r"\b(daily|weekly|monthly|quarterly|half[- ]yearly|yearly|annually|as and when presented)\b", re.I)
UMRN = re.compile(r"\b(?:UMRN|Mandate ref(?:erence)?(?: no\.?)?)\s*:?\s*([A-Z0-9]{8,30})", re.I)
REVOKED = re.compile(r"\b(revoked|cancelled|paused)\b", re.I)


def parse(msg: EmailMessage) -> ParsedMandate | None:
    body = clean(msg.body)
    text = f"{msg.subject} {body}"
    if not MANDATE.search(text) or not re.search(r"(created|registered|set up|successful|revoked|cancelled|paused)", text, re.I):
        return None
    if re.search(r"has been debited|debited from", text, re.I):
        return None  # an execution of a mandate is a transaction, not a registration
    payee = PAYEE.search(body)
    mx, fq, um = MAX.search(body), FREQ.search(body), UMRN.search(body)
    status = "active"
    if r := REVOKED.search(text):
        status = "paused" if r.group(1).lower() == "paused" else "revoked"
    return ParsedMandate(payee.group(1).strip() if payee else "Unknown payee",
                         to_amount(mx.group(1)) if mx else None,
                         fq.group(1).lower() if fq else None,
                         um.group(1) if um else None, msg.received_at, status)
