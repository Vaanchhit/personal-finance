"""Parser registry. Order matters: bank-specific parsers before the generic fallback."""
import re

from . import axis, cash_log, generic, hdfc, icici, kotak, mandates, orders, receipts, sbi
from .base import BARE_AMOUNT, OTP_PATTERN, EmailMessage, clean, moved_money, without_advice

# Raise this when a bank parser learns a new layout: bank emails that were skipped
# before are then read once more (gmail_sync._queue_rereads).
PARSER_VERSION = 4
BANK_PARSERS = [("hdfc", hdfc), ("icici", icici), ("sbi", sbi), ("axis", axis), ("kotak", kotak)]


MONEY = re.compile(r"(?:Rs\.?|INR|₹)\s?[\d,]+", re.I)
# account notices that are not transactions
NOT_A_TRANSACTION = re.compile(r"activation|deactivation|limit modification|is declined|e-?statement|"
                               r"password|\blogin\b|registered (?:mobile|email)|plan will expire", re.I)

# Why an email was skipped, in words shown to the user.
SKIP_OTP = "A one-time code"
SKIP_NOTICE = "A service notice, not a payment"
SKIP_NO_AMOUNT = "It has no amount"
SKIP_PROMOTION = "A shop email that isn’t an order"
SKIP_OTHER = "Not from a bank, ride or shop"


def classify(msg: EmailMessage) -> tuple[str, str | None]:
    """(kind, why it was skipped). A payment is looked for first: an email that
    says money moved is never dropped because of another word in it."""
    if cash_log.matches(msg):
        return "cash_log", None
    # a known shop: its order mails are orders (even if they mention a delivery OTP); the rest is marketing
    if orders.spec_for(msg):
        return ("order", None) if orders.detect(msg) else ("ignored", SKIP_PROMOTION)
    ride = receipts.provider_for(msg)
    if ride and receipts.parse(msg):
        return "receipt", None
    is_bank = any(p.matches(msg) for _, p in BANK_PARSERS) or generic.matches(msg)
    text = without_advice(f"{msg.subject}. {clean(msg.body)[:3000]}")
    moved = False
    if is_bank:
        if any(p.matches(msg) and p.parse(msg) for _, p in BANK_PARSERS):
            return ("mandate" if mandates.parse(msg) else "bank_alert"), None
        moved = bool(moved_money(text) or moved_money(text, BARE_AMOUNT))
    if OTP_PATTERN.search(text) and not moved:
        return "ignored", SKIP_OTP
    if ride:
        return "receipt", None
    if not is_bank:
        return ("order", None) if orders.detect(msg) else ("ignored", SKIP_OTHER)
    if mandates.parse(msg):
        return "mandate", None
    if not moved and NOT_A_TRANSACTION.search(text):
        return "ignored", SKIP_NOTICE
    if not moved and not MONEY.search(text):
        return "ignored", SKIP_NO_AMOUNT
    return "bank_alert", None


def classify_message(msg: EmailMessage) -> str:
    return classify(msg)[0]


def parse_bank_alert(msg: EmailMessage):
    for name, parser in BANK_PARSERS:
        if parser.matches(msg):
            result = parser.parse(msg)
            if result:
                return name, result
    result = generic.parse(msg)
    return ("generic", result) if result else (None, None)
