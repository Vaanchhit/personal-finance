"""BookMyShow — tickets@bookmyshow.email. A booking is one line item: N tickets
for a show; convenience fees are kept as fees."""
import re

from .base import AMT, ParsedItem, to_amount
from .spec import MerchantSpec

TICKETS = re.compile(r"(\d{1,2})\s*tickets?\b", re.I)
TITLE = re.compile(r"(?:booking (?:confirmed|confirmation)\s*(?:for|:|-)\s*|your tickets? for\s+)(.+?)(?:\s+(?:at|on|is|are)\b|[|\n,!])",
                   re.I)
TICKET_AMOUNT = re.compile(r"ticket (?:amount|price|cost)s?[^₹\n\d]{0,20}" + AMT, re.I)


class BookMyShowSpec(MerchantSpec):
    def post_process(self, order, msg, text):
        if order.items:
            return
        title = TITLE.search(f"{msg.subject}\n{text}")
        qty = TICKETS.search(text)
        amount = TICKET_AMOUNT.search(text)
        if title:
            n = int(qty.group(1)) if qty else 1
            total = to_amount(amount.group(1)) if amount else order.total
            order.items = [ParsedItem(f"{title.group(1).strip()[:80]} — tickets", n,
                                      round(total / n, 2) if total else None, total)]


SPEC = BookMyShowSpec("bookmyshow", "BookMyShow", ("bookmyshow.com", "bookmyshow.email"),
                      re.compile(r"(?:booking\s*(?:id|ref(?:erence)?|no\.?)|order\s*(?:id|no\.?))\s*[:#]?\s*([A-Z0-9]{6,})",
                                 re.I))
