"""The shared flat, cash moves and the check button."""
from datetime import datetime, timedelta

import pytest

from app import flat
from app.assistant import checkup
from app.assistant.engine import answer
from app.cash import wallet
from app.classification import suggest
from app.clock import now_local
from app.ingestion.parsers.base import ParsedTransaction
from app.intelligence.analytics import month_bounds
from app.llm import providers
from app.models import Transaction
from app.processing.ledger import ingest_parsed

NOW = now_local().replace(microsecond=0)
MONTH = NOW.strftime("%Y-%m")


def bank(db, user, amount, name, direction="debit", when=NOW, hints=(), method="upi", text=None, ref=None):
    db.expire_all()         # the app answered in its own session
    p = ParsedTransaction("hdfc", amount, direction, when, text or f"Rs {amount} {direction} {name}", "4821",
                          ref or f"{name}{amount}{direction}{when}", name, name, method, hints=list(hints))
    t, _ = ingest_parsed(db, user.id, p)
    db.commit()
    return t


@pytest.fixture
def home(client, db, user):
    r = client.put("/api/flat", json={"members": ["Asha Rao", "Bina Shah", "Chetan Lal"],
                                      "always": [{"name": "Gopal Das", "kind": "househelp"}]})
    assert r.status_code == 200, r.text
    return {m["name"].split()[0]: m["id"] for m in r.json()["members"]}


def totals(client):
    return client.get(f"/api/overview?month={MONTH}").json()["totals"]


def owes(client):
    return {p["name"].split()[0]: p["owes_you"] for p in client.get("/api/flat").json()["people"]}


def test_one_tap_leaves_only_your_share(client, db, user, home):
    t = bank(db, user, 400, "Zorblat Corner")
    item = next(x for x in client.get("/api/review").json() if x["id"] == str(t.id))
    assert "flat" in [o["id"] for o in item["suggest"]["options"]]
    assert client.post(f"/api/transactions/{t.id}/resolve", json={"option": "flat"}).status_code == 200
    assert totals(client)["net_expenditure"] == 100 and totals(client)["gross_expenditure"] == 400
    assert owes(client) == {"Asha": 100, "Bina": 100, "Chetan": 100}
    listed = client.get("/api/transactions").json()
    assert listed["total"] == 1                     # the flatmates' part is not a payment of its own
    assert client.get(f"/api/transactions/{t.id}").json()["flat"] == {"your_share": 100, "ways": 4}
    client.post(f"/api/transactions/{t.id}/reopen")
    assert owes(client) == {"Asha": 0, "Bina": 0, "Chetan": 0} and totals(client)["net_expenditure"] == 0


def test_no_flat_buttons_until_there_is_a_flat(client, db, user):
    t = bank(db, user, 400, "Zorblat Corner")
    s = client.get("/api/review").json()[0]["suggest"]
    assert not {o["id"] for o in s["options"] + s["more"]} & suggest.FLAT_KEYS
    assert client.post(f"/api/transactions/{t.id}/resolve", json={"option": "flat"}).status_code == 422


def test_househelp_is_split_by_itself_but_only_for_that_exact_name(client, db, user, home):
    t = bank(db, user, 2000, "GOPAL DAS")
    assert (t.needs_review, t.subcategory, t.transaction_type) == (False, "Househelp", "flat_expense")
    assert owes(client)["Asha"] == 500
    other = bank(db, user, 2000, "GOPAL DAS SHARMA")
    assert other.needs_review and other.transaction_type != "flat_expense"
    client.post("/api/cash", json={"text": "300 gopal das"})
    assert owes(client)["Asha"] == 575


def test_marking_househelp_answers_payments_already_waiting(client, db, user):
    t = bank(db, user, 2000, "GOPAL DAS")
    assert t.needs_review
    r = client.put("/api/flat", json={"members": ["Asha Rao"], "always": [{"name": "Gopal Das"}]}).json()
    assert r["cleared"] == 1 and r["people"][0]["owes_you"] == 1000


def test_what_flatmates_pay_is_owed_and_counts_as_your_spending(client, db, user, home):
    r = client.post("/api/flat/items", json={"amount": 800, "paid_by": home["Asha"], "kind": "groceries"})
    assert r.status_code == 200, r.text
    client.post("/api/flat/items", json={"amount": 90, "paid_by": home["Bina"], "share_only": True, "kind": "gas"})
    assert owes(client) == {"Asha": -200, "Bina": -90, "Chetan": 0}
    assert totals(client)["net_expenditure"] == 290
    v = client.get("/api/flat").json()
    assert v["net"] == -290 and v["month"] == {"flat_total": 890, "your_share": 290}
    assert "You owe" in answer(db, user.id, "who do I owe?")["answer"]
    assert "₹290" in answer(db, user.id, "how much do I owe the flat?")["answer"]
    assert client.delete(f"/api/transactions/{r.json()['id']}").status_code == 200
    assert owes(client)["Asha"] == 0
    # a flatmate's payment is not money you sent them
    assert client.get("/api/people").json()[0]["total_sent"] == 0


