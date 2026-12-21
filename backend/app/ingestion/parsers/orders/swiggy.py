"""Swiggy food delivery and Instamart — noreply@swiggy.in. Same sender, so the
merchant is decided from the content."""
import re

from .spec import MerchantSpec


class SwiggySpec(MerchantSpec):
    def merchant_name(self, msg, text):
        return "Swiggy Instamart" if re.search(r"instamart", f"{msg.subject} {text[:1500]}", re.I) else "Swiggy"


SPEC = SwiggySpec("swiggy", "Swiggy", ("swiggy.in", "swiggy.com"),
                  re.compile(r"order\s*(?:id|no\.?|number|#)\s*[:#]?\s*(\d{8,})", re.I))
