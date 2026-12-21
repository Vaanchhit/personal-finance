"""Heuristic extractor for order emails from merchants without a template.
Used for unknown senders (only when the email clearly is an order) and as
the shape the LLM fallback fills in."""
import re

from ..base import EmailMessage
from .base import ParsedOrder, extract_items, fallback_ref, find_first, find_total, html_to_text, order_status, score

ORDER_ID = re.compile(r"order\s*(?:id|no\.?|number|#)\s*[:#]?\s*([A-Z0-9][\w-]{4,})", re.I)
ORDER_WORDS = re.compile(r"\border (?:confirmed|placed|summary|details|delivered|receipt)\b|thank you for (?:your )?"
                         r"(?:order|shopping|purchase)", re.I)


def merchant_from_sender(sender: str) -> str:
    domain = sender.lower().split("@")[-1]
    parts = [p for p in domain.split(".") if p not in ("com", "in", "co", "net", "org", "mail", "email", "mailer",
                                                        "info", "noreply", "notifications", "updates")]
    return (parts[-1] if parts else domain).replace("-", " ").title()


def looks_like_order(msg: EmailMessage, text: str) -> bool:
    return bool(ORDER_ID.search(text) and ORDER_WORDS.search(f"{msg.subject}\n{text[:3000]}") and find_total(text))


def parse(msg: EmailMessage) -> ParsedOrder | None:
    text = html_to_text(msg.body)
    if not looks_like_order(msg, text):
        return None
    items, extras = extract_items(text)
    if not items:
        return None
    merchant = merchant_from_sender(msg.sender)
    total = find_total(text)
    order = ParsedOrder(merchant=merchant, order_ref=find_first(ORDER_ID, text) or fallback_ref(merchant, total, msg.received_at),
                        order_time=msg.received_at, total=total, items=items, status=order_status(msg, text),
                        parser="order:generic", details={k: v for k, v in extras.items() if v})
    order.confidence = score(order, 0.65)
    return order


def is_order_like(msg: EmailMessage) -> bool:
    return looks_like_order(msg, html_to_text(msg.body))



