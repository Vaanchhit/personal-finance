"""Category taxonomy and the global merchant master. Users extend it with
their own merchants and rules; these are only starting points."""

import re

CATEGORIES: dict[str, list[str]] = {
    "Food": ["Food delivery", "Restaurants", "Groceries", "Cafe"],
    "Transport": ["Ride-hailing", "Auto", "Metro", "Fuel", "Parking"],
    "Shopping": ["Online shopping", "Clothing", "Electronics"],
    "Bills & Utilities": ["Mobile", "Internet", "Electricity", "Gas"],
    "Subscriptions": ["Streaming", "Music", "Software", "Cloud storage", "Trials"],
    "Housing": ["Rent", "Maintenance", "Househelp", "Household"],
    "Health": ["Pharmacy", "Doctor", "Fitness"],
    "Entertainment": ["Movies", "Events", "Poker"],
    "Travel": ["Trains", "Flights", "Buses", "Hotels"],
    "Personal care": ["Salon", "Beauty"],
    "Education": ["Courses", "Books"],
    "Transfers": ["Own account", "Card bill", "Cash withdrawal", "Cash deposit", "Flat", "People"],
    "Investments": ["Mutual funds", "Stocks"],
    "Income": ["Salary", "Interest", "Cashback", "Gifts", "Other income"],
    "Other": ["Uncategorised"],
}

# Categories that represent committed (fixed) rather than discretionary spend.
FIXED_CATEGORIES = {"Housing", "Bills & Utilities", "Subscriptions"}

# (name, category, subcategory, patterns, transaction_type, accounting_treatment, is_subscription)
MERCHANTS: list[tuple] = [
    ("Zomato", "Food", "Food delivery", ["zomato"], "purchase", "expense", False),
    ("Swiggy Instamart", "Food", "Groceries", ["instamart"], "purchase", "expense", False),
    ("Swiggy", "Food", "Food delivery", ["swiggy", "bundl technologies"], "purchase", "expense", False),
    # Ctrlx Technologies is the Rapido subsidiary that runs Ownly: bank alerts show either name
    ("Ownly", "Food", "Food delivery", ["ownly", "ctrlx"], "purchase", "expense", False),
    ("Blinkit", "Food", "Groceries", ["blinkit", "grofers"], "purchase", "expense", False),
    ("Zepto", "Food", "Groceries", ["zepto", "kiranakart"], "purchase", "expense", False),
    ("BigBasket", "Food", "Groceries", ["bigbasket", "supermarket grocery"], "purchase", "expense", False),
    ("Starbucks", "Food", "Cafe", ["starbucks", "tata starbucks"], "purchase", "expense", False),
    ("Uber", "Transport", "Ride-hailing", ["uber"], "purchase", "expense", False),
    ("Rapido", "Transport", "Ride-hailing", ["rapido", "roppen"], "purchase", "expense", False),
    ("Ola", "Transport", "Ride-hailing", ["olacabs", "ani technologies"], "purchase", "expense", False),
    ("Metro", "Transport", "Metro", ["bmrcl", "dmrc", "metro rail", "namma metro"], "purchase", "expense", False),
    ("Indian Oil", "Transport", "Fuel", ["indian oil", "iocl", "hpcl", "bharat petroleum", "bpcl"], "purchase", "expense", False),
    ("Amazon", "Shopping", "Online shopping", ["amazon"], "purchase", "expense", False),
    ("Flipkart", "Shopping", "Online shopping", ["flipkart"], "purchase", "expense", False),
    ("Myntra", "Shopping", "Clothing", ["myntra"], "purchase", "expense", False),
    ("Nykaa", "Personal care", "Beauty", ["nykaa"], "purchase", "expense", False),
    ("Netflix", "Subscriptions", "Streaming", ["netflix"], "subscription", "expense", True),
    ("Spotify", "Subscriptions", "Music", ["spotify"], "subscription", "expense", True),
    ("YouTube Premium", "Subscriptions", "Streaming", ["youtube", "google youtube"], "subscription", "expense", True),
    ("JioHotstar", "Subscriptions", "Streaming", ["hotstar", "jiohotstar", "novi digital"], "subscription", "expense", True),
    ("Google One", "Subscriptions", "Cloud storage", ["google one", "google storage"], "subscription", "expense", True),
    ("iCloud", "Subscriptions", "Cloud storage", ["apple.com/bill", "apple services", "icloud"], "subscription", "expense", True),
    ("ChatGPT", "Subscriptions", "Software", ["openai", "chatgpt"], "subscription", "expense", True),
    ("Claude", "Subscriptions", "Software", ["anthropic", "claude.ai"], "subscription", "expense", True),
    ("Notion", "Subscriptions", "Software", ["notion"], "subscription", "expense", True),
    ("Airtel", "Bills & Utilities", "Mobile", ["airtel"], "bill", "expense", True),
    ("Jio", "Bills & Utilities", "Mobile", ["jio", "reliance jio"], "bill", "expense", True),
    ("ACT Fibernet", "Bills & Utilities", "Internet", ["act fibernet", "atria convergence"], "bill", "expense", True),
    ("BESCOM", "Bills & Utilities", "Electricity", ["bescom", "tata power", "adani electricity", "msedcl"], "bill", "expense", False),
    ("Apollo Pharmacy", "Health", "Pharmacy", ["apollo pharmacy", "apollopharmacy", "apollo 247"], "purchase", "expense", False),
    ("Cult.fit", "Health", "Fitness", ["cult.fit", "curefit", "cultfit"], "subscription", "expense", True),
    ("BookMyShow", "Entertainment", "Movies", ["bookmyshow", "bigtree"], "purchase", "expense", False),
    ("PVR INOX", "Entertainment", "Movies", ["pvr", "inox"], "purchase", "expense", False),
    ("IRCTC", "Travel", "Trains", ["irctc"], "purchase", "expense", False),
    ("AbhiBus", "Travel", "Buses", ["abhibus"], "purchase", "expense", False),
    ("redBus", "Travel", "Buses", ["redbus"], "purchase", "expense", False),
    ("MakeMyTrip", "Travel", "Flights", ["makemytrip", "goibibo"], "purchase", "expense", False),
    ("Zerodha", "Investments", "Stocks", ["zerodha"], "investment", "asset_movement", False),
    ("Groww", "Investments", "Mutual funds", ["groww", "nextbillion"], "investment", "asset_movement", False),
    ("Mutual fund SIP", "Investments", "Mutual funds", ["iccl", "bse star", "nse clearing", "mutual fund", " sip "], "investment", "asset_movement", False),
    ("CRED", "Transfers", "Card bill", ["cred.club", "cred club", "dreamplug"], "card_bill_payment", "liability_movement", False),
    ("Credit card bill", "Transfers", "Card bill", ["credit card payment", "cc payment", "billdesk card", "card bill"], "card_bill_payment", "liability_movement", False),
]

