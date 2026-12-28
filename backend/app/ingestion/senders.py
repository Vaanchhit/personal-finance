"""The sender allow-list: the only mail the Gmail sync reads in full.
Built from the parsers, so adding a parser widens it automatically.

A read-only Gmail grant can technically read the whole mailbox; this list
(and the query built from it) limits what is fetched and processed, but it is
a filter, not a security boundary."""
from datetime import date

from .parsers import axis, cash_log, hdfc, icici, kotak, sbi
from .parsers.orders import ORDER_DOMAINS
from .parsers.receipts import PROVIDERS

# Banks whose alerts have their own reader. Any other sender below goes through
# the general reader, and you confirm each payment it finds.
KNOWN_BANKS = ["Kotak", "HDFC", "ICICI", "SBI", "Axis"]
# "bank.in" covers every address ending in .bank.in, which only licensed Indian banks can get.
BANK_DOMAINS = sorted({"bank.in", "yesbank.in", *kotak.SENDERS, *hdfc.SENDERS, *icici.SENDERS, *sbi.SENDERS,
                       *axis.SENDERS})
RECEIPT_DOMAINS = sorted({d for domains in PROVIDERS.values() for d in domains})


def domains() -> list[str]:
    return sorted({*BANK_DOMAINS, *RECEIPT_DOMAINS, *ORDER_DOMAINS})


def is_bank(sender: str) -> bool:
    s = sender.strip().lower()
    return any(s.endswith("@" + d) or s.endswith("." + d) for d in BANK_DOMAINS)


def unread_bank(sender: str) -> str | None:
    """The domain of a sender that looks like a bank but is not on the list."""
    domain = sender.strip().lower().rpartition("@")[2]
    return domain if "bank" in domain and not is_allowed(sender) else None


def is_allowed(sender: str) -> bool:
    s = sender.strip().lower()
    return any(s.endswith("@" + d) or s.endswith("." + d) for d in domains())


def is_wanted(sender: str, subject: str) -> bool:
    """May this email be opened? Of Muse's emails, only the daily cash log."""
    return is_allowed(sender) or cash_log.is_cash_log(sender, subject)


def gmail_query(after: date | None = None) -> str:
    cash = f'(from:{cash_log.DOMAIN} subject:"{cash_log.SUBJECT}")'
    q = f"{{from:({' OR '.join(domains())}) {cash}}} -subject:OTP"
    return f"{q} after:{after:%Y/%m/%d}" if after else q
