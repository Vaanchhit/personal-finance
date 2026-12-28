"""The daily cash log that a Muse assistant (muse.ai) emails as JSON.

Subject: CASH-LOG YYYY-MM-DD. Body:
  {"type": "cash_log", "version": 1, "date": "2027-01-01", "revision": 1, "status": "confirmed",
   "currency": "INR", "items": [{"amount": 80, "category": "auto_cab", "note": "auto"}], "total": 80}

An assistant wrote it, so small slips in packaging (a greeting, a code block,
curly quotes) are tolerated, but a value that is unclear is never guessed:
the log is refused with a reason, or its items wait in review."""
import json
import math
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from itertools import islice

from .base import EmailMessage
from .orders.base import html_to_text

DOMAIN, SUBJECT = "muse.ai", "CASH-LOG"
SENDER = re.compile(r"^muse-[a-z0-9._+-]+@muse\.ai$", re.I)
SUBJECT_LINE = re.compile(rf"^\s*{SUBJECT}\b", re.I)
STATUSES = ("confirmed", "none", "unconfirmed", "no_reply")
OLDEST = timedelta(days=60)
# code in the email → Ledger's category, subcategory
CATEGORIES: dict[str, tuple[str, str | None]] = {
    "auto_cab": ("Transport", "Auto"), "metro_bus": ("Transport", "Metro"), "eating_out": ("Food", "Restaurants"),
    "tea_snacks": ("Food", "Cafe"), "groceries": ("Food", "Groceries"), "shopping": ("Shopping", None),
    "health": ("Health", None), "salon": ("Personal care", "Salon"), "poker": ("Entertainment", "Poker"),
    "other": ("Other", "Uncategorised"),
}


class BadLog(ValueError):
    """Why a cash log was refused, in words shown to the user."""


@dataclass(frozen=True)
class CashItem:
    amount: float
    code: str
    note: str


@dataclass
class CashLog:
    day: date
    revision: int
    status: str
    items: list[CashItem] = field(default_factory=list)
    doubt: str | None = None        # why the items must be confirmed in review


def is_cash_log(sender: str, subject: str) -> bool:
    return bool(SENDER.match(sender.strip()) and SUBJECT_LINE.match(subject or ""))


def matches(msg: EmailMessage) -> bool:
    return is_cash_log(msg.sender, msg.subject)


def _find_json(body: str) -> dict:
    text = html_to_text(body[:50_000]).replace("\xa0", " ")
    decoder = json.JSONDecoder(strict=False)        # a wrapped line inside a note is fine
    for t in (text, re.sub("[“”]", '"', text)):
        for m in islice(re.finditer(r"\{", t), 40):
            try:
                found, _ = decoder.raw_decode(t, m.start())
            except ValueError:
                continue
            if isinstance(found, dict) and found.get("type") == "cash_log":
                return found
    raise BadLog("The cash log isn’t valid JSON")


def _money(value) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise BadLog("An amount in the cash log isn’t a number")
    return round(float(value), 2)


def parse(msg: EmailMessage) -> CashLog:
    d = _find_json(msg.body)
    if d.get("version") != 1:
        raise BadLog("The cash log uses a format Ledger doesn’t know")
    if d.get("currency", "INR") != "INR":
        raise BadLog("The cash log isn’t in rupees")
    try:
        day = date.fromisoformat(d.get("date"))
    except (TypeError, ValueError):
        raise BadLog("The cash log has no clear date") from None
    if not msg.received_at.date() - OLDEST <= day <= msg.received_at.date():
        raise BadLog("The date in the cash log doesn’t look right")
    status, revision, raw = d.get("status"), d.get("revision", 1), d.get("items")
    if status not in STATUSES:
        raise BadLog("The cash log has an unknown status")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 1:
        raise BadLog("The cash log has an unclear revision number")
    if not isinstance(raw, list) or not all(isinstance(i, dict) for i in raw):
        raise BadLog("The cash log has no list of items")
    total = _money(d.get("total"))
    items, doubt = [], None
    for i in raw:
        amount, code = _money(i.get("amount")), i.get("category")
        if amount == 0:
            raise BadLog("An item in the cash log has no amount")
        if code not in CATEGORIES:
            code, doubt = "other", "Muse used a category Ledger doesn’t know. Is this right?"
        items.append(CashItem(amount, code, re.sub(r"\s+", " ", str(i.get("note") or "")).strip()[:80]))
    if abs(sum(i.amount for i in items) - total) > 0.01:
        doubt = "Muse’s total didn’t match its items. Is this right?"
    if status == "unconfirmed" or (items and status in ("none", "no_reply")):
        status, doubt = "unconfirmed", "You didn’t confirm this with Muse. Is it right?"
    if not items:
        if total:
            raise BadLog("The cash log has a total but no items")
        status = {"confirmed": "none", "unconfirmed": "no_reply"}.get(status, status)
    return CashLog(day, revision, status, items, doubt)
