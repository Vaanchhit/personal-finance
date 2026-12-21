"""Parser registry. Order matters: bank-specific parsers before the generic fallback."""
from . import axis, generic, hdfc, icici, kotak, mandates, orders, receipts, sbi
from .base import OTP_PATTERN, EmailMessage

BANK_PARSERS = [("hdfc", hdfc), ("icici", icici), ("sbi", sbi), ("axis", axis), ("kotak", kotak)]


def classify_message(msg: EmailMessage) -> str:
    """Decide what kind of message this is before any parsing.
    OTPs and unrelated mail are ignored and never parsed further."""
    # a known shop: its order mails are orders (even if they mention a delivery OTP); the rest is marketing
    if orders.spec_for(msg):
        return "order" if orders.detect(msg) else "ignored"
    text = f"{msg.subject} {msg.body[:2000]}"
    if OTP_PATTERN.search(text):
        return "ignored"
    if kotak.matches(msg) and kotak.is_notice(msg):
        return "ignored"
    if receipts.provider_for(msg):
        return "receipt"
    is_bank = any(p.matches(msg) for _, p in BANK_PARSERS) or generic.matches(msg)
    if not is_bank:
        return "order" if orders.detect(msg) else "ignored"
    if mandates.parse(msg):
        return "mandate"
    return "bank_alert"


def parse_bank_alert(msg: EmailMessage):
    for name, parser in BANK_PARSERS:
        if parser.matches(msg):
            result = parser.parse(msg)
            if result:
                return name, result
    result = generic.parse(msg)
    return ("generic", result) if result else (None, None)
