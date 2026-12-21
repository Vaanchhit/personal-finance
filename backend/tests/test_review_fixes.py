"""Regressions for the senior review: retries, cross-provider dedup, batched
matching (M4), tenant scoping (M7), ownership and idempotent corrections,
time budgets."""
import time
from datetime import datetime

from app.ingestion.parsers.base import EmailMessage
from app.ingestion.pipeline import MAX_ATTEMPTS, ingest_email
from app.llm import providers
from app.llm.providers import LLMError
from app.models import EmailEvent, Mandate, Merchant, Person, Receipt, Reimbursement, Transaction, User

NOW = datetime(2026, 12, 15, 9, 0)
ALERT = ("Dear Customer,\n\nRs.{amt}.00 has been successfully debited from your Kotak Bank Account ending 1234 on\n"
         "15-12-26 to Flipkart UPI under UPI Reference Number (RRN) {ref}.\n")
MANDATE = ("Your UPI-AutoPay mandate has been successfully created towards Netflix for maximum amount Rs 649.00, "
           "frequency monthly. UMRN: HDFC7A1B2C3D4E5F6")
RIDE = "Thanks for riding! Pickup: HSR Layout Drop: Koramangala Total Amount ₹39.00 Paid via UPI"


# ---------------------------------------------------------------- failed-mail retry

def test_failed_email_is_retried_with_bounded_attempts(db, user, monkeypatch):
    from tests.test_llm import GOOD, NEW_FORMAT

    class Flaky:
        name, model, enabled = "fake", "fake-1", True

        def __init__(self):
            self.calls = 0

        def complete_json(self, system, prompt, max_tokens=800):
            self.calls += 1
            raise LLMError("provider unavailable")
    flaky = Flaky()
    monkeypatch.setattr(providers, "get_provider", lambda: flaky)
    m = EmailMessage("r1", "alerts@yes.bank.in", "Txn", NEW_FORMAT, NOW)
    assert ingest_email(db, user.id, m)["status"] == "failed"
    assert ingest_email(db, user.id, m)["status"] == "failed"          # attempt 2
    ev = db.query(EmailEvent).filter_by(message_id="r1").one()
    assert ev.attempts == 2
    # provider back: the third attempt succeeds
    from tests.conftest import FakeProvider
    monkeypatch.setattr(providers, "get_provider", lambda: FakeProvider([GOOD]))
    assert ingest_email(db, user.id, m)["status"] == "parsed"
    assert db.query(Transaction).count() == 1


def test_failed_email_stops_after_max_attempts(db, user, monkeypatch):
    from tests.test_llm import NEW_FORMAT

    class Down:
        name, model, enabled = "fake", "fake-1", True
        calls = 0

        def complete_json(self, *a, **k):
            Down.calls += 1
            raise LLMError("down")
    monkeypatch.setattr(providers, "get_provider", lambda: Down())
    m = EmailMessage("r2", "alerts@yes.bank.in", "Txn", NEW_FORMAT, NOW)
    for _ in range(MAX_ATTEMPTS + 2):
        ingest_email(db, user.id, m)
    assert Down.calls == MAX_ATTEMPTS
    from app.sync.gmail_sync import _known_ids
    assert _known_ids(db, user.id, ["r2"]) == {"r2"}    # out of retries: the sync stops re-downloading it
    ev = db.query(EmailEvent).filter_by(message_id="r2").one()
    assert ev.attempts == MAX_ATTEMPTS and ev.status == "failed"


# ---------------------------------------------------------------- cross-provider dedup

def test_same_email_via_gmail_and_forwarding_is_ingested_once(db, user):
    body = ALERT.format(amt=310, ref="515151515151")
    a = ingest_email(db, user.id, EmailMessage("g1", "bankalerts@kotak.bank.in", "Alert", body, NOW), provider="gmail")
    b = ingest_email(db, user.id, EmailMessage("<fwd-1@mail>", "bankalerts@kotak.bank.in", "Alert", body, NOW),
                     provider="inbound")
    assert a["status"] == "parsed" and b["status"] == "duplicate"
    assert db.query(Transaction).count() == 1


def test_receipt_from_two_routes_is_stored_once(db, user):
    ingest_email(db, user.id, EmailMessage("g2", "shoutout@rapido.bike", "Ride", RIDE, NOW), provider="gmail")
    fwd = "---------- Forwarded message ---------\n" + RIDE
    r = ingest_email(db, user.id, EmailMessage("<fwd-2@mail>", "shoutout@rapido.bike", "Fwd: Ride", fwd, NOW),
                     provider="inbound")
    assert r["status"] == "duplicate" and db.query(Receipt).count() == 1


def test_mandate_from_two_routes_is_stored_once(db, user):
    ingest_email(db, user.id, EmailMessage("g3", "alerts@hdfcbank.net", "Mandate", MANDATE, NOW), provider="gmail")
    ingest_email(db, user.id, EmailMessage("<fwd-3@mail>", "alerts@hdfcbank.net", "Fwd: Mandate",
                                           "Forwarded:\n" + MANDATE, NOW), provider="inbound")
    assert db.query(Mandate).count() == 1


# ---------------------------------------------------------------- M4: matching once per batch

