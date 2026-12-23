"""Ride receipts (Uber, Rapido, Ola). The fare is supporting metadata — the
ledger always records the bank outflow."""
import re

from .base import EmailMessage, ParsedReceipt, clean, to_amount
from .orders.base import html_to_text

PROVIDERS = {"uber": ("uber.com",), "rapido": ("rapido.bike",), "ola": ("olacabs.com",)}
TOTAL = re.compile(r"(?:Total|Total Amount|Amount Paid|Total Fare)\s*:?\s*₹\s?([\d,]+(?:\.\d{1,2})?)", re.I)
# Rapido's booking history shows only the price agreed with the driver. It can
# differ a little from what was paid; the ledger keeps the bank's amount.
AGREED = re.compile(r"Selected Price\s*:?\s*₹\s?([\d,]+(?:\.\d{1,2})?)", re.I)
ADDRESS = re.compile(r"^.+,\s*India$", re.M)      # pickup and drop, each on its own line
PICKUP = re.compile(r"(?:Pickup|From)\s*:?\s*(.+?)(?:\s+(?:Drop|To)\s*:?\s*(.+?))?(?:\s{2}|$|Trip)", re.I)


def provider_for(msg: EmailMessage) -> str | None:
    s = msg.sender.lower()
    for name, domains in PROVIDERS.items():
        if s.endswith(domains):
            return name
    return None


def parse(msg: EmailMessage) -> ParsedReceipt | None:
    provider = provider_for(msg)
    if not provider:
        return None
    text = html_to_text(msg.body)
    body = clean(text)
    m = TOTAL.search(body) or AGREED.search(body)
    if not m:
        return None
    details = {"subject": msg.subject}
    places = ADDRESS.findall(text)
    if len(places) == 2:
        details["pickup"], details["drop"] = (p[:80] for p in places)
    elif m.re is TOTAL and (p := PICKUP.search(body)):
        details["pickup"] = p.group(1)[:80]
        if p.group(2):
            details["drop"] = p.group(2)[:80]
    return ParsedReceipt(provider, to_amount(m.group(1)), msg.received_at, details)
