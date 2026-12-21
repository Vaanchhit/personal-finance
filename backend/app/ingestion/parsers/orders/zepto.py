"""Zepto (groceries) — no-reply@zeptonow.com."""
import re

from .spec import MerchantSpec

SPEC = MerchantSpec("zepto", "Zepto", ("zeptonow.com", "zepto.com", "zepto.co.in"),
                    re.compile(r"order\s*(?:id|no\.?|number|#)\s*[:#]?\s*([A-Z0-9]{6,})", re.I))
