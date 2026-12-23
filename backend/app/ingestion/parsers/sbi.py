"""State Bank of India alert formats."""
import re

from .base import EmailMessage, ParsedTransaction, clean, hints_for, parse_date, to_amount

SENDERS = ("sbi.co.in", "alerts.sbi.co.in", "sbi.bank.in")

UPI_DEBIT = re.compile(r"A/C X(\d{3,4}) debited by (?:Rs\.?)?\s?([\d,]+(?:\.\d+)?) on date (\w+) "
                       r"trf to (.+?) Ref ?no\.? (\d+)", re.I)
UPI_CREDIT = re.compile(r"A/c X(\d{3,4})-credited by Rs\.?\s?([\d,]+(?:\.\d+)?) on (\w+) "
                        r"transfer from (.+?) Ref No\.? (\d+)", re.I)
ATM = re.compile(r"Rs\.?\s?([\d,]+(?:\.\d+)?) withdrawn at (.+?) from A/c ?X(\d{3,4}) on (\w+)", re.I)


def matches(msg: EmailMessage) -> bool:
    return msg.sender.lower().endswith(SENDERS)


def parse(msg: EmailMessage) -> ParsedTransaction | None:
    body = clean(msg.body)
    if m := UPI_DEBIT.search(body):
        mask, amt, dt, payee, ref = m.groups()
        return ParsedTransaction("sbi", to_amount(amt), "debit", parse_date(dt, msg.received_at),
                                 m.group(0), mask, ref, payee.strip(), payee.strip(), "upi",
                                 hints=hints_for(body))
    if m := UPI_CREDIT.search(body):
        mask, amt, dt, payer, ref = m.groups()
        return ParsedTransaction("sbi", to_amount(amt), "credit", parse_date(dt, msg.received_at),
                                 m.group(0), mask, ref, payer.strip(), payer.strip(), "upi",
                                 hints=hints_for(body))
    if m := ATM.search(body):
        amt, where, mask, dt = m.groups()
        return ParsedTransaction("sbi", to_amount(amt), "debit", parse_date(dt, msg.received_at),
                                 m.group(0), mask, None, "ATM", f"ATM {where.strip()}", "atm",
                                 hints=["atm"])
    return None