def test_you_paid_cash_for_the_flat(client, db, user, home):
    assert client.post("/api/flat/items", json={"amount": 400, "kind": "household", "note": "Mop"}).status_code == 200
    assert owes(client)["Asha"] == 100 and totals(client)["net_expenditure"] == 100


def test_settling_is_never_spending_again(client, db, user, home):
    client.post("/api/flat/items", json={"amount": 800, "paid_by": home["Asha"]})
    before = totals(client)
    t = bank(db, user, 200, "ASHA RAO")
    s = client.get("/api/review").json()[0]["suggest"]
    assert s["options"][0]["id"] == "flat_paid" and s["highlight"] and s["options"][0]["needs"] is None
    client.post(f"/api/transactions/{t.id}/resolve", json={"option": "flat_paid"})
    assert owes(client)["Asha"] == 0
    after = totals(client)
    assert after["net_expenditure"] == before["net_expenditure"] == 200
    client.post("/api/flat/settle", json={"person_id": home["Bina"], "amount": 50, "received": True})
    assert owes(client)["Bina"] == -50 and totals(client)["income"] == 0


def test_settling_with_an_unknown_payee_asks_who(client, db, user, home):
    t = bank(db, user, 200, "ANU")
    assert client.post(f"/api/transactions/{t.id}/resolve", json={"option": "flat_paid"}).status_code == 422
    r = client.post(f"/api/transactions/{t.id}/resolve", json={"option": "flat_paid", "flatmate": home["Chetan"]})
    assert r.status_code == 200 and owes(client)["Chetan"] == 200


def test_refund_and_reversal_shrink_the_flatmates_part(client, db, user, home):
    t = bank(db, user, 400, "BLINKIT", when=NOW - timedelta(minutes=30))
    client.post(f"/api/transactions/{t.id}/resolve", json={"option": "flat"})
    bank(db, user, 200, "BLINKIT", "credit", text="Rs 200 refund from BLINKIT credited")
    assert owes(client)["Asha"] == 50 and totals(client)["net_expenditure"] == 50
    assert client.get("/api/flat").json()["month"] == {"flat_total": 200, "your_share": 50}
    t2 = bank(db, user, 999, "ZEPTO", when=NOW - timedelta(minutes=20))
    client.post(f"/api/transactions/{t2.id}/resolve", json={"option": "flat"})
    bank(db, user, 999, "ZEPTO", "credit", hints=["reversal"])
    assert owes(client)["Asha"] == 50


def test_moving_out_keeps_the_past(client, db, user, home):
    t = bank(db, user, 400, "BLINKIT")
    client.post(f"/api/transactions/{t.id}/resolve", json={"option": "flat"})
    v = client.put("/api/flat", json={"members": ["Asha Rao", "Bina Shah"]}).json()
    assert [(p["name"], p["owes_you"], p["moved_out"]) for p in v["people"]][-1] == ("Chetan Lal", 100, True)
    client.patch(f"/api/transactions/{t.id}", json={"transaction_type": "flat_expense", "category": "Food"})
    assert owes(client)["Chetan"] == 100


def test_sorted_groceries_are_offered_and_can_be_kept(client, db, user, home):
    a, b = bank(db, user, 300, "BLINKIT"), bank(db, user, 500, "ZEPTO")
    assert {x["id"] for x in client.get("/api/flat").json()["maybe"]} == {str(a.id), str(b.id)}
    client.post(f"/api/flat/mine/{a.id}")
    client.post(f"/api/transactions/{b.id}/resolve", json={"option": "flat"})
    assert client.get("/api/flat").json()["maybe"] == []
    client.patch(f"/api/transactions/{b.id}", json={"transaction_type": "purchase"})
    assert totals(client)["net_expenditure"] == 800 and owes(client)["Asha"] == 0


def test_someone_elses_data_is_out_of_reach(client, db, user, home):
    from app.models import Person, User
    other = User(display_name="Other", ingest_token="othertoken00000001")
    db.add(other)
    db.flush()
    p = Person(user_id=other.id, name="Stranger One")
    db.add(p)
    db.commit()
    assert client.post("/api/flat/items", json={"amount": 5, "paid_by": str(p.id)}).status_code == 404
    assert client.post("/api/flat/settle", json={"person_id": str(p.id), "amount": 5, "received": True}).status_code == 404


# ------------------------------------------------------------------ cash

def test_cash_moves_are_not_spending_and_the_banks_record_wins(client, db, user):
    assert client.post("/api/cash/move", json={"to_cash": True, "amount": 2000}).status_code == 200
    assert client.post("/api/cash/move", json={"to_cash": False, "amount": 500}).status_code == 200
    t = totals(client)
    assert t["net_expenditure"] == 0 and t["income"] == 0
    bank(db, user, 2000, "ATM", method="atm", text="Rs 2000 withdrawn at ATM")
    m = client.get("/api/cash").json()["month"]
    assert (m["withdrawn"], m["deposited"]) == (2000, 500)
    assert client.post("/api/cash/move", json={"to_cash": True, "amount": 2000}).status_code == 409


