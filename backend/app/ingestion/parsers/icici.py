"""ICICI Bank alert formats."""
import re

from .base import AMOUNT, EmailMessage, ParsedTransaction, clean, hints_for, parse_date, to_amount

SENDERS = ("icicibank.com", "icici.bank.in")
DATE = r"(\d{1,2}-[A-Za-z]{3}-\d{2,4})"

UPI_DEBIT = re.compile(r"Acct XX(\d{3,4}) debited for " + AMOUNT + r" on " + DATE +
                       r"; (.+?) credited\. UPI:(\d+)", re.I)
UPI_CREDIT = re.compile(r"Acct XX(\d{3,4}) is credited with " + AMOUNT + r" on " + DATE +
                        r" from (.+?)\. UPI:(\d+)", re.I)
CARD_SPEND = re.compile(AMOUNT + r" spent (?:using|on) ICICI Bank Card XX(\d{4}) on " + DATE +
                        r" (?:on|at) (.+?)\. ", re.I)


def matches(msg: EmailMessage) -> bool:
    return msg.sender.lower().endswith(SENDERS)


def parse(msg: EmailMessage) -> ParsedTransaction | None:
    body = clean(msg.body)
    if m := UPI_DEBIT.search(body):
        mask, amt, dt, payee, ref = m.groups()
        return ParsedTransaction("icici", to_amount(amt), "debit", parse_date(dt, msg.received_at),
                                 m.group(0), mask, ref, payee.strip(), payee.strip(), "upi",
                                 hints=hints_for(body))
    if m := UPI_CREDIT.search(body):
        mask, amt, dt, payer, ref = m.groups()
        return ParsedTransaction("icici", to_amount(amt), "credit", parse_date(dt, msg.received_at),
                                 m.group(0), mask, ref, payer.strip(), payer.strip(), "upi",
                                 hints=hints_for(body))
    if m := CARD_SPEND.search(body):
        amt, mask, dt, merchant = m.groups()
        return ParsedTransaction("icici", to_amount(amt), "debit", parse_date(dt, msg.received_at),
                                 m.group(0), mask, None, merchant.strip(), merchant.strip(), "card",
                                 hints=hints_for(body))
    return None
