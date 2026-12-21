"""Learned alert templates: after the LLM reads an alert format once, a regex
is derived from that email (values become capture groups, every other digit
becomes \\d+) and verified against the same email. The next alert in that
format is parsed deterministically, with no LLM call."""
import re
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..ingestion.parsers.base import ParsedTransaction, hints_for
from ..models import LearnedTemplate
from ..clock import now_local

GROUPS = {
    "amount": r"(?P<amount>[\d,]+(?:\.\d{1,2})?)",
    "reference": r"(?P<reference>[A-Za-z0-9]{4,40})",
    "account_mask": r"(?P<account_mask>\d{3,4})",
    "counterparty_identifier": r"(?P<counterparty_identifier>[\w.\-]+@[\w.\-]+)",
    "counterparty_name": r"(?P<counterparty_name>.+?)",
}
CONSTANTS = ("direction", "payment_method", "account_type", "institution", "status")


def _amount_span(text: str, amount: float) -> tuple[int, int] | None:
    for m in re.finditer(r"(?:₹|Rs\.?|INR)\s?([\d,]+(?:\.\d{1,2})?)", text, re.I):
        try:
            if abs(float(m.group(1).replace(",", "")) - amount) < 0.005:
                return m.span(1)
        except ValueError:
            continue
    # no currency marker: accept a bare number only if it is the single occurrence of that value
    bare = [m for m in re.finditer(r"(?<![\w.,])([\d,]+\.\d{2})(?![\d])", text)
            if abs(float(m.group(1).replace(",", "")) - amount) < 0.005]
    return bare[0].span(1) if len(bare) == 1 else None


def _literal_span(text: str, value: str | None, after_x: bool = False) -> tuple[int, int] | None:
    if not value:
        return None
    if after_x:
        m = re.search(r"(?<=[Xx*])" + re.escape(value) + r"\b", text)
    else:
        m = re.search(r"(?<![\w])" + re.escape(value) + r"(?![\w])", text, re.I)
    return m.span() if m else None


def _generalise(literal: str) -> str:
    out = []
    for part in re.split(r"(\d+|\s+)", literal):
        if not part:
            continue
        if part.isdigit():
            out.append(r"\d+")
        elif part.isspace():
            out.append(r"\s+")
        else:
            out.append(re.escape(part))
    return "".join(out)


def build_pattern(text: str, fields: dict) -> str | None:
    """Regex for the sentence that carries the transaction, or None when the
    values cannot be located unambiguously."""
    spans: dict[str, tuple[int, int]] = {}
    if fields.get("amount") is None or not (span := _amount_span(text, float(fields["amount"]))):
        return None
    spans["amount"] = span
    for key, after_x in (("reference", False), ("account_mask", True), ("counterparty_identifier", False),
                         ("counterparty_name", False)):
        sp = _literal_span(text, fields.get(key), after_x)
        if sp and not any(a < sp[1] and sp[0] < b for a, b in spans.values()):
            spans[key] = sp
    ordered = sorted(spans.items(), key=lambda kv: kv[1][0])
    start = max(0, ordered[0][1][0] - 60)
    end = min(len(text), ordered[-1][1][1] + 40)
    first, last = ordered[0][1][0], ordered[-1][1][1]
    while 0 < start < first and not text[start - 1].isspace():   # start on a word boundary
        start += 1
    while last < end < len(text) and not text[end].isspace():
        end -= 1
    parts, pos = [], start
    for i, (key, (a, b)) in enumerate(ordered):
        parts.append(_generalise(text[pos:a]))
        group = GROUPS[key]
        if key == "counterparty_name" and (i == len(ordered) - 1 and b >= end):
            group = r"(?P<counterparty_name>[^\n]+)"
        parts.append(group)
        pos = b
    parts.append(_generalise(text[pos:end]))
    return "".join(parts)


def _matches_fields(m: re.Match, fields: dict) -> bool:
    g = m.groupdict()
    if abs(float(g["amount"].replace(",", "")) - float(fields["amount"])) >= 0.005:
        return False
    for key in ("reference", "account_mask", "counterparty_identifier"):
        if key in g and g[key] and fields.get(key) and g[key].lower() != str(fields[key]).lower():
            return False
    if g.get("counterparty_name") and fields.get("counterparty_name") and \
            g["counterparty_name"].strip().lower() != fields["counterparty_name"].strip().lower():
        return False
    return True


def learn(db: Session, user_id, sender: str, text: str, fields: dict) -> LearnedTemplate | None:
    pattern = build_pattern(text, fields)
    if not pattern:
        return None
    try:
        m = re.search(pattern, text)
    except re.error:
        return None
    if not m or not _matches_fields(m, fields):
        return None
    if db.scalar(select(LearnedTemplate).where(LearnedTemplate.user_id == user_id, LearnedTemplate.pattern == pattern)):
        return None
    row = LearnedTemplate(user_id=user_id, purpose="bank_alert", sender=sender.lower(), pattern=pattern,
                          constants={k: fields.get(k) for k in CONSTANTS if fields.get(k)})
    db.add(row)
    db.flush()
    return row


def apply(db: Session, user_id, sender: str, text: str, received_at: datetime) -> ParsedTransaction | None:
    rows = db.scalars(select(LearnedTemplate).where(
        LearnedTemplate.user_id == user_id, LearnedTemplate.sender == sender.lower(),
        LearnedTemplate.is_active.is_(True))).all()
    for row in rows:
        try:
            m = re.search(row.pattern, text)
        except re.error:
            row.is_active = False
            continue
        if not m:
            continue
        g, c = m.groupdict(), row.constants or {}
        if not c.get("direction"):
            continue
        row.hits = (row.hits or 0) + 1
        row.last_used_at = now_local().replace(microsecond=0)
        name = (g.get("counterparty_name") or "").strip() or None
        return ParsedTransaction(
            (c.get("institution") or "unknown").lower(), round(float(g["amount"].replace(",", "")), 2), c["direction"],
            received_at, m.group(0)[:1000], g.get("account_mask"), g.get("reference"),
            g.get("counterparty_identifier") or name, name, c.get("payment_method"),
            status=c.get("status") or "success", account_type=c.get("account_type"),
            hints=hints_for(m.group(0)) + ["learned_template"])
    return None
