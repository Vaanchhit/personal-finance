"""A merchant order parser is a MerchantSpec: who sends the mail, how to find
the order id, and what to call the merchant. Parsing itself is shared."""
import re
from dataclasses import dataclass

from ..base import EmailMessage
from .base import ParsedOrder, extract_items, fallback_ref, find_first, find_total, html_to_text, order_status, score

ORDER_HINT = re.compile(r"\border\b|\bdelivered\b|\bbooking\b|\bbooked\b|\btickets?\b|\breceipt\b|\binvoice\b|"
                        r"payment (?:successful|received|confirmation)", re.I)
PROMO_HINT = re.compile(r"\b(?:\d+% off|flat ₹?\d+ off|use code|coupon code|sale is live|offer ends|"
                        r"limited time|unsubscribe from (?:offers|promotions))\b", re.I)


@dataclass
class MerchantSpec:
    key: str
    name: str
    domains: tuple[str, ...]
    order_id: re.Pattern
    base_confidence: float = 0.9
    requires_order_id: bool = True
    expects_items: bool = True

    def matches(self, msg: EmailMessage) -> bool:
        s = msg.sender.lower()
        return any(s.endswith("@" + d) or s.endswith("." + d) for d in self.domains)

    def merchant_name(self, msg: EmailMessage, text: str) -> str:
        return self.name

    def looks_like_order(self, msg: EmailMessage, text: str) -> bool:
        head = f"{msg.subject}\n{text[:3000]}"
        if not ORDER_HINT.search(head):
            return False
        has_id = bool(self.order_id.search(text))
        if self.requires_order_id and not has_id:
            return False
        if not has_id and PROMO_HINT.search(head):
            return False
        return find_total(text) is not None or has_id

    def might_be_order(self, msg: EmailMessage, text: str) -> bool:
        """Looks like an order (hint words and a total, no promotion) in a
        layout the order-id pattern doesn't know: worth one LLM look."""
        head = f"{msg.subject}\n{text[:3000]}"
        return bool(ORDER_HINT.search(head)) and not PROMO_HINT.search(head) and find_total(text) is not None

    def parse(self, msg: EmailMessage) -> ParsedOrder | None:
        text = html_to_text(msg.body)
        if not self.looks_like_order(msg, text):
            return None
        total = find_total(text)
        items, extras = extract_items(text)
        merchant = self.merchant_name(msg, text)
        ref = find_first(self.order_id, text) or fallback_ref(merchant, total, msg.received_at)
        order = ParsedOrder(merchant=merchant, order_ref=ref, order_time=msg.received_at, total=total,
                            items=items, status=order_status(msg, text), parser=f"order:{self.key}",
                            details={k: v for k, v in extras.items() if v})
        self.post_process(order, msg, text)
        order.confidence = score(order, self.base_confidence, self.expects_items)
        return order

    def post_process(self, order: ParsedOrder, msg: EmailMessage, text: str) -> None:
        """Hook for merchant quirks."""
