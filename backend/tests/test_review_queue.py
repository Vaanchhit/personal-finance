"""One-tap review: suggestions, learning from answers, undo. Names are made up."""
from datetime import datetime, timedelta

import pytest

from app.classification import learn
from app.ingestion.parsers.base import EmailMessage
from app.ingestion.pipeline import ingest_email
from app.models import ClassificationRule, Person, Reimbursement, Transaction
from app.processing.ledger import recheck_if_upgraded

T0 = datetime(2026, 12, 10, 13, 0)


@pytest.fixture
def pay(db, user):
    n = [0]

    def _pay(name, amount, credit=False, days=0):
        n[0] += 1
        when = T0 + timedelta(days=days, minutes=n[0])
        verb, prep = ("credited to", "from") if credit else ("debited from", "to")
        body = (f"Rs.{amount:.2f} has been successfully {verb} your Kotak Bank Account ending 1234 on "
                f"{when:%d-%m-%Y} {prep} {name} under UPI Reference Number (RRN) {900000000000 + n[0]}")
        r = ingest_email(db, user.id, EmailMessage(f"q{n[0]}", "bankalerts@kotak.bank.in", "Alert", body, when))
        db.commit()
        return r["transaction_id"]
    return _pay


def item(client, tid):
    return next((t for t in client.get("/api/review").json() if t["id"] == tid), None)


def ids(client, tid):
    return [o["id"] for o in item(client, tid)["suggest"]["options"]]


def tap(client, tid, option, **kw):
    r = client.post(f"/api/transactions/{tid}/resolve", json={"option": option, **kw})
    assert r.status_code == 200, r.text
    return r.json()


def test_ownly_and_its_company_name_are_food_delivery(client, pay, db):
    for name in ("Ownly", "CTRLX TECHNOLOGIES PRIVATE LIMITED"):
        t = client.get(f"/api/transactions/{pay(name, 190.57)}").json()
        assert (t["counterparty"], t["subcategory"], t["needs_review"]) == ("Ownly", "Food delivery", False)


def test_food_name_asks_only_solo_or_split(client, pay):
    tap(client, pay("DEV MEHTA", 450), "poker")      # an unrelated answer must not add a button
    tid = pay("SHARMA BOMBAY PAV BHAJI", 460)
    s = item(client, tid)["suggest"]
    assert [o["label"] for o in s["options"]] == ["Just me", "Split with others"] and "split" in s["question"]
    t = tap(client, tid, "accept")["transaction"]
    assert (t["category"], t["subcategory"], t["accounting_treatment"]) == ("Food", "Restaurants", "expense")


def test_split_is_equal_and_needs_names(client, pay, db):
    tid = pay("SHARMA BOMBAY PAV BHAJI", 460)
    assert client.post(f"/api/transactions/{tid}/resolve", json={"option": "split"}).status_code == 422
    assert item(client, tid)
    tap(client, tid, "split", split_with=["Riya Kapoor", "riya kapoor ", "Dev Mehta", "Ira"])
    assert [r.amount_expected for r in db.query(Reimbursement)] == [115, 115, 115]


@pytest.mark.parametrize("name", ["ANU .", "BHUVAN SHANKAR RAO"])
def test_small_payment_to_a_stranger_suggests_a_ride_but_never_decides(client, pay, name):
    tid = pay(name, 39)
    assert set(ids(client, tid)[:2]) == {"rapido", "uber"}
    assert "ride" in item(client, tid)["suggest"]["question"] and ".." not in item(client, tid)["review_prompt"]
    t = tap(client, tid, "rapido")["transaction"]
    assert (t["counterparty"], t["category"], t["needs_review"]) == ("Rapido", "Transport", False)


def test_rides_not_suggested_for_large_amounts_or_contacts(client, pay, db, user):
    db.add(Person(user_id=user.id, name="Dev Mehta"))
    db.commit()
    assert not {"rapido", "uber"} & set(ids(client, pay("BHUVAN RAO", 1115)))
    assert not {"rapido", "uber"} & set(ids(client, pay("DEV MEHTA", 60)))


def test_cashback(client, pay):
    tid = pay("GOOGLE INDIA DIGITAL SERVICES PVT LTD", 11, credit=True)
    assert ids(client, tid)[0] == "cashback"
    t = tap(client, tid, "cashback")["transaction"]
    assert (t["category"], t["subcategory"], t["accounting_treatment"]) == ("Income", "Cashback", "income")


def test_poker_nets_out_and_one_answer_only_reorders(client, pay):
    tap(client, pay("DEV MEHTA", 795), "poker")
    second = pay("DEV MEHTA", 1115)
    s = item(client, second)["suggest"]
    assert s["options"][0]["id"] == "poker" and s["highlight"] and "Last time" in s["question"]
    win = tap(client, pay("DEV MEHTA", 500, credit=True), "poker_win")["transaction"]
    assert (win["subcategory"], win["accounting_treatment"]) == ("Poker", "expense_reduction")


def test_person_needs_five_identical_answers(client, pay, db):
    for i in range(learn.MIN_ANSWERS_PERSON):
        tid = pay("DEV MEHTA", 800 + i, days=i)
        assert item(client, tid), f"filled in after only {i} answers"
        tap(client, tid, "poker")
    t = client.get(f"/api/transactions/{pay('DEV MEHTA', 900, days=9)}").json()
    assert (t["classification_source"], t["subcategory"], t["needs_review"]) == ("learned", "Poker", False)
    assert item(client, pay("DEV MEHTA", 9000, days=9)), "unusual amount must be asked"
    assert item(client, pay("DEV MEHTA", 800, credit=True, days=9)), "money in must be asked"
    assert db.query(ClassificationRule).count() == 0


