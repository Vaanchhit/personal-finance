"""Item-level categories, so a ₹1,200 'Shopping' debit can be drilled down
into what was bought. Keyword rules first, then the merchant's default."""
import re

# (category, subcategory): keywords (matched as whole words, case-insensitive)
ITEM_RULES: list[tuple[tuple[str, str], list[str]]] = [
    (("Beauty", "Skincare"), ["serum", "moisturiser", "moisturizer", "sunscreen", "spf", "cleanser", "face wash",
                              "facewash", "toner", "niacinamide", "retinol", "hyaluronic", "face cream", "night cream",
                              "lip balm", "sheet mask", "face mask", "body lotion", "lotion", "exfoliat\\w*"]),
    (("Beauty", "Makeup"), ["lipstick", "lip gloss", "lip liner", "kajal", "kohl", "mascara", "eyeliner", "eyeshadow",
                            "foundation", "concealer", "primer", "compact", "blush", "highlighter", "nail polish",
                            "nail paint", "bb cream", "cc cream", "setting spray"]),
    (("Beauty", "Haircare"), ["shampoo", "conditioner", "hair oil", "hair serum", "hair mask", "hair colour",
                              "hair color", "hair gel"]),
    (("Beauty", "Fragrance"), ["perfume", "eau de parfum", "eau de toilette", "edp", "edt", "deodorant", "deo",
                               "body mist"]),
    (("Personal care", "Hygiene"), ["toothpaste", "toothbrush", "mouthwash", "soap", "bathing bar", "body wash",
                                    "shower gel", "handwash", "hand wash", "sanitizer", "sanitiser", "razor",
                                    "shaving", "sanitary", "pads", "tampon", "diaper\\w*", "wipes"]),
    (("Groceries", "Dairy & eggs"), ["milk", "curd", "dahi", "paneer", "butter", "cheese", "ghee", "yogurt",
                                     "yoghurt", "eggs?", "cream"]),
    (("Groceries", "Fruits & vegetables"), ["banana\\w*", "apple\\w*", "mango\\w*", "orange\\w*", "grapes",
                                            "onion\\w*", "potato\\w*", "tomato\\w*", "spinach", "palak", "carrot\\w*",
                                            "cucumber\\w*", "lemon\\w*", "coriander", "ginger", "garlic", "capsicum",
                                            "fruits?", "vegetables?", "veggies"]),
    (("Groceries", "Staples"), ["atta", "flour", "rice", "basmati", "dal", "lentils?", "sugar", "salt", "oil",
                                "poha", "besan", "rava", "sooji", "masala", "spices?", "pulses"]),
    (("Groceries", "Snacks & beverages"), ["chips", "namkeen", "biscuits?", "cookies", "chocolate\\w*", "juice",
                                           "cola", "soft drink", "coffee", "tea", "noodles", "maggi", "bhujia",
                                           "cereal", "muesli", "oats", "ice cream", "water bottle"]),
    (("Household", "Cleaning"), ["detergent", "dishwash\\w*", "floor cleaner", "toilet cleaner", "cleaner",
                                 "garbage bags?", "tissue\\w*", "napkins?", "scrub\\w*", "mop"]),
    (("Food", "Restaurant dishes"), ["biryani", "naan", "roti", "paneer tikka", "butter masala", "pizza", "burger",
                                     "dosa", "idli", "thali", "momos?", "rolls?", "wrap", "sandwich", "pasta",
                                     "noodles", "gulab jamun", "dessert", "curry", "kebab\\w*", "tikka", "fries"]),
    (("Electronics", "Audio"), ["earphones?", "headphones?", "earbuds", "neckband", "speaker", "soundbar"]),
    (("Electronics", "Accessories"), ["charger", "cable", "power bank", "mouse", "keyboard", "phone case",
                                      "screen guard", "adapter", "usb", "hdmi", "smartwatch", "watch"]),
    (("Clothing", "Apparel"), ["t-?shirt", "shirt", "jeans", "trousers", "kurta", "kurti", "dress", "top", "saree",
                               "jacket", "hoodie", "shorts", "socks", "innerwear", "track pants"]),
    (("Clothing", "Footwear"), ["shoes", "sneakers", "sandals", "slippers", "flip flops", "heels", "boots"]),
    (("Clothing", "Bags & accessories"), ["backpack", "bag", "wallet", "belt", "sunglasses", "cap"]),
    (("Books & stationery", "Stationery"), ["notebook", "pen", "pencil", "diary", "planner", "stationery"]),
    (("Books & stationery", "Books"), ["book", "novel", "paperback", "hardcover"]),
    (("Health", "Medicines & supplements"), ["tablets?", "capsules?", "syrup", "vitamin\\w*", "supplement\\w*",
                                             "protein", "ointment", "paracetamol"]),
    (("Home", "Home & decor"), ["candle\\w*", "table runner", "cushion\\w*", "bedsheet\\w*", "curtain\\w*", "towel\\w*",
                                "mug", "bottle", "lamp", "decor"]),
    (("Entertainment", "Tickets"), ["tickets?"]),
]

