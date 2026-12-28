"""Shared machinery for order / purchase emails.

Order emails are HTML tables in practice and their layouts change often, so
merchant parsers are thin: a sender list, an order-id pattern and defaults.
The heavy lifting is a tolerant, layout-agnostic extractor that understands
the common ways Indian merchants print a line item:

    2 x Paneer Tikka            ₹560        (qty first)
    Paneer Butter Masala x 1    ₹250        (qty after the name)
    Sunscreen SPF 50  Qty: 1    ₹399        (labelled quantity)
    Amul Milk | 2 | ₹27 | ₹54               (table row: name | qty | unit | total)
    Lakme Sunscreen 100ml                   (stacked over two or three lines)
    Qty: 1
    ₹399.00
Amounts on a line are read as the line total unless two prices are present."""
import hashlib
import html
import re
from dataclasses import dataclass, field
from datetime import datetime

from ..base import EmailMessage

AMT = r"(?:₹|Rs\.?|INR)\s?(-?[\d,]+(?:\.\d{1,2})?)"
_AMT_RE = re.compile(AMT, re.I)
_ONLY_AMT = re.compile(r"^\s*(?:\|\s*)*" + AMT + r"\s*(?:\|\s*)*$", re.I)
_QTY_ONLY = re.compile(r"^\s*(?:qty|quantity)\s*[:.]?\s*(\d{1,3})\s*(?:\|\s*)*(?:" + AMT + r")?\s*$", re.I)

# Lines that are money but not products.
FEE_LINE = re.compile(
    r"^\s*(?:\|\s*)*(?:ticket (?:amount|price|cost)s?|sub ?total|item(?:s)? total|grand total|order total|total|bill total|to pay|net amount|"
    r"delivery|shipping|packaging|packing|platform|handling|convenience|internet handling|booking fee|"
    r"taxes?|gst|cgst|sgst|igst|discount|coupon|offer|promo|savings?|you saved|saved|tip|donation|surge|"
    r"small cart|late night|rain fee|fee|charges?|wallet|cashback|paid (?:via|using|by)|payment|mrp|"
    r"amount|price|refund|balance|rounding|order value|cart value|z?credits?)\b", re.I)
FEE_KIND = re.compile(r"delivery|shipping|packag|packing|platform|handling|convenience|booking|tax|gst|tip|"
                      r"donation|surge|small cart|late night|rain|fee|charge", re.I)
DISCOUNT_KIND = re.compile(r"discount|coupon|offer|promo|sav|cashback|wallet|credit", re.I)
NOT_A_NAME = re.compile(r"^(?:order|invoice|booking|payment|transaction|txn|ref|reference|date|time|seller|sold by|"
                        r"ship|deliver|address|hi |hello|dear|thank|your|track|help|support|item|product|"
                        r"description|qty|quantity|unit price|price|total|amount|rate|summary)\b", re.I)

TOTAL_LABELS = ["grand total", "order total", "total paid", "amount paid", "paid amount", "total amount paid",
                "total payable", "amount payable", "net amount payable", "bill total", "to pay", "total amount",
                "order amount", "final amount", "total"]


@dataclass
class ParsedItem:
    name: str
    quantity: float = 1
    unit_price: float | None = None
    total_price: float | None = None
    brand: str | None = None


@dataclass
class ParsedOrder:
    merchant: str
    order_ref: str
    order_time: datetime
    total: float | None
    items: list[ParsedItem] = field(default_factory=list)
    status: str = "placed"              # placed | delivered | cancelled
    currency: str = "INR"
    parser: str = "generic"
    confidence: float = 0.5
    details: dict = field(default_factory=dict)


def to_amount(text: str) -> float:
    return round(float(text.replace(",", "")), 2)


_BLOCK = re.compile(r"<(style|script|head)\b", re.I)


def _drop_blocks(body: str) -> str:
    """Without <style>, <script> and <head> content. One pass, so an email made
    of thousands of unclosed tags cannot stall the reader."""
    low, out, at, unclosed = body.lower(), [], 0, set()
    for m in _BLOCK.finditer(body):
        tag = m.group(1).lower()
        if m.start() < at or tag in unclosed:
            continue
        end = low.find(f"</{tag}>", m.end())
        if end < 0:
            unclosed.add(tag)
            continue
        out += [body[at:m.start()], " "]
        at = end + len(tag) + 3
    return "".join(out) + body[at:]


