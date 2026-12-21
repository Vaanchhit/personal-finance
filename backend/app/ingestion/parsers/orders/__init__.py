"""Order / purchase email parsers. Merchant templates first, then the generic
extractor; the LLM fallback (app.llm.extract) is applied by the pipeline."""
from ..base import EmailMessage
from . import amazon, blinkit, bookmyshow, flipkart, generic, myntra, nykaa, razorpay, swiggy, zepto, zomato
from .base import ParsedItem, ParsedOrder, html_to_text
from .spec import MerchantSpec

SPECS: list[MerchantSpec] = [m.SPEC for m in (nykaa, swiggy, zomato, blinkit, zepto, amazon, flipkart, myntra,
                                               bookmyshow, razorpay)]
ORDER_DOMAINS: list[str] = sorted({d for s in SPECS for d in s.domains})


def spec_for(msg: EmailMessage) -> MerchantSpec | None:
    return next((s for s in SPECS if s.matches(msg)), None)


def detect(msg: EmailMessage) -> str | None:
    """'merchant' for a known merchant's order email, 'merchant_unknown_layout'
    for a known merchant's mail that looks like an order the parser can't read
    (the LLM fallback may), 'generic' for an obvious order from anyone else,
    None otherwise (promotions, newsletters …)."""
    spec = spec_for(msg)
    if spec:
        text = html_to_text(msg.body)
        if spec.looks_like_order(msg, text):
            return "merchant"
        return "merchant_unknown_layout" if spec.might_be_order(msg, text) else None
    return "generic" if generic.is_order_like(msg) else None


def parse(msg: EmailMessage) -> ParsedOrder | None:
    spec = spec_for(msg)
    if spec:
        return spec.parse(msg)
    return generic.parse(msg)


__all__ = ["ORDER_DOMAINS", "SPECS", "ParsedItem", "ParsedOrder", "detect", "parse", "spec_for"]
