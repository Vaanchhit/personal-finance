"""Blinkit (groceries) — noreply@blinkit.com."""
import re

from .spec import MerchantSpec

SPEC = MerchantSpec("blinkit", "Blinkit", ("blinkit.com", "grofers.com"),
                    re.compile(r"order\s*(?:id|no\.?|number|#)\s*[:#]?\s*((?:ORD)?\d{6,}|ORD\w{6,})", re.I))