MERCHANT_DEFAULTS: dict[str, tuple[str, str]] = {
    "nykaa": ("Beauty", "Other beauty"),
    "swiggy": ("Food", "Restaurant dishes"),
    "zomato": ("Food", "Restaurant dishes"),
    "swiggy instamart": ("Groceries", "Other groceries"),
    "blinkit": ("Groceries", "Other groceries"),
    "zepto": ("Groceries", "Other groceries"),
    "bigbasket": ("Groceries", "Other groceries"),
    "myntra": ("Clothing", "Apparel"),
    "bookmyshow": ("Entertainment", "Tickets"),
}

# restaurant orders: dishes are food even when a word ('butter', 'paneer') looks like a grocery
FOOD_MERCHANTS = {"swiggy", "zomato"}

KNOWN_BRANDS = ["The Derma Co", "Mother Dairy", "Minimalist", "Lakme", "Maybelline", "L'Oreal", "Loreal", "Nivea",
                "Cetaphil", "Neutrogena", "Mamaearth", "Plum", "Dot & Key", "Biotique", "Himalaya", "Dove", "Colgate",
                "Amul", "Britannia", "Tata", "Aashirvaad", "Fortune", "Haldiram's", "Parle", "Nestle", "Lays", "Lay's",
                "boAt", "Apple", "Samsung", "OnePlus", "Xiaomi", "Puma", "Nike", "Adidas", "Roadster", "HRX",
                "Wildcraft", "Levi's", "Classmate", "Dettol", "Surf Excel", "Vim", "Harpic"]

_RULES = [(cat, re.compile(r"\b(?:" + "|".join(words) + r")\b", re.I)) for cat, words in ITEM_RULES]


def categorize(name: str, merchant: str | None = None) -> tuple[str | None, str | None]:
    key = (merchant or "").strip().lower()
    if key in FOOD_MERCHANTS:
        return MERCHANT_DEFAULTS[key]
    for (cat, sub), rx in _RULES:
        if rx.search(name):
            return cat, sub
    return MERCHANT_DEFAULTS.get(key, (None, None))


def brand_of(name: str) -> str | None:
    low = name.lower()
    for b in KNOWN_BRANDS:
        if low.startswith(b.lower() + " ") or low == b.lower():
            return b
    return None


def normalize_name(name: str) -> str:
    """Grouping key for repeat purchases: lower case, no sizes/pack counts."""
    n = name.lower()
    n = re.sub(r"\b\d+(?:\.\d+)?\s*(?:ml|l|ltr|g|gm|gms|kg|pcs|pc|pack|x\s*\d+\w*)\b", " ", n)
    n = re.sub(r"\bpack of \d+\b", " ", n)
    n = re.sub(r"[^a-z0-9 ]+", " ", n)
    return re.sub(r"\s+", " ", n).strip()[:120]