def test_gmail_sync_runs_matching_once_per_batch(db, user, monkeypatch):
    from app.ingestion import pipeline
    from app.models import Integration
    from app.crypto import encrypt
    from app.sync import gmail_sync
    from tests.test_gmail_sync import FakeGmail, gmail_msg
    db.add(Integration(user_id=user.id, provider="google", status="connected", account_email="asha@example.com",
                       encrypted_refresh_token=encrypt("rt"), history_id="500"))
    db.commit()
    per_email, per_batch = [], []
    monkeypatch.setattr(pipeline, "run_post_ingest_jobs", lambda db, uid: per_email.append(1))
    monkeypatch.setattr(gmail_sync, "run_post_ingest_jobs", lambda db, uid: per_batch.append(1))
    msgs = [gmail_msg(f"b{i}", "bankalerts@kotak.bank.in", ALERT.format(amt=50 + i, ref=f"61616161616{i}"))
            for i in range(3)]
    r = gmail_sync.sync_user(db, user, client=FakeGmail(msgs, history=[m["id"] for m in msgs]), now=NOW)
    assert r["created"] == 3 and per_email == [] and per_batch == [1]


def test_single_email_paths_still_match_immediately(db, user, monkeypatch):
    from app.ingestion import pipeline
    calls = []
    monkeypatch.setattr(pipeline, "run_post_ingest_jobs", lambda db, uid: calls.append(1))
    ingest_email(db, user.id, EmailMessage("s1", "bankalerts@kotak.bank.in", "Alert",
                                           ALERT.format(amt=70, ref="717171717171"), NOW), provider="inbound")
    assert calls == [1]


def test_backend_is_pinned_to_mumbai():
    import json
    from pathlib import Path
    cfg = json.loads((Path(__file__).resolve().parents[1] / "vercel.json").read_text())
    assert cfg["regions"] == ["bom1"] and cfg["functions"]["api/index.py"]["maxDuration"] == 60


# ---------------------------------------------------------------- M7: tenant scoping

def test_mandate_merchant_is_never_another_users(db, user):
    from app.subscriptions.detector import link_mandate_merchant
    other = User(display_name="Other")
    db.add(other)
    db.flush()
    foreign = Merchant(user_id=other.id, name="Aaa Private Streams", category="Entertainment", patterns=["netflix"])
    db.add(foreign)
    db.flush()
    md = Mandate(user_id=user.id, payee="Netflix", umrn="X1")
    db.add(md)
    db.flush()
    link_mandate_merchant(db, md)
    assert md.merchant_id != foreign.id
    mine = Merchant(user_id=user.id, name="My Netflix", category="Entertainment", patterns=["netflix"])
    db.add(mine)
    db.flush()
    link_mandate_merchant(db, md)
    assert md.merchant_id == mine.id                     # own merchant preferred over the global one


# ---------------------------------------------------------------- ownership & idempotent corrections

def _txn(client, amount, direction, desc):
    return client.post("/api/transactions", json={"amount": amount, "direction": direction, "date": "2026-12-10T12:00:00",
                                                  "description": desc, "payment_method": "upi"}).json()["id"]


def test_corrections_reject_other_users_people(client, db, user):
    other = User(display_name="Other")
    db.add(other)
    db.flush()
    theirs = Person(user_id=other.id, name="Not Yours")
    db.add(theirs)
    db.commit()
    tid = _txn(client, 900, "debit", "Dinner")
    assert client.patch(f"/api/transactions/{tid}", json={"person_id": str(theirs.id)}).status_code == 404
    assert client.patch(f"/api/transactions/{tid}", json={
        "shared_with": [{"person_id": str(theirs.id), "amount": 300}]}).status_code == 404
    assert db.query(Reimbursement).count() == 0


def test_resaving_shared_expense_and_reimbursement_is_idempotent(client, db, user):
    exp = _txn(client, 900, "debit", "Dinner")
    share = {"shared_with": [{"name": "ASHA MEHTA", "amount": 300}]}
    client.patch(f"/api/transactions/{exp}", json=share)
    client.patch(f"/api/transactions/{exp}", json=share)
    assert db.query(Reimbursement).count() == 1
    asha = db.query(Person).filter_by(name="ASHA MEHTA").one()
    back = _txn(client, 300, "credit", "From Asha")
    fix = {"transaction_type": "reimbursement", "person_id": str(asha.id), "expense_transaction_id": exp}
    client.patch(f"/api/transactions/{back}", json=fix)
    client.patch(f"/api/transactions/{back}", json=fix)
    r = db.query(Reimbursement).one()
    db.refresh(r)
    assert r.amount_received == 300 and r.status == "settled"


def test_enum_fields_are_validated(client, db, user):
    tid = _txn(client, 100, "debit", "Tea")
    assert client.patch(f"/api/transactions/{tid}", json={"accounting_treatment": "bogus"}).status_code == 422
    r = client.get("/api/people").json()
    assert isinstance(r, list)


def test_settle_status_is_validated(client, db, user):
    import uuid
    assert client.post(f"/api/reimbursements/{uuid.uuid4()}/settle?status=whatever").status_code == 422


# ---------------------------------------------------------------- time budgets

def test_outbound_timeouts_fit_inside_the_remaining_budget():
    import pytest
    from app import budget
    assert budget.timeout(15).read == 15
    with budget.deadline(time.monotonic() + 6):
        t = budget.timeout(15)
        assert t.connect + t.write + t.read + t.pool <= 6        # all phases together end before the deadline
    with budget.deadline(time.monotonic() + 1):
        with pytest.raises(budget.BudgetExceeded):
            budget.check()
    with budget.within(100):        # an inner budget never extends an outer one
        with budget.within(200):
            assert budget.remaining() <= 100


def test_cron_budget_fits_vercel_max_duration(client, monkeypatch):
    from app.sync import cron
    seen = {}
    monkeypatch.setattr("app.api.public_routes.tick", lambda db, budget_seconds: seen.setdefault("b", budget_seconds))
    client.post("/api/cron/tick?budget=280", headers={"Authorization": "Bearer test-cron-secret"})
    assert seen["b"] <= cron.MAX_BUDGET_SECONDS < 60
