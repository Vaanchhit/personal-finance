"""Demo data: five months of synthetic bank alerts, receipts and mandate
notices, pushed through the real ingestion pipeline (so the parsers,
deduplication, matching and classification are all exercised), followed by
a few corrections made through the API the way a user would.

    cd backend && python -m scripts.seed_demo   # resets finance.db; your real ledger is untouched
All names, VPAs and amounts are fictional."""
import os
import random
from datetime import datetime, timedelta

from fastapi.testclient import TestClient

# The demo always goes to its own SQLite file, never to your real ledger in .env.
DB_FILE = "finance.db"
os.environ["DATABASE_URL"] = f"sqlite:///./{DB_FILE}"
# …and never talks to the outside world, whatever backend/.env contains.
os.environ.update({"AUTH_MODE": "dev", "LLM_PROVIDER": "none", "TWILIO_ACCOUNT_SID": "", "TWILIO_AUTH_TOKEN": "",
                   "WHATSAPP_TOKEN": "", "GOOGLE_CLIENT_ID": ""})
if os.path.exists(DB_FILE):
    os.remove(DB_FILE)

from app.db import SessionLocal  # noqa: E402
from app.ingestion.parsers.base import EmailMessage  # noqa: E402
from app.ingestion.pipeline import ingest_email  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Account, ClassificationRule, Person, PersonIdentifier, Transaction, User  # noqa: E402

rnd = random.Random(42)
TODAY = datetime.now().replace(second=0, microsecond=0)
START = (TODAY.replace(day=1) - timedelta(days=130)).replace(day=1)
emails: list[EmailMessage] = []
_n = 0


def mail(sender, subject, body, when):
    global _n
    _n += 1
    if when <= TODAY:
        emails.append(EmailMessage(f"demo-{_n:05d}", sender, subject, body, when))


def ref():
    return str(rnd.randint(400000000000, 499999999999))


def d(dt):
    return dt.strftime("%d-%m-%y")


def at(day: datetime, hour: int, minute: int | None = None):
    return day.replace(hour=hour, minute=rnd.randint(0, 59) if minute is None else minute)


HDFC, ICICI, SBI = "alerts@hdfcbank.net", "customercare@icicibank.com", "cbssbi.cas@alerts.sbi.co.in"


def hdfc_upi_debit(amount, vpa, name, when):
    mail(HDFC, "You have done a UPI txn. Check details!",
         f"Dear Customer, Rs.{amount:.2f} has been debited from account **4821 to VPA {vpa} {name} on {d(when)}. "
         f"Your UPI transaction reference number is {ref()}. If you did not authorize this transaction, "
         f"please report it immediately.", when)


def hdfc_upi_credit(amount, vpa, name, when):
    mail(HDFC, "You have received money via UPI",
         f"Dear Customer, Rs.{amount:.2f} is successfully credited to your account **4821 by VPA {vpa} {name} on "
         f"{d(when)}. Your UPI transaction reference number is {ref()}. Thank you for banking with us.", when)


def hdfc_card(amount, merchant, when):
    mail(HDFC, "Alert : Update on your HDFC Bank Credit Card",
         f"Dear Card Member, Thank you for using your HDFC Bank Credit Card ending 5678 for Rs {amount:.2f} at "
         f"{merchant} on {when:%d-%m-%Y %H:%M:%S}. Authorization code:- {rnd.randint(100000, 999999)}", when)


def icici_debit(amount, payee, when):
    mail(ICICI, "Transaction alert for your ICICI Bank account",
         f"Dear Customer, ICICI Bank Acct XX937 debited for Rs {amount:.2f} on {when:%d-%b-%y}; {payee} credited. "
         f"UPI:{ref()}. Call 18002662 for dispute. SMS BLOCK 937 to 9215676766.", when)


# --------------------------------------------------------------------------- generate
month_starts = []
m = START
while m <= TODAY:
    month_starts.append(m)
    m = (m + timedelta(days=32)).replace(day=1)

