"""Nykaa (beauty) — noreply@nykaa.com. Items are usually stacked: name, Qty, price."""
import re

from .spec import MerchantSpec

SPEC = MerchantSpec("nykaa", "Nykaa", ("nykaa.com", "nykaafashion.com"),
                    re.compile(r"order\s*(?:id|no\.?|number|#)\s*[:#]?\s*([A-Z]{0,5}-?\d[\w-]{5,})", re.I))
