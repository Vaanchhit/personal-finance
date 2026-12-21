"""Amazon.in — auto-confirm@amazon.in, shipment-tracking@amazon.in. Order ids look like 402-1234567-1234567."""
import re

from .spec import MerchantSpec

SPEC = MerchantSpec("amazon", "Amazon", ("amazon.in",),
                    re.compile(r"(?:order\s*(?:id|#|no\.?|number)?\s*[:#]?\s*)?(\d{3}-\d{7}-\d{7})", re.I))
