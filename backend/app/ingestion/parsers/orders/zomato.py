"""Zomato — noreply@zomato.com. Lines look like '1 x Paneer Tikka ₹280'."""
import re

from .spec import MerchantSpec


class ZomatoSpec(MerchantSpec):
    def post_process(self, order, msg, text):
        m = re.search(r"(?:order from|your order from|ordered from)\s+(.+?)(?:\s+(?:has|is|was)\b|[,.\n])", text, re.I)
        if m:
            order.details["restaurant"] = m.group(1).strip()[:80]


SPEC = ZomatoSpec("zomato", "Zomato", ("zomato.com",),
                  re.compile(r"order\s*(?:id|no\.?|number|#)\s*[:#]?\s*(\d{6,})", re.I))
