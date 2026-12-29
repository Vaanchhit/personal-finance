"""Ask a question: it answers what it suggests, and never passes off a guess or a gap as a figure."""
import re
from datetime import datetime
from pathlib import Path

import pytest

from app.assistant.engine import answer
from app.models import Person, Reimbursement, Transaction

NOW = datetime(2026, 12, 28, 18, 0)
PAGE = Path(__file__).resolve().parents[2] / "frontend/app/assistant/page.tsx"
EXAMPLES = re.findall(r'^\s+"([^"]+\?)",', PAGE.read_text(), re.M)


def pay(db, user, day, amount, name, **kw):
    t = Transaction(user_id=user.id, source_type="manual", fingerprint=f"{day}{amount}{name}", raw_description=name, counterparty_name=name,
                    transaction_date=datetime(2026, 12, day, 12), amount=amount,
                    **{"direction": "debit", "transaction_type": "purchase", "accounting_treatment": "expense",
                       "counterparty_type": "merchant", **kw})
    db.add(t)
    return t


@pytest.fixture
def money(db, user):
    riya = Person(user_id=user.id, name="Riya Example")
    landlord = Person(user_id=user.id, name="Lee Landlord")
    db.add_all([riya, landlord])
    db.flush()
    friend = {"counterparty_type": "person", "accounting_treatment": "excluded", "category": "Transfers"}
    pay(db, user, 10, 400, "Dosa Place", category="Food", subcategory="Restaurants")
    pay(db, user, 11, 2000, "Riya Example", person_id=riya.id, **{**friend, "transaction_type": "transfer"})
    pay(db, user, 12, 300, "Sam", **{**friend, "transaction_type": "gift"})
    pay(db, user, 13, 500, "Riya Example", person_id=riya.id, **{**friend, "transaction_type": "transfer", "direction": "credit"})
    pay(db, user, 14, 22000, "Lee Landlord", person_id=landlord.id, counterparty_type="person", transaction_type="bill", category="Housing")
    pay(db, user, 15, 64, "Unknown Person", needs_review=True, **{**friend, "transaction_type": "transfer"})
    pay(db, user, 16, 90, "Quirky Lamps", category="Shopping")
    pay(db, user, 18, 1500, "BREWPUB", counterparty_type="person", transaction_type="shared_expense", category="Food")
    db.commit()
    return riya


def ask(db, user, q):
    return answer(db, user.id, q, NOW)


def test_the_page_has_examples():
    assert len(EXAMPLES) >= 5


@pytest.mark.parametrize("q", EXAMPLES)
def test_every_suggested_question_is_understood(db, user, money, q):
    assert ask(db, user, q)["intent"] not in ("unknown", "not_found", "no_records")


@pytest.mark.parametrize("q", ["How much money have I transferred to friends?", "money sent to friends", "friends in december",
                               "money sent to friends in december", "how much did I send to people this month"])
def test_friends(db, user, money, q):
    r = ask(db, user, q)
    assert r["intent"] == "friends"
    assert "₹2,300" in r["answer"] and "Riya Example ₹2,000" in r["answer"] and "₹500" in r["answer"]
    assert "BREWPUB" not in r["answer"]                          # a shared bill paid to a shop
    assert "Landlord" not in r["answer"]                         # rent is a bill, not money to a friend
    assert "1 more payment to people (₹64) is waiting" in r["answer"]     # said, not guessed


def test_a_month_before_the_first_record_is_not_zero(db, user, money):
    r = ask(db, user, "money spent on food in november")
    assert r["intent"] == "no_records" and "₹0" not in r["answer"] and "10 December 2026" in r["answer"]
    assert "records only start on 10 December 2026" in ask(db, user, "food in december")["answer"]


def test_an_unknown_topic_never_gets_the_total(db, user, money):
    r = ask(db, user, "how much did I spend on helicopters this month?")
    assert r["intent"] == "not_found" and "helicopters" in r["answer"] and "₹" not in r["answer"]
    assert "“helicopters”" in ask(db, user, "how much on helicopters did i spend")["answer"]
    assert "₹90" in ask(db, user, "how much did I spend on quirky lamps in december")["answer"]
    assert ask(db, user, "how much did I spend this month")["intent"] == "total_spend"
    assert ask(db, user, "how much have I spent so far in december")["intent"] == "total_spend"


@pytest.mark.parametrize("q,intent", [("petrol this month", "category_spend"), ("food today", "category_spend"),
                                      ("what did I spend last week", "total_spend"), ("food with friends", "category_spend"),
                                      ("how much did I send Riya", "person_flows"), ("what's my current vibe", "unknown")])
def test_everyday_words(db, user, money, q, intent):
    assert ask(db, user, q)["intent"] == intent


def test_who_owes_me(db, user, money):
    assert "settled" in ask(db, user, "who owes me money?")["answer"]
    t = pay(db, user, 17, 900, "Dinner", category="Food")
    db.flush()
    db.add(Reimbursement(user_id=user.id, person_id=money.id, expense_transaction_id=t.id, amount_expected=450, amount_received=0,
                         status="outstanding"))
    db.commit()
    assert "₹450 by Riya Example" in ask(db, user, "who owes me money?")["answer"]


def test_an_empty_ledger_says_so(db, user):
    assert ask(db, user, "food this month")["intent"] == "no_records"