# UPI handles that belong to individuals' apps (P2P) rather than merchants.
PERSONAL_VPA_HANDLES = ("@okaxis", "@okhdfcbank", "@okicici", "@oksbi", "@ybl", "@ibl", "@axl",
                        "@paytm", "@upi", "@apl", "@yapl", "@naviaxis", "@pthdfc", "@ptsbi", "@ptyes")

# Said by the bank text itself. A bank transfer (NEFT) alone is not salary: family can send one too.
SALARY_HINT = re.compile(r"\b(?:salary|sal cr|payroll)\b", re.I)


def shop_in(pattern: str, text: str, own: bool = False, joined: bool = False) -> bool:
    """Is this shop named in the text? Matches whole words, so 'uber' is not
    found in 'Huberts'. Longer names and names run together in a UPI ID
    ('zeptonow') may go on, and so may text you typed for your own shop."""
    p = pattern.lower().strip()
    more = own or len(p) >= 6 or (joined and len(p) >= 4)
    return bool(p) and re.search(r"(?<![a-z0-9])" + re.escape(p) + ("" if more else r"(?![a-z])"),
                                 text.lower()) is not None

# Words in a payee's name that say what the business sells, for the thousands of
# local shops no merchant list covers. Whole words only.
# (category, subcategory, words)
NAME_KEYWORDS: list[tuple[str, str, set[str]]] = [
    ("Health", "Pharmacy", {"pharmacy", "pharma", "chemist", "chemists", "medicos", "medicals", "medical"}),
    ("Transport", "Fuel", {"petroleum", "petrol", "fuels", "filling"}),
    ("Personal care", "Salon", {"salon", "barber", "hairdresser", "parlour"}),
    ("Food", "Groceries", {"kirana", "provision", "provisions", "supermarket", "supermart", "dairy", "grocery",
                           "groceries", "vegetables", "fruits"}),
    ("Food", "Cafe", {"cafe", "coffee", "chai", "tea", "bakery", "bakers"}),
    ("Food", "Restaurants", {"restaurant", "dhaba", "pav", "bhaji", "biryani", "dosa", "idli", "vada", "momo", "momos",
                             "pizza", "burger", "burgers", "shawarma", "tandoor", "tandoori", "thali", "paratha",
                             "parathas", "samosa", "chaat", "kebab", "kebabs", "kabab", "rolls", "noodles", "sweets",
                             "mithai", "bhojanalaya", "eatery", "canteen", "tiffin", "tiffins", "snacks", "juice",
                             "juices", "lassi", "kulfi", "icecream", "misal", "poha", "foods", "kitchen", "diner",
                             "caterers", "udupi", "bhavan"}),
]
ALL_KEYWORDS = {w for _, _, words in NAME_KEYWORDS for w in words}
