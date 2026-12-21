"""LLM fallback: redaction, caching, daily cap, validation and learned templates.
A scripted fake provider stands in for Gemini / Anthropic."""
from datetime import datetime

from app.config import get_settings
from app.ingestion.parsers.base import EmailMessage
from app.ingestion.pipeline import ingest_email
from app.llm import extract
from app.llm.redact import redact, template_key
from app.models import EmailEvent, LearnedTemplate, LlmCall, Transaction

NOW = datetime(2026, 12, 15, 10, 0)
NEW_FORMAT = ("Dear ASHA MEHTA,\nA sum of INR 1,250.50 was charged to your card 4111 2222 3333 4444 at BLUE TOKAI "
              "COFFEE on 15-12-2026. Ref 778899001122. Call 1800 266 2666 or 9876543210 for help. "
              "Avl bal INR 20,000.00")
GOOD = {"is_transaction": True, "amount": 1250.50, "direction": "debit", "status": "success",
        "transaction_date": "15-12-2026", "account_mask": "4444", "account_type": "credit_card",
        "reference": "778899001122", "counterparty_name": "BLUE TOKAI COFFEE", "payment_method": "card",
        "institution": "yesbank"}


def msg(mid, body=NEW_FORMAT, sender="alerts@yes.bank.in"):
    return EmailMessage(mid, sender, "Transaction alert", body, NOW)


def test_redaction_removes_identifiers():
    out = redact(NEW_FORMAT + "\nReach us at care@yes.bank.in. Your a/c no. 123456789012 is safe.")
    assert "ASHA" not in out and "Dear Customer" in out
    assert "4111 2222 3333 4444" not in out and "XXXX4444" in out
    assert "9876543210" not in out and "1800 266 2666" not in out
    assert "care@yes.bank.in" not in out and "123456789012" not in out
    assert "1,250.50" in out and "BLUE TOKAI COFFEE" in out     # what the model needs stays
    # template keys ignore the numbers, so a new amount hits the same cache entry
    assert template_key("a@b", "Rs 10 at X ref 1") == template_key("a@b", "Rs 99 at X ref 7")


def test_disabled_by_default_unparsed_email_is_kept_as_failed(db, user):
    """No provider: nothing leaves the server; the email is kept as 'failed'
    (shown in Settings, and re-parsable later)."""
    r = ingest_email(db, user.id, msg("n1"))
    assert r["status"] == "failed" and db.query(LlmCall).count() == 0
    assert db.query(EmailEvent).one().status == "failed"


def test_llm_parses_unknown_alert_and_learns_template(db, user, fake_llm):
    fake = fake_llm(GOOD)
    r = ingest_email(db, user.id, msg("n1"))
    assert r["status"] == "parsed"
    t = db.query(Transaction).one()
    assert (t.amount, t.direction, t.counterparty_name) == (1250.5, "debit", "BLUE TOKAI COFFEE")
    assert any("LLM" in reason or "language model" in reason for reason in t.classification_reason)
    sent = fake.calls[0]["prompt"]
    assert "ASHA" not in sent and "4111 2222" not in sent and "9876543210" not in sent
    assert db.query(LlmCall).one().status == "ok"
    assert db.query(LearnedTemplate).count() == 1
    # the same layout with different numbers: parsed by the learned template, no second call
    second = NEW_FORMAT.replace("1,250.50", "310.00").replace("778899001122", "112233445566")
    r2 = ingest_email(db, user.id, msg("n2", second))
    assert r2["status"] == "parsed" and len(fake.calls) == 1
    assert sorted(x.amount for x in db.query(Transaction).all()) == [310.0, 1250.5]


def test_cache_hit_avoids_second_call(db, user, fake_llm):
    fake = fake_llm({"answerable": True, "answer": "You spent ₹1,200 on coffee."})
    a, how = extract.assistant(db, user.id, "how much on coffee?", {"x": 1})
    b, how2 = extract.assistant(db, user.id, "how much on coffee?", {"x": 1})
    assert a.answer == b.answer and (how, how2) == ("ok", "cached") and len(fake.calls) == 1


def test_invalid_json_is_rejected_and_the_layout_stops_being_sent(db, user, fake_llm):
    fake = fake_llm("this is not json")
    r = ingest_email(db, user.id, msg("n1"))
    assert r["status"] == "failed" and db.query(Transaction).count() == 0
    assert db.query(LlmCall).one().status == "invalid"
    ingest_email(db, user.id, msg("n1"))                 # retry of the same email: cached, no call
    assert len(fake.calls) == 1
    ingest_email(db, user.id, msg("n2", NEW_FORMAT.replace("1,250.50", "99.00")))
    ingest_email(db, user.id, msg("n3", NEW_FORMAT.replace("1,250.50", "75.00")))
    assert len(fake.calls) == 2                          # two failures for this layout → not sent again


def test_amount_not_in_email_is_rejected(db, user, fake_llm):
    fake_llm({**GOOD, "amount": 9999})
    r = ingest_email(db, user.id, msg("n1"))
    assert r["status"] == "failed" and db.query(Transaction).count() == 0


