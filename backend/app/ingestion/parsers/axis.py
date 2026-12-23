"""Axis Bank alert formats (multi-line 'INR x debited / A/c no. / UPI/P2M/...')."""
import re

from .base import AMOUNT, EmailMessage, ParsedTransaction, clean, hints_for, parse_date, to_amount

SENDERS = ("axisbank.com", "axis.bank.in")

UPI = re.compile(AMOUNT + r" (debited|credited) A/c no\. XX(\d{3,4}) (\d{2}-\d{2}-\d{2,4}),? "
                 r"(\d{2}:\d{2}:\d{2}) UPI/(P2[MA])/(\d+)/([^/\n]+?)(?:/|$| Not you)", re.I)


def matches(msg: EmailMessage) -> bool:
    return msg.sender.lower().endswith(SENDERS)


def parse(msg: EmailMessage) -> ParsedTransaction | None:
    body = clean(msg.body)
    if m := UPI.search(body):
        amt, direction, mask, d, t, kind, ref, name = m.groups()
        hints = hints_for(body) + (["p2p"] if kind.upper() == "P2A" else ["p2m"])
        return ParsedTransaction("axis", to_amount(amt), "debit" if direction.lower() == "debited" else "credit", parse_date(f"{d} {t}", msg.received_at),
                                 m.group(0), mask, ref, name.strip(), name.strip(), "upi", hints=hints)
    return None
