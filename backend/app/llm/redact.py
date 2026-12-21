"""Redaction applied to every text before it leaves for an LLM provider.

  - account and card numbers → last 4 digits only (XXXX1234)
  - email addresses and phone numbers → removed
  - the salutation name ("Dear Asha,") → "Dear Customer,"
  - footers / disclaimers → dropped
  - length capped (default 2,000 characters)
UPI references are kept: they are needed for de-duplication and identify
nothing on their own. UPI handles (name@bank) are kept for classification."""
import re

MAX_CHARS = 2000

_CARD = re.compile(r"\b(?:\d{4}[ -]){3}\d{1,7}\b|\b\d{13,19}\b")
_ACCOUNT_CTX = re.compile(r"((?:a/?c|acct|account|card)(?:\s+(?:no\.?|number|ending(?:\s+with)?))?[\s:#.]*)"
                          r"([X*x\d]{2,}\d{4})\b", re.I)
_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")
_PHONE = re.compile(r"(?<![\w])(?:\+?91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}(?![\w])|\b1800[\s-]?\d{3}[\s-]?\d{3,4}\b")
_SALUTATION = re.compile(r"\b(Dear|Hi|Hello|Hey)\s+[A-Za-z][A-Za-z .'-]{0,40}?(,|\n)")
_ADDRESS = re.compile(r"(?:delivery|shipping|billing) address|deliver(?:ing|ed)? to\b", re.I)
_FOOTER = re.compile(r"(warm regards|best regards|regards,|this is a system[- ]generated|this is an auto|"
                     r"disclaimer|do not reply|please do not reply|to unsubscribe|unsubscribe|"
                     r"need assistance\?|for any queries|privacy policy|terms (?:and|&) conditions)", re.I)


def _last4(match: re.Match) -> str:
    digits = re.sub(r"\D", "", match.group(0))
    return "XXXX" + digits[-4:]


def redact(text: str, max_chars: int = MAX_CHARS) -> str:
    t = text.replace("\r", "")
    footer = _FOOTER.search(t, 80)
    if footer:
        t = t[:footer.start()]
    t = _SALUTATION.sub(lambda m: f"{m.group(1)} Customer{m.group(2)}", t)
    t = _EMAIL.sub("[email]", t)
    t = _ACCOUNT_CTX.sub(lambda m: m.group(1) + "XXXX" + re.sub(r"\D", "", m.group(2))[-4:], t)
    t = _CARD.sub(_last4, t)
    t = _PHONE.sub("[phone]", t)
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r"\n\s*\n+", "\n", t).strip()
    return t[:max_chars]


def drop_address_blocks(text: str, lines_after: int = 4) -> str:
    """Order emails carry the delivery address: drop the heading and the next few lines."""
    out, skip = [], 0
    for line in text.split("\n"):
        if _ADDRESS.search(line) and len(line.strip()) <= 40:   # a heading, not a sentence
            skip = lines_after + 1
        if skip:
            skip -= 1
            continue
        out.append(line)
    return "\n".join(out)


def template_key(sender: str, text: str) -> str:
    """Format fingerprint: sender plus the text with every number masked, so
    alerts that differ only in amounts, dates and references share a key
    (a number of any length, with its , . separators, becomes one '#')."""
    import hashlib
    skeleton = re.sub(r"\d[\d,.]*", "#", re.sub(r"\s+", " ", text.lower())).strip()
    return hashlib.sha256(f"{sender.lower()}|{skeleton}".encode()).hexdigest()[:40]


def mask_names(text: str, names: list[str]) -> tuple[str, dict[str, str]]:
    """Replace the user's known people (saved people and imported contacts)
    with placeholders before text leaves the server. Returns the masked text
    and placeholder → name, so extracted fields can be put back locally."""
    mapping: dict[str, str] = {}
    for name in sorted({n.strip() for n in names if n and len(n.strip()) >= 3}, key=len, reverse=True):
        pattern = re.compile(r"(?<![\w])" + r"\s+".join(map(re.escape, name.split())) + r"(?![\w])", re.I)
        if pattern.search(text):
            token = f"PERSON_{len(mapping) + 1}"
            mapping[token] = name
            text = pattern.sub(token, text)
    return text, mapping


def unmask(value: str | None, mapping: dict[str, str]) -> str | None:
    if not value:
        return value
    for token, name in mapping.items():
        value = value.replace(token, name)
    return value
