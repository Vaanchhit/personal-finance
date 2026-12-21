"""Phone number normalisation to E.164 (India is the default region)."""
import re


def normalise_phone(value: str | None, default_country: str = "91") -> str | None:
    """'+91 98200 12345', '098200 12345', 'whatsapp:+919820012345' → '+919820012345'.
    Returns None when the value does not look like a phone number."""
    if not value:
        return None
    v = value.strip().removeprefix("whatsapp:")
    plus = v.startswith("+") or v.startswith("00")
    digits = re.sub(r"\D", "", v)
    if v.startswith("00"):
        digits = digits[2:]
    if not plus:
        digits = digits.lstrip("0")
        if len(digits) == 10:
            digits = default_country + digits
    if not 8 <= len(digits) <= 15:
        return None
    return "+" + digits