def test_daily_cap(db, user, fake_llm, monkeypatch):
    monkeypatch.setattr(get_settings(), "llm_daily_call_limit", 2)
    fake = fake_llm({"answerable": True, "answer": "ok"})
    hows = [extract.assistant(db, user.id, f"question {i}", {})[1] for i in range(4)]
    assert hows == ["ok", "ok", "capped", "capped"] and len(fake.calls) == 2


def test_whatsapp_fallback(db, user, fake_llm):
    from app.cash import conversation
    from app.models import CashEntry
    fake_llm({"items": [{"amount": 250, "description": "vegetables", "category": "Food"}], "user_is_done": False})
    reply = conversation.respond(db, user.id, "gave the sabziwala two fifty this morning, 250 total", now=NOW)
    assert "recorded" in reply.lower()
    assert db.query(CashEntry).one().amount == 250


def test_assistant_unknown_intent_uses_summary(client, db, user, fake_llm):
    fake = fake_llm({"answerable": True, "answer": "Your biggest category this month is Food."})
    r = client.post("/api/assistant", json={"question": "what's my vibe this month, money-wise?"}).json()
    assert r["intent"] == "llm_fallback" and "Food" in r["answer"]
    assert "Summary:" in fake.calls[0]["prompt"]


def test_usage_in_settings(client, db, user, fake_llm):
    fake_llm({"answerable": True, "answer": "ok"})
    extract.assistant(db, user.id, "q", {})
    db.commit()
    llm = client.get("/api/integrations").json()["llm"]
    assert llm["calls_today"] == 1 and llm["month"]["by_purpose"]["assistant"]["ok"] == 1


# ---------------------------------------------------------------- review regression (M2)

NETFLIX = "Your account XX4444 is debited for amount {amt} on {d} towards NETFLIX COM. Txn ref {ref}."


def netflix(mid, amt, ref, d, when):
    return EmailMessage(mid, "alerts@yes.bank.in", "Txn", NETFLIX.format(amt=amt, ref=ref, d=d), when)


def netflix_reply(amt, ref, d):
    return {**GOOD, "amount": amt, "reference": ref, "transaction_date": d, "account_type": "savings",
            "counterparty_name": "NETFLIX COM"}


def test_same_layout_next_month_is_not_given_last_months_values(db, user, fake_llm):
    fake_llm(netflix_reply(649.0, "700000000001", "15-01-2027"), netflix_reply(649.0, "700000000002", "15-02-2027"))
    ingest_email(db, user.id, netflix("a1", "649.00", "700000000001", "15-01-2027", datetime(2027, 1, 15, 9)))
    r2 = ingest_email(db, user.id, netflix("a2", "649.00", "700000000002", "15-02-2027", datetime(2027, 2, 15, 9)))
    assert r2["status"] == "parsed"
    refs = sorted(t.bank_reference for t in db.query(Transaction).all())
    assert refs == ["700000000001", "700000000002"]


def test_different_amount_same_layout(db, user, fake_llm):
    fake = fake_llm(netflix_reply(649.0, "700000000001", "15-01-2027"), netflix_reply(199.0, "700000000002", "15-02-2027"))
    ingest_email(db, user.id, netflix("a1", "649.00", "700000000001", "15-01-2027", datetime(2027, 1, 15, 9)))
    r2 = ingest_email(db, user.id, netflix("a2", "199.00", "700000000002", "15-02-2027", datetime(2027, 2, 15, 9)))
    assert r2["status"] == "parsed" and len(fake.calls) == 1      # learned template, no second call
    assert sorted(t.amount for t in db.query(Transaction).all()) == [199.0, 649.0]


def test_llm_cache_never_stores_values_per_layout(db, user, fake_llm):
    from app.models import LlmCache
    fake_llm(netflix_reply(649.0, "700000000001", "15-01-2027"))
    ingest_email(db, user.id, netflix("a1", "649.00", "700000000001", "15-01-2027", datetime(2027, 1, 15, 9)))
    for row in db.query(LlmCache).all():
        assert row.cache_key.startswith("c:") or row.result is None or set(row.result) == {"failures"}


def test_known_people_are_masked_before_the_llm_and_restored(db, user, fake_llm):
    from app.models import Person
    db.add(Person(user_id=user.id, name="Ravi Kumar"))
    db.commit()
    body = "Rs 450.00 sent to RAVI KUMAR from your account XX4444 on 15-12-2026. Ref 990011223344."
    fake = fake_llm({**GOOD, "amount": 450.0, "reference": "990011223344", "counterparty_name": "PERSON_1",
                     "account_mask": "4444", "account_type": "savings", "payment_method": "upi"})
    r = ingest_email(db, user.id, EmailMessage("pm1", "alerts@yes.bank.in", "Txn", body, NOW))
    assert "ravi" not in fake.calls[0]["prompt"].lower() and "PERSON_1" in fake.calls[0]["prompt"]
    assert r["status"] == "parsed"
    assert db.query(Transaction).one().counterparty_name == "Ravi Kumar"
