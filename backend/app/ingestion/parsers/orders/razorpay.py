"""Razorpay payment receipts — no-reply@razorpay.com. No items, but the
merchant name links a cryptic bank descriptor to a real shop."""
import re

from .base import AMT, ParsedOrder, to_amount
from .spec import MerchantSpec

PAID_TO = re.compile(r"(?:payment (?:of|for)\s+.*?\s+to|paid (?:successfully )?to|payment to|merchant\s*:)\s*"
                     r"([A-Za-z0-9&.'\- ]{2,60}?)(?:\s+(?:is|was|has|on|via|for)\b|[|\n,.])", re.I)


PAYMENT_OF = re.compile(r"(?:payment of|amount(?: paid)?\s*:?)\s*" + AMT, re.I)


class RazorpaySpec(MerchantSpec):
    def merchant_name(self, msg, text):
        m = PAID_TO.search(f"{msg.subject}\n{text}")
        return m.group(1).strip().title() if m else "Razorpay merchant"

    def post_process(self, order: ParsedOrder, msg, text):
        order.items = []          # receipts list the payment, not products
        if order.total is None and (m := PAYMENT_OF.search(text)):
            order.total = to_amount(m.group(1))
        order.details["via"] = "razorpay"


SPEC = RazorpaySpec("razorpay", "Razorpay", ("razorpay.com",),
                    re.compile(r"payment\s*id\s*[:#]?\s*(pay_\w{8,})", re.I), base_confidence=0.85,
                    expects_items=False)
