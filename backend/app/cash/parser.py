"""Parse free-text cash reports like '₹80 auto, ₹150 lunch and ₹40 chai'."""
import re
from dataclasses import dataclass

ITEM = re.compile(r"(?:₹|rs\.?|inr)?\s*(\d+(?:\.\d{1,2})?)\s*(?:rs|rupees|/-)?\s+(?:for\s+|on\s+)?([a-z][a-z \-']{1,40}?)"
                  r"(?=\s*(?:,|\band\b|&|\+|;|\.|$|(?:₹|rs\.?|inr)?\s*\d))", re.I)
ITEM_REVERSED = re.compile(r"([a-z][a-z \-']{1,40}?)\s*(?:-|:|for)?\s*(?:₹|rs\.?|inr)\s*(\d+(?:\.\d{1,2})?)", re.I)

KEYWORDS = {
    ("Transport", "Auto"): ["auto", "rickshaw", "tuk"],
    ("Transport", "Ride-hailing"): ["cab", "taxi", "uber", "ola", "rapido"],
    ("Transport", "Metro"): ["metro", "bus", "train ticket"],
    ("Transport", "Parking"): ["parking"],
    ("Food", "Cafe"): ["chai", "tea", "coffee", "juice", "snack", "samosa"],
    ("Food", "Restaurants"): ["lunch", "dinner", "breakfast", "meal", "food", "biryani", "dosa", "restaurant"],
    ("Food", "Groceries"): ["vegetables", "veggies", "fruits", "milk", "grocery", "groceries", "sabzi"],
    ("Personal care", "Salon"): ["haircut", "salon", "barber"],
    ("Shopping", "Clothing"): ["clothes", "shirt", "shoes"],
    ("Health", "Pharmacy"): ["medicine", "pharmacy", "chemist"],
    ("Other", "Uncategorised"): ["tip", "donation", "misc"],
}

DONE_WORDS = re.compile(r"^\s*(no|nope|nothing|that's it|thats it|that is it|done|nah|no,? that's all|none|"
                        r"no cash|nothing else|that's all|all done)\b", re.I)


@dataclass
class CashItem:
    description: str
    amount: float
    category: str
    subcategory: str


def categorise(text: str) -> tuple[str, str]:
    t = text.lower()
    for (cat, sub), words in KEYWORDS.items():
        if any(re.search(rf"\b{re.escape(w)}\b", t) for w in words):
            return cat, sub
    return "Other", "Uncategorised"


def parse_items(message: str) -> list[CashItem]:
    items = []
    for amt, desc in ITEM.findall(message):
        desc = re.sub(r"\b(and|for|on)\b", "", desc, flags=re.I).strip(" -'")
        if desc:
            items.append(CashItem(desc.lower(), float(amt), *categorise(desc)))
    if not items:
        for desc, amt in ITEM_REVERSED.findall(message):
            desc = desc.strip(" -'")
            items.append(CashItem(desc.lower(), float(amt), *categorise(desc)))
    return items


def is_done(message: str) -> bool:
    return bool(DONE_WORDS.match(message.strip()))
