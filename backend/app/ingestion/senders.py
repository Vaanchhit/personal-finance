"""The sender allow-list: the only mail the Gmail sync reads in full.
Built from the parsers, so adding a parser widens it automatically.

A read-only Gmail grant can technically read the whole mailbox; this list
(and the query built from it) limits what is fetched and processed, but it is
a filter, not a security boundary."""
from datetime import date

from .parsers import kotak
from .parsers.orders import ORDER_DOMAINS
from .parsers.receipts import PROVIDERS

BANK_DOMAINS = sorted({*kotak.SENDERS, "hdfcbank.net", "hdfcbank.bank.in", "icicibank.com", "sbi.co.in",
                       "alerts.sbi.co.in", "axisbank.com", "yesbank.in", "yes.bank.in"})
RECEIPT_DOMAINS = sorted({d for domains in PROVIDERS.values() for d in domains})


def domains() -> list[str]:
    return sorted({*BANK_DOMAINS, *RECEIPT_DOMAINS, *ORDER_DOMAINS})


def is_allowed(sender: str) -> bool:
    s = sender.strip().lower()
    return any(s.endswith("@" + d) or s.endswith("." + d) for d in domains())


def gmail_query(after: date | None = None) -> str:
    q = f"from:({' OR '.join(domains())}) -subject:OTP -\"one time password\""
    return f"{q} after:{after:%Y/%m/%d}" if after else q