def html_to_text(body: str) -> str:
    """Flatten HTML while keeping its structure: rows and blocks become lines,
    table cells are separated by ' | '."""
    if not re.search(r"<(?:html|body|table|div|p|br|td|span)\b", body, re.I):
        text = body
    else:
        text = _drop_blocks(body)
        text = re.sub(r"(?i)<br\s*/?>", "\n", text)
        text = re.sub(r"(?i)</(?:tr|p|div|li|h[1-6]|table|thead|tbody|section)>", "\n", text)
        text = re.sub(r"(?i)</t[dh]>", " | ", text)
        text = re.sub(r"<[^<>]+>", " ", text)
        text = html.unescape(text)
    lines = []
    for raw in text.replace("\r", "").replace("\xa0", " ").split("\n"):
        line = re.sub(r"[ \t]+", " ", raw).strip()
        line = re.sub(r"^(?:\|\s*)+|(?:\s*\|)+$", "", line).strip()
        line = re.sub(r"(?:\s*\|\s*){2,}", " | ", line)
        if line:
            lines.append(line)
    return "\n".join(lines)


def find_total(text: str) -> float | None:
    for label in TOTAL_LABELS:
        guard = r"(?<!item )(?<!items )(?<!sub)(?<!sub )" if label == "total" else ""
        m = re.search(guard + r"\b" + re.escape(label) + r"\b[^₹\n\d]{0,25}?" + AMT, text, re.I)
        if m:
            return abs(to_amount(m.group(1)))
    return None


def find_first(pattern: re.Pattern, text: str) -> str | None:
    m = pattern.search(text)
    return m.group(1).strip() if m else None


def _clean_name(name: str) -> str:
    name = re.sub(r"\s*\|\s*", " ", name)
    name = re.sub(r"^[\-•*·\d.)\s]+(?=[A-Za-z])", "", name) if not re.match(r"^\d+\s*(?:ml|g|kg|l|pcs)\b", name, re.I) else name
    return re.sub(r"\s{2,}", " ", name).strip(" -:|,")


def _plausible_name(name: str) -> bool:
    return (len(re.findall(r"[A-Za-z]", name)) >= 3 and not NOT_A_NAME.match(name) and not FEE_LINE.match(name)
            and len(name) <= 160)


_P_QTY_FIRST = re.compile(r"^(?P<qty>\d{1,3})\s*[x×]\s+(?P<name>.+?)\s*(?:\|\s*)?" + AMT + r"(?:\s*(?:\|\s*)?" + AMT + r")?$", re.I)
_P_QTY_AFTER = re.compile(r"^(?P<name>.+?)\s*[x×]\s*(?P<qty>\d{1,3})\s*(?:\|\s*)?" + AMT + r"(?:\s*(?:\|\s*)?" + AMT + r")?$", re.I)
_P_QTY_LABEL = re.compile(r"^(?P<name>.+?)\s*(?:\|\s*)?(?:qty|quantity)\s*[:.]?\s*(?P<qty>\d{1,3})\s*(?:\|\s*)?" + AMT
                          + r"(?:\s*(?:\|\s*)?" + AMT + r")?$", re.I)
_P_NAME_PRICE = re.compile(r"^(?P<name>[A-Za-z][^₹|]{2,}?)\s*(?:\||\s{1,}|:)\s*" + AMT + r"$", re.I)


def _item(name: str, qty: float, first: str, second: str | None) -> ParsedItem:
    a = to_amount(first)
    if second is not None:          # two prices: unit then line total
        unit, total = a, to_amount(second)
    else:
        total = a
        unit = round(total / qty, 2) if qty else total
    return ParsedItem(_clean_name(name), qty, unit, total)


