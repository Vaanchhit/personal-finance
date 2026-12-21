"""Flipkart — noreply@flipkart.com / nct.flipkart.com. Order ids look like OD123456789012345678."""
import re

from .spec import MerchantSpec

SPEC = MerchantSpec("flipkart", "Flipkart", ("flipkart.com",),
                    re.compile(r"\b(OD\d{12,22})\b", re.I))
