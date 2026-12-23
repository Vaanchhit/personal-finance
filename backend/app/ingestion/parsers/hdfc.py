"""HDFC Bank alert formats (UPI debit/credit, credit card spend/refund)."""
import re

from .base import AMOUNT, EmailMessage, ParsedTransaction, clean, hints_for, parse_date, to_amount

SENDERS = ("hdfcbank.net", "hdfcbank.com", "hdfcbank.bank.in", "hdfc.bank.in")

UPI_DEBIT = re.compile(
    AMOUNT + r" has been debited from (?:account|a/c) \**(\d{3,4}) to VPA (\S+)\s+(.*?) on "
    r"(\d{1,2}[-/]\d{1,2}[-/]\d{2,4})\.? Your UPI transaction reference number is (\d+)", re.I)
UPI_CREDIT = re.compile(
    AMOUNT + r" is successfully credited to your (?:account|a/c) \**(\d{3,4}) by VPA (\S+)\s+(.*?) on "
    r"(\d{1,2}[-/]\d{1,2}[-/]\d{2,4})\.? Your UPI transaction reference number is (\d+)", re.I)
CARD_SPEND = re.compile(
    r"HDFC Bank Credit Card ending (\d{4}) for " + AMOUNT + r" at (.+?) on "
    r"(\d{1,2}[-/]\d{1,2}[-/]\d{2,4}(?: \d{1,2}:\d{2}(?::\d{2})?)?)\.?(?: Authori[sz]ation code:?-?\s*(\w+))?", re.I)
NEFT_CREDIT = re.compile(
    AMOUNT + r" has been credited to your (?:account|a/c) \**(\d{3,4}) by (NEFT|IMPS|RTGS) from (.+?) on "
    r"(\d{1,2}[-/]\d{1,2}[-/]\d{2,4})\.?(?: Ref(?:erence)?:? ?(\w+))?", re.I)
CARD_REFUND = re.compile(
    AMOUNT + r" refund from (.+?) has been credited to your HDFC Bank Credit Card ending (\d{4})"
    r"(?: on (\d{1,2}[-/]\d{1,2}[-/]\d{2,4}))?", re.I)


def matches(msg: EmailMessage) -> bool:
    return msg.sender.lower().endswith(SENDERS)


def parse(msg: EmailMessage) -> ParsedTransaction | None:
    body = clean(msg.body)
    if m := UPI_DEBIT.search(body):
        amt, mask, vpa, name, dt, ref = m.groups()
        return ParsedTransaction("hdfc", to_amount(amt), "debit", parse_date(dt, msg.received_at),
                                 m.group(0), mask, ref, vpa.lower(), name.strip() or None, "upi",
                                 hints=hints_for(body))
    if m := UPI_CREDIT.search(body):
        amt, mask, vpa, name, dt, ref = m.groups()
        return ParsedTransaction("hdfc", to_amount(amt), "credit", parse_date(dt, msg.received_at),
                                 m.group(0), mask, ref, vpa.lower(), name.strip() or None, "upi",
                                 hints=hints_for(body))
    if m := CARD_SPEND.search(body):
        mask, amt, merchant, dt, auth = m.groups()
        return ParsedTransaction("hdfc", to_amount(amt), "debit", parse_date(dt, msg.received_at),
                                 m.group(0), mask, auth, merchant.strip(), merchant.strip(), "card",
                                 hints=hints_for(body))
    if m := NEFT_CREDIT.search(body):
        amt, mask, rail, payer, dt, ref = m.groups()
        return ParsedTransaction("hdfc", to_amount(amt), "credit", parse_date(dt, msg.received_at),
                                 m.group(0), mask, ref, payer.strip().lower(), payer.strip(), rail.lower(),
                                 hints=hints_for(body))
    if m := CARD_REFUND.search(body):
        amt, merchant, mask, dt = m.groups()
        return ParsedTransaction("hdfc", to_amount(amt), "credit",
                                 parse_date(dt, msg.received_at) if dt else msg.received_at,
                                 m.group(0), mask, None, merchant.strip(), merchant.strip(), "card",
                                 hints=["refund"])
    return None
