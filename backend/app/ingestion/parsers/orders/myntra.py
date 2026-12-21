"""Myntra (fashion) — updates@myntra.com."""
import re

from .spec import MerchantSpec

SPEC = MerchantSpec("myntra", "Myntra", ("myntra.com",),
                    re.compile(r"order\s*(?:id|no\.?|number|#)\s*[:#]?\s*([\d-]{7,})", re.I))