def test_mixed_answers_are_never_automatic(client, pay):
    for i in range(6):
        tap(client, pay("DEV MEHTA", 800, days=i), "poker" if i else "food")
    assert item(client, pay("DEV MEHTA", 800, days=7))


def test_loans_splits_and_single_names_are_always_asked(client, pay):
    for i in range(6):
        tap(client, pay("DEV MEHTA", 800, days=i), "lent")
        tap(client, pay("ANU .", 40, days=i), "rapido")
    assert item(client, pay("DEV MEHTA", 800, days=7)) and item(client, pay("ANU .", 40, days=7))


def test_business_needs_three_and_clears_waiting_ones(client, pay):
    waiting = [pay("ZEBRA RETAIL STORES", 300, days=i) for i in range(5)]
    assert tap(client, waiting[0], "shopping")["also_resolved"] == 0
    assert tap(client, waiting[1], "shopping")["also_resolved"] == 0
    assert tap(client, waiting[2], "shopping")["also_resolved"] == 2
    assert client.get("/api/review").json() == []
    # undo one: only two answers are left, so the copied ones are asked again
    assert client.post(f"/api/transactions/{waiting[2]}/reopen").status_code == 200
    assert {t["id"] for t in client.get("/api/review").json()} == set(waiting[2:])


def test_undo_removes_the_split(client, pay, db):
    tid = pay("SHARMA BOMBAY PAV BHAJI", 460)
    tap(client, tid, "split", split_with=["Ira"])
    assert client.post(f"/api/transactions/{tid}/reopen").status_code == 200
    assert db.query(Reimbursement).count() == 0 and item(client, tid)["category"] == "Food"
    assert client.post(f"/api/transactions/{tid}/reopen").status_code == 409


def test_paid_back_settles_the_one_matching_share_and_undo_reverses_it(client, pay, db, user):
    db.add(Person(user_id=user.id, name="Dev Mehta"))
    db.commit()
    tap(client, pay("SHARMA BOMBAY PAV BHAJI", 460), "split", split_with=["Dev Mehta"])
    back = pay("DEV MEHTA", 230, credit=True, days=1)
    assert ids(client, back)[0] == "paid_back"
    tap(client, back, "paid_back")
    r = db.query(Reimbursement).one()
    db.refresh(r)
    assert (r.status, r.amount_received) == ("settled", 230)
    client.post(f"/api/transactions/{back}/reopen")
    db.refresh(r)
    assert (r.status, r.amount_received) == ("outstanding", 0)


def test_custom_answer_becomes_a_button_next_time(client, pay):
    tid = pay("ZEBRA RETAIL STORES", 300)
    client.patch(f"/api/transactions/{tid}", json={"transaction_type": "purchase", "category": "Education",
                                                  "subcategory": "Books"})
    nxt = pay("ZEBRA RETAIL STORES", 320, days=1)
    first = item(client, nxt)["suggest"]["options"][0]
    assert first["label"] == "Books"
    assert tap(client, nxt, first["id"])["transaction"]["subcategory"] == "Books"


def test_bad_options_are_refused(client, pay):
    tid = pay("DEV MEHTA", 50)
    for bad in ("cashback", "nope", "like:nope", f"like:{tid}", "accept"):
        assert client.post(f"/api/transactions/{tid}/resolve", json={"option": bad}).status_code == 422, bad


def test_upgrade_rechecks_waiting_items_once_and_keeps_answers(client, pay, db, user):
    old, mine = pay("Ownly", 190), pay("DEV MEHTA", 700)
    tap(client, mine, "poker")
    t = db.query(Transaction).filter_by(counterparty_name="Ownly").one()
    t.needs_review, t.category, t.merchant_id, t.classification_source = True, None, None, "none"
    db.commit()
    assert client.post("/api/review/recheck").json() == {"cleared": 1}
    assert client.post("/api/review/recheck").json() == {"cleared": 0} and recheck_if_upgraded(db, user.id) == 0
    assert client.get(f"/api/transactions/{mine}").json()["subcategory"] == "Poker"
    assert not client.get(f"/api/transactions/{old}").json()["needs_review"]


def test_npci_credit_is_cashback_but_a_person_called_bhim_is_not(client, pay):
    t = client.get(f"/api/transactions/{pay('NPCI BHIM', 5, credit=True)}").json()
    assert (t["subcategory"], t["accounting_treatment"], t["needs_review"]) == ("Cashback", "income", False)
    assert "cashback" not in ids(client, pay("BHIM RAO", 5, credit=True))
    assert ids(client, pay("NPCI BHIM", 5000, credit=True)), "a large credit must be asked"


def test_one_rupee_to_a_company_is_a_trial(client, pay):
    t = client.get(f"/api/transactions/{pay('RZPX Private Limited', 1)}").json()
    assert (t["category"], t["subcategory"], t["needs_review"]) == ("Subscriptions", "Trials", False)
    # a known shop keeps its own category; a normal amount and a person are still asked
    assert client.get(f"/api/transactions/{pay('SWIGGY', 1)}").json()["subcategory"] == "Food delivery"
    assert "trial" not in ids(client, pay("RZPX Private Limited", 300))
    person = pay("DEV MEHTA", 1)
    assert ids(client, person)[0] == "trial" and not {"rapido", "uber"} & set(ids(client, person))
    assert tap(client, person, "trial")["transaction"]["subcategory"] == "Trials"
