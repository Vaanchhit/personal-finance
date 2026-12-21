"""Kotak Mahindra Bank alert formats (bankalerts@kotak.bank.in, Kotak811)."""
import re

from .base import AMOUNT, EmailMessage, ParsedTransaction, clean, hints_for, parse_date, to_amount

SENDERS = ("kotak.bank.in", "kotak.com")

UPI = re.compile(AMOUNT + r" has been successfully (debited from|credited to) your Kotak Bank Account ending (\d{3,4}) "
                 r"on (\d{1,2}-\d{1,2}-\d{2,4}) (?:to|from) (.+?) under UPI Reference Number \(RRN\) (\d+)", re.I)
CARD = re.compile(r"transaction of " + AMOUNT + r" on (.+?) using Kotak Bank (Debit|Credit) Card XX(\d{4}) on "
                  r"(\d{1,2}/\d{1,2}/\d{4}(?: \d{1,2}:\d{2}(?::\d{2})?)?)(?: from your account XX(\d{3,4}))?"
                  r".*?(?:reference No is:?\s*(\w+))?", re.I)
K811 = re.compile(r"received a UPI Credit in your Kotak A/c \(XX(\d{3,4})\).*?Date:\s*(\S+)\s+Amount:\s*₹\s?([\d,]+(?:\.\d{1,2})?)"
                  r"\s+Sender:\s*(.+?)\s+UPI Reference Number \(RRN\):\s*(\d+)", re.I)
REVERSAL = re.compile(AMOUNT + r" is credited to your Kotak Bank Account X*(\d{3,4}) for reversal of UPI transaction (\d+)", re.I)
MONEY = re.compile(r"(?:Rs\.?|INR|₹)\s?[\d,]+", re.I)
# account notices that are not transactions
NOT_A_TRANSACTION = re.compile(r"activation|deactivation|limit modification|is declined|e-?statement|"
                               r"password|login|registered (?:mobile|email)", re.I)


def is_notice(msg: EmailMessage) -> bool:
    """Service notices, maintenance windows, card-setting changes and marketing
    from Kotak's alert senders: nothing to record unless a parser finds a transaction."""
    text = f"{msg.subject} {clean(msg.body)[:3000]}"
    return parse(msg) is None and (NOT_A_TRANSACTION.search(text) is not None or MONEY.search(text) is None)


def matches(msg: EmailMessage) -> bool:
    return msg.sender.lower().endswith(SENDERS)


def parse(msg: EmailMessage) -> ParsedTransaction | None:
    body = clean(msg.body)
    if m := UPI.search(body):
        amt, verb, mask, dt, party, ref = m.groups()
        direction = "debit" if verb.lower().startswith("debited") else "credit"
        return ParsedTransaction("kotak", to_amount(amt), direction, parse_date(dt, msg.received_at), m.group(0),
                                 mask, ref, party.strip(), party.strip(), "upi", account_type="savings",
                                 hints=hints_for(body))
    if m := REVERSAL.search(body):
        amt, mask, ref = m.groups()
        sent = re.search(r"sent by the System\s*:?\s*(\d{2}/\d{2}/\d{2,4}(?: \d{1,2}:\d{2})?)", body)
        when = parse_date(sent.group(1), msg.received_at) if sent else msg.received_at
        return ParsedTransaction("kotak", to_amount(amt), "credit", when, m.group(0), mask, ref,
                                 None, "UPI reversal", "upi", is_reversal=True, account_type="savings",
                                 hints=hints_for(body) + ["reversal"])
    if m := K811.search(body):
        mask, dt, amt, party, ref = m.groups()
        return ParsedTransaction("kotak", to_amount(amt), "credit", parse_date(dt, msg.received_at), m.group(0),
                                 mask, ref, party.strip(), party.strip(), "upi", account_type="savings",
                                 hints=hints_for(body))
    if m := CARD.search(body):
        amt, merchant, kind, card, dt, acct, ref = m.groups()
        debit_card = kind.lower() == "debit"
        return ParsedTransaction("kotak", to_amount(amt), "debit", parse_date(dt, msg.received_at), m.group(0),
                                 acct if debit_card and acct else card, ref, merchant.strip(), merchant.strip(), "card",
                                 account_type="savings" if debit_card else "credit_card", hints=hints_for(body))
    return None