def test_cash_given_by_a_person_and_undo_brings_the_note_back(client, db, user):
    client.post("/api/cash/move", json={"to_cash": True, "amount": 700})
    t = bank(db, user, 700, "RIYA KAPOOR")
    client.post(f"/api/transactions/{t.id}/resolve", json={"option": "cash_out"})
    assert client.get("/api/cash").json()["month"]["withdrawn"] == 700
    client.post(f"/api/transactions/{t.id}/reopen")
    assert client.get("/api/cash").json()["month"]["withdrawn"] == 700


def test_cash_deposit_alert_is_your_own_money(client, db, user):
    t = bank(db, user, 5000, "", "credit", method="other", text="Rs 5000 credited to a/c by CASH DEPOSIT at CDM")
    assert (t.transaction_type, t.needs_review, t.accounting_treatment) == ("cash_deposit", False, "asset_movement")


def test_counting_your_cash_finds_what_was_not_noted(client, db, user, monkeypatch):
    clock = {"now": NOW.replace(hour=10)}
    monkeypatch.setattr(wallet, "now_local", lambda: clock["now"])
    client.post("/api/cash/count", json={"amount": 1000})
    wallet.move(db, user.id, to_cash=True, amount=500, when=NOW.replace(hour=11))
    db.commit()
    assert wallet.expected(db, user.id)["amount"] == 1500
    r = client.post("/api/cash/count", json={"amount": 1200, "note_gap": True}).json()
    assert r["gap"] == 300
    assert any(e["amount"] == 300 for e in client.get("/api/cash").json()["entries"])


# ------------------------------------------------------------------ the check button

def test_check_works_without_any_ai(client, db, user, home):
    for m in (0, 5):
        bank(db, user, 450, "BLINKIT", when=NOW - timedelta(minutes=30 - m))
    r = client.post("/api/checkup").json()
    assert r["ai"]["status"] == "disabled"
    assert {"twice", "flat_maybe"} <= {c["kind"] for c in r["checks"]}


def test_ai_can_only_suggest_real_buttons_and_true_figures(client, db, user, home, fake_llm):
    t = bank(db, user, 90, "RIYA KAPOOR")
    bank(db, user, 640, "BLINKIT")
    p = fake_llm({"fixes": [{"n": 1, "option": "auto", "why": "Small payment to person 1", "sure": True},
                            {"n": 1, "option": "food"}, {"n": 2, "option": "food"}, {"n": 9, "option": "food"}],
                  "insights": ["Groceries came to ₹640 this month.", "You could save ₹5,000.", "Up 40% on last month."]})
    r = client.post("/api/checkup").json()["ai"]
    assert [(f["id"], f["option"], f["why"]) for f in r["fixes"]] == [(str(t.id), "auto", "Small payment to Riya Kapoor")]
    assert r["insights"] == ["Groceries came to ₹640 this month."]
    sent = p.calls[0]["prompt"]
    assert "riya" not in sent.lower() and "asha" not in sent.lower() and "person 1" in sent
    db.expire_all()
    assert db.get(Transaction, t.id).needs_review            # nothing is saved by asking
    client.post("/api/checkup")
    assert len(p.calls) == 1                                    # same facts: no second call


def test_names_inside_cash_notes_are_hidden_too(db, user):
    names = checkup._Names(["Asha Rao"])
    t = Transaction(counterparty_name="Cash: gave Asha Rao for milk, 2 packets", amount=60, direction="debit", transaction_date=NOW)
    assert names.show(t) == "Cash: gave person 1 for milk, 2 packets"
    assert names.back("Money for person 1") == "Money for Asha Rao"


def test_a_garbled_reply_can_be_tried_again(client, db, user, fake_llm):
    bank(db, user, 90, "RIYA KAPOOR")
    p = fake_llm("not json", {"fixes": [], "insights": []})
    assert client.post("/api/checkup").json()["ai"]["status"] == "invalid"
    assert client.post("/api/checkup").json()["ai"]["status"] == "ok" and len(p.calls) == 2


def test_open_model_needs_https_and_a_key_unless_it_is_this_computer():
    ok = lambda url, key="": providers.OpenModelProvider(url, key, "m", 5).enabled  # noqa: E731
    assert ok("https://api.example.test/v1", "k") and ok("http://localhost:11434/v1")
    assert not ok("https://api.example.test/v1") and not ok("http://api.example.test/v1", "k")


def test_every_button_has_a_meaning_for_the_model():
    skipped = {"split", "flat_paid", "flat_got"}
    assert set(suggest.OPTIONS) - skipped <= set(checkup.MEANING)
    assert month_bounds("2027-01")[1] == flat.end_of_month(datetime(2027, 1, 9))