for i, ms in enumerate(month_starts):
    last_month = i == len(month_starts) - 1
    # income
    mail(HDFC, "Account credited", f"Dear Customer, Rs. 95000.00 has been credited to your account **4821 by NEFT "
         f"from ACME TECHNOLOGIES PVT LTD SALARY {ms:%b %Y} on {d(ms)}. Ref: N{rnd.randint(10**9, 10**10)}",
         at(ms, 9))
    # fixed costs
    hdfc_upi_debit(22000, "rameshkumar.rent@oksbi", "RAMESH KUMAR", at(ms + timedelta(days=1), 10))
    hdfc_upi_debit(1000 + rnd.randint(0, 300), "bescom.billpay@hdfcbank", "BESCOM", at(ms + timedelta(days=6), 19))
    hdfc_upi_debit(599, "airtel.autopay@icici", "AIRTEL PAYMENTS", at(ms + timedelta(days=11), 8, 5))
    hdfc_card(649, "NETFLIX.COM", at(ms + timedelta(days=4), 6, 12))
    hdfc_card(119 if i < 3 else 139, "SPOTIFY INDIA", at(ms + timedelta(days=17), 6, 30))
    hdfc_card(149, "GOOGLE YOUTUBE PREMIUM", at(ms + timedelta(days=21), 7, 2))
    hdfc_card(1950, "OPENAI CHATGPT SUBSCR", at(ms + timedelta(days=8), 11, 0))
    # investments, card bill, own transfer, cash
    hdfc_upi_debit(5000, "iccl.groww@validicici", "ICCL MUTUAL FUND SIP", at(ms + timedelta(days=4), 10, 0))
    hdfc_upi_debit(14000 + rnd.randint(0, 6000), "cred.club@axisb", "CRED CLUB", at(ms + timedelta(days=14), 21))
    hdfc_upi_debit(10000, "me.savings@okicici", "SELF", at(ms + timedelta(days=2), 12))
    mail(SBI, "Cash withdrawal", f"Rs. 2000 withdrawn at SBI ATM KORAMANGALA from A/cX3311 on "
         f"{(ms + timedelta(days=9)):%d%b%y}. Avl Bal Rs 41,200. -SBI", at(ms + timedelta(days=9), 18))

    # variable spend through the month (heavier in week 1 and at weekends, Dec food delivery up)
    days_in = ((ms + timedelta(days=32)).replace(day=1) - ms).days
    for day in range(days_in):
        dt = ms + timedelta(days=day)
        weekend = dt.weekday() >= 5
        first_week = day < 7
        food_p = (0.55 if weekend else 0.3) * (1.35 if last_month else 1.0) * (1.25 if first_week else 1.0)
        if rnd.random() < food_p:
            name, vpa = rnd.choice([("ZOMATO LIMITED", "zomato.order@hdfcbank"), ("SWIGGY", "swiggy.stores@icici")])
            hdfc_upi_debit(rnd.randint(260, 720), vpa, name, at(dt, rnd.choice([13, 20, 21])))
        if rnd.random() < (0.22 if first_week else 0.12):
            icici_debit(rnd.randint(180, 900), rnd.choice(["BLINKIT", "ZEPTO MARKETPLACE"]), at(dt, 18))
        if rnd.random() < 0.18:
            hdfc_upi_debit(rnd.randint(120, 380), "tatastarbucks@hdfcbank", "TATA STARBUCKS", at(dt, 16))
        # rides: Rapido captain is paid to a personal VPA; the receipt says what it was
        if dt.weekday() < 5 and rnd.random() < (0.55 if i >= len(month_starts) - 2 else 0.4):
            fare = rnd.randint(38, 140)
            when = at(dt, 9, rnd.randint(0, 40))
            hdfc_upi_debit(fare + rnd.choice([0, 2, 3]), f"captain{rnd.randint(1000, 9999)}@ybl",
                           rnd.choice(["SURESH B", "MANJUNATH K", "IMRAN P", "RAVI T"]), when + timedelta(minutes=2))
            mail("shoutout@rapido.bike", f"Your Rapido ride on {when:%d %b}",
                 f"Thanks for riding with Rapido! Pickup: HSR Layout Drop: Koramangala 5th Block "
                 f"Total Amount ₹{fare}.00 Paid via UPI", when + timedelta(minutes=rnd.randint(1, 8)))
        if rnd.random() < 0.08:
            hdfc_card(rnd.randint(220, 640), "UBER INDIA SYSTEMS", at(dt, 23))
        if rnd.random() < 0.06:
            hdfc_card(rnd.randint(400, 3200), rnd.choice(["AMAZON PAY INDIA", "FLIPKART INTERNET"]), at(dt, 15))

    if i == len(month_starts) - 3:   # a refund
        hdfc_card(2499, "MYNTRA DESIGNS", at(ms + timedelta(days=12), 20))
        mail(HDFC, "Refund credited", f"Dear Card Member, Rs. 2499.00 refund from MYNTRA DESIGNS has been credited to "
             f"your HDFC Bank Credit Card ending 5678 on {d(ms + timedelta(days=19))}.", at(ms + timedelta(days=19), 11))
    if i == len(month_starts) - 3:   # a loan to Priya, repaid next month
        hdfc_upi_debit(3000, "priya.n@okaxis", "PRIYA NAIR", at(ms + timedelta(days=20), 21))
        hdfc_upi_credit(3000, "priya.n@okaxis", "PRIYA NAIR", at(ms + timedelta(days=38), 10))

# a shared dinner this month, with Rahul paying back his share; then another payment to Rahul
dinner = at(TODAY.replace(day=6), 22, 15)
hdfc_card(1500, "TOIT BREWPUB", dinner)
hdfc_upi_credit(500, "rahul.sharma@okaxis", "RAHUL SHARMA", dinner + timedelta(days=1, hours=-10))
hdfc_upi_debit(500, "rahul.sharma@okaxis", "RAHUL SHARMA", at(TODAY - timedelta(days=1), 20))
# an alert format the system doesn't know yet → review queue
mail("alerts@kotak.com", "Transaction alert", "Your Kotak Bank a/c XX7712 is debited for Rs.860.00 towards "
     "MEDPLUS PHARMACY on 10-12-2026. UPI Ref 498812345671.", at(TODAY.replace(day=10), 17))