def _table_row(line: str) -> ParsedItem | None:
    cells = [c.strip() for c in line.split("|") if c.strip()]
    if len(cells) < 2:
        return None
    name = next((c for c in cells if re.search(r"[A-Za-z]{3,}", c) and not _AMT_RE.fullmatch(c)), None)
    if not name or not _plausible_name(name):
        return None
    prices = [to_amount(m.group(1)) for c in cells for m in [_AMT_RE.fullmatch(c)] if m]
    qty_cells = [int(c) for c in cells if re.fullmatch(r"\d{1,3}", c)]
    if not prices:
        return None
    qty = qty_cells[0] if qty_cells else 1
    if len(prices) >= 2:
        unit, total = prices[-2], prices[-1]
    else:
        total = prices[0]
        unit = round(total / qty, 2)
    return ParsedItem(_clean_name(name), qty, unit, total)


def extract_items(text: str, loose: bool = True) -> tuple[list[ParsedItem], dict]:
    """Returns (items, extras). extras holds fees and discounts found on the way."""
    lines = text.split("\n")
    items: list[ParsedItem] = []
    extras: dict = {"fees": {}, "discounts": {}}
    used: set[int] = set()

    for i, line in enumerate(lines):
        if FEE_LINE.match(line):
            m = _AMT_RE.search(line)
            label = re.split(r"[:|₹]", line)[0].strip().lower()[:40]
            if m and FEE_KIND.search(label) and not re.search(r"total", label):
                extras["fees"][label] = abs(to_amount(m.group(1)))
            elif m and DISCOUNT_KIND.search(label):
                extras["discounts"][label] = abs(to_amount(m.group(1)))
            continue
        for pat in (_P_QTY_FIRST, _P_QTY_LABEL, _P_QTY_AFTER):
            m = pat.match(line)
            if m and _plausible_name(_clean_name(m.group("name"))):
                amts = [g for g in m.groups()[2:] if g is not None]   # groups: name/qty, then prices
                items.append(_item(m.group("name"), int(m.group("qty")), amts[0], amts[1] if len(amts) > 1 else None))
                used.add(i)
                break
        else:
            if "|" in line and (row := _table_row(line)):
                items.append(row)
                used.add(i)

    # stacked layouts: a name line followed by "Qty: n" and/or a bare price
    for i, line in enumerate(lines):
        if i in used or _AMT_RE.search(line) or not _plausible_name(line):
            continue
        qty, price, j = None, None, i + 1
        while j < len(lines) and j <= i + 3 and j not in used:
            if q := _QTY_ONLY.match(lines[j]):
                qty = int(q.group(1))
                price = to_amount(q.group(2)) if q.group(2) else price
            elif (p := _ONLY_AMT.match(lines[j])) and price is None:
                price = to_amount(p.group(1))
            else:
                break
            j += 1
            if qty is not None and price is not None:
                break
        if price is not None:
            qty = qty or 1
            items.append(ParsedItem(_clean_name(line), qty, round(price / qty, 2), price))
            used.update(range(i, j))

    if loose and not items:
        for i, line in enumerate(lines):
            m = _P_NAME_PRICE.match(line)
            if m and _plausible_name(_clean_name(m.group("name"))):
                items.append(_item(m.group("name"), 1, m.group(2), None))
    items = [it for it in items if it.total_price is None or it.total_price >= 0]
    return items, extras


def order_status(msg: EmailMessage, text: str) -> str:
    head = f"{msg.subject} {text[:400]}".lower()
    if re.search(r"cancell?ed|refund initiated", head):
        return "cancelled"
    if re.search(r"\bdelivered\b|has been delivered|was delivered", head):
        return "delivered"
    return "placed"


def fallback_ref(merchant: str, total: float | None, when: datetime) -> str:
    return "h-" + hashlib.sha256(f"{merchant}|{total}|{when:%Y-%m-%d %H}".encode()).hexdigest()[:16]


def score(order: ParsedOrder, base: float, expects_items: bool = True) -> float:
    """Confidence rises when items reconcile with the total."""
    conf = base
    if not order.items:
        return round(conf - 0.25 if expects_items else conf, 2)
    item_sum = sum(i.total_price or 0 for i in order.items)
    fees = sum(order.details.get("fees", {}).values())
    discounts = sum(order.details.get("discounts", {}).values())
    if order.total:
        expected = item_sum + fees - discounts
        if abs(expected - order.total) <= max(2.0, 0.02 * order.total) or abs(item_sum - order.total) <= 2.0:
            conf += 0.05
        elif item_sum > order.total * 1.5:
            conf -= 0.2
    return round(min(conf, 0.97), 2)
