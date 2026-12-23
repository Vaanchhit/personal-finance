"""Fallback for unrecognised bank formats. Low confidence by design: results
are always routed to the review queue."""
import re

from .base import AMOUNT, EmailMessage, ParsedTransaction, clean, hints_for, moved_money, to_amount, without_advice

DIRECTION = re.compile(r"\b(debited|credited|spent|received|paid)\b", re.I)
REF = re.compile(r"\b(?:ref(?:erence)?(?: no\.?| number)?|UPI|RRN)[:\s-]*([0-9]{9,14})\b", re.I)
BANK_HINTS = ("bank", "alerts", "kotak", "yesbank", "idfc", "indusind", "federal", "paytm")


def matches(msg: EmailMessage) -> bool:
    return any(h in msg.sender.lower() for h in BANK_HINTS)


def parse(msg: EmailMessage) -> ParsedTransaction | None:
    body = clean(msg.body)
    if found := moved_money(without_advice(body)):
        amount, word = found
        amt = re.search(re.escape(amount.group(0)), body) or amount
        value = amount.group(1)
    else:
        amt, direction = re.search(AMOUNT, body, re.I), DIRECTION.search(body)
        if not (amt and direction):
            return None
        word, value = direction.group(1).lower(), amt.group(1)
    ref = REF.search(body)
    sentence = body[max(0, amt.start() - 80): amt.end() + 160]
    return ParsedTransaction("unknown", to_amount(value),
                             "credit" if word in ("credited", "received") else "debit",
                             msg.received_at, sentence, None, ref.group(1) if ref else None,
                             hints=hints_for(body) + ["generic_parser"])