# a duplicate alert (re-sent) and an OTP mail that must be ignored
emails.append(EmailMessage("demo-dup", emails[5].sender, emails[5].subject, emails[5].body, emails[5].received_at))
mail(HDFC, "OTP for transaction", "Your OTP for transaction of Rs 1,299 is 482913. Do not share it with anyone.",
     TODAY - timedelta(days=2))
# mandates: one corroborating Netflix, one with no payments yet
mail(HDFC, "UPI AutoPay mandate created", "Your UPI-AutoPay mandate has been successfully created towards Netflix "
     "for maximum amount Rs 649.00, frequency monthly. UMRN: HDFC7A1B2C3D4E5F6", START + timedelta(days=3))
mail(HDFC, "UPI AutoPay mandate created", "Your UPI-AutoPay mandate has been successfully created towards JioHotstar "
     "for maximum amount Rs 299.00, frequency monthly. UMRN: HDFC9Z8Y7X6W5V4U3", TODAY - timedelta(days=20))

emails.sort(key=lambda e: e.received_at)

# --------------------------------------------------------------------------- ingest
with TestClient(app) as client:
    with SessionLocal() as db:
        user = User(display_name="Demo user")
        db.add(user)
        db.flush()
        db.add_all([
            Account(user_id=user.id, name="HDFC Savings ••4821", institution="hdfc", account_type="savings",
                    mask="4821", identifiers=["me@okhdfcbank"]),
            Account(user_id=user.id, name="ICICI Savings ••937", institution="icici", account_type="savings",
                    mask="937", identifiers=["me.savings@okicici"]),
            Account(user_id=user.id, name="HDFC Credit Card ••5678", institution="hdfc", account_type="credit_card",
                    mask="5678", identifiers=[]),
            Account(user_id=user.id, name="SBI Savings ••3311", institution="sbi", account_type="savings",
                    mask="3311", identifiers=[]),
        ])
        rahul = Person(user_id=user.id, name="Rahul Sharma")
        landlord = Person(user_id=user.id, name="Ramesh Kumar", notes="Landlord")
        db.add_all([rahul, landlord])
        db.flush()
        db.add_all([PersonIdentifier(user_id=user.id, person_id=rahul.id, kind="upi", value="rahul.sharma@okaxis"),
                    PersonIdentifier(user_id=user.id, person_id=landlord.id, kind="upi", value="rameshkumar.rent@oksbi")])
        # rent goes to a person, but it's always rent: a user rule says so
        db.add(ClassificationRule(user_id=user.id, match_field="counterparty_identifier",
                                  match_value="rameshkumar.rent@oksbi", set_category="Housing", set_subcategory="Rent",
                                  set_transaction_type="bill", set_accounting_treatment="expense",
                                  set_person_id=landlord.id))
        db.commit()
        stats: dict[str, int] = {}
        for e in emails:
            r = ingest_email(db, user.id, e)
            stats[r["status"]] = stats.get(r["status"], 0) + 1
        print("ingested:", stats)

        def find(**kw):
            q = db.query(Transaction).filter_by(user_id=user.id, **kw)
            return q.order_by(Transaction.transaction_date).all()

        dinner_txn = [t for t in find(direction="debit") if "TOIT" in t.raw_description][0]
        rahul_back = [t for t in find(direction="credit") if t.counterparty_identifier == "rahul.sharma@okaxis"][0]
        priya = [t for t in find() if t.counterparty_identifier == "priya.n@okaxis"]

    # corrections, through the API like the UI would
    client.patch(f"/api/transactions/{dinner_txn.id}", json={
        "category": "Food", "subcategory": "Restaurants", "transaction_type": "purchase",
        "shared_with": [{"name": "Rahul Sharma", "amount": 500}], "create_rule": True})
    client.patch(f"/api/transactions/{rahul_back.id}", json={
        "transaction_type": "reimbursement", "expense_transaction_id": str(dinner_txn.id)})
    client.patch(f"/api/transactions/{priya[0].id}", json={"new_person_name": "Priya Nair", "transaction_type": "loan"})
    client.patch(f"/api/transactions/{priya[1].id}", json={"new_person_name": "Priya Nair",
                                                           "transaction_type": "loan_repayment"})
    print("jobs:", client.post("/api/jobs/run").json())
    # cash: a WhatsApp check-in conversation and one dashboard entry
    client.post("/api/cash/reminders/send")
    for text in ["₹80 auto, ₹150 lunch and ₹40 chai", "No, that's it."]:
        print("cash bot:", client.post("/api/cash/chat", json={"text": text}).json()["reply"].replace("\n", " | "))
    client.post("/api/cash", json={"text": "₹60 parking"})
    ov = client.get("/api/overview").json()
    print("overview totals:", ov["totals"], "review queue:", ov["review_count"])
