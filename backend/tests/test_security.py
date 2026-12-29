"""What an outsider, or another signed-in user, must never be able to do.
Endpoints are listed from the app itself, so a new one is covered the day it is added."""
import re
import time
import uuid
from datetime import date, datetime, timedelta

import jwt
import pytest
from sqlalchemy import select

from app.api.deps import current_user, hash_token, interactive_user
from app.config import get_settings
from app.crypto import encrypt
from app.db import Base
from app.ingestion.parsers import classify
from app.ingestion.parsers.base import EmailMessage
from app.integrations import google
from app.main import app
from app.models import (Account, ApiToken, CashEntry, ClassificationRule, EmailEvent, Integration, Order, OrderItem,
                        Person, Reimbursement, Subscription, Transaction, User)
from app.sync.gmail_sync import sync_user
from tests.test_gmail_sync import ALERT, FakeGmail, gmail_msg

NO_SESSION = {"/health", "/api/cron/tick", "/api/integrations/google/push", "/api/inbound/email/{ingest_token}",
              "/webhooks/twilio/whatsapp", "/webhooks/whatsapp"}       # each checks its own secret (below)
ROUTES = [(m.upper(), p) for p, ms in app.openapi()["paths"].items() for m in ms]
SECRET = "Priya-Private"
BODY = {"category": "Food", "name": "x", "names": [], "text": "₹80 auto", "question": "total", "option": "accept",
        "identifiers": ["x@upi"], "is_active": False, "status": "cancelled", "address": "muse-a@muse.ai",
        "amount": 5, "date": "2026-12-01T10:00:00", "description": "x", "patterns": ["x"], "message_ids": ["v1"],
        "messages": [], "code": "c", "state": "s", "message_id": "v1", "sender": "a@b.co", "body": "x", "subject": "x",
        "received_at": "2026-12-01T10:00:00", "notes": "hacked"}


@pytest.fixture
def deployed(monkeypatch):
    monkeypatch.setattr(get_settings(), "auth_mode", "supabase")


def token(secret="test-jwt-secret-at-least-32-bytes-long!!", email="new@example.com", **kw):
    now = int(time.time())
    return jwt.encode({"sub": str(uuid.uuid4()), "aud": "authenticated", "exp": now + 600, "email": email, **kw},
                      secret, "HS256")


# ------------------------------------------------------------------ strangers

@pytest.mark.parametrize("method,path", [r for r in ROUTES if r[1] not in NO_SESSION])
def test_every_endpoint_needs_a_session(client, db, deployed, method, path):
    url = re.sub(r"\{\w+\}", str(uuid.uuid4()), path)
    alg_none = jwt.encode({"sub": str(uuid.uuid4()), "aud": "authenticated", "exp": time.time() + 600}, None, "none")
    for t in (None, alg_none, token(secret="w" * 40), token(exp=1), "pat_" + "a" * 43):
        r = client.request(method, url, json=BODY, headers={"Authorization": f"Bearer {t}"} if t else {})
        assert r.status_code == 401, (method, path, r.status_code)
    assert db.query(User).count() == 0


def test_machine_endpoints_need_their_own_secret(client, user):
    form = {"content-type": "application/x-www-form-urlencoded"}
    for method, url, kw in [
            ("POST", "/api/cron/tick", {}), ("GET", "/api/cron/tick", {"headers": {"Authorization": "Bearer "}}),
            ("POST", "/api/integrations/google/push", {"json": {}}),
            ("POST", "/api/integrations/google/push?token=wrong", {"json": {}}),
            ("POST", f"/api/inbound/email/{'a' * 24}", {"json": {}}), ("POST", "/api/inbound/email/%25", {"json": {}}),
            ("POST", "/webhooks/twilio/whatsapp", {"content": b"From=x&Body=y", "headers": form}),
            ("POST", "/webhooks/whatsapp", {"json": {}}), ("GET", "/webhooks/whatsapp?hub.mode=subscribe", {}),
            ("GET", "/webhooks/whatsapp?hub.mode=subscribe&hub.verify_token=%C3%A9", {})]:
        assert client.request(method, url, **kw).status_code in (401, 403, 404), url


def test_a_second_person_cannot_join_a_private_ledger(client, db, deployed, monkeypatch):
    monkeypatch.setattr(get_settings(), "open_signup", False)
    first = token(email="owner@example.com")
    assert client.get("/api/me", headers={"Authorization": f"Bearer {first}"}).status_code == 200
    assert client.get("/api/me", headers={"Authorization": f"Bearer {token()}"}).status_code == 403
    assert client.get("/api/me", headers={"Authorization": f"Bearer {first}"}).status_code == 200
    assert db.query(User).count() == 1


def test_docs_are_not_public_and_answers_are_not_cached(client, user, monkeypatch):
    from app.config import Settings
    assert Settings(_env_file=None, database_url="postgresql://x", auth_mode="supabase").dev_auth_refusal
    r = client.get("/api/me")
    assert r.headers["cache-control"] == "no-store" and r.headers["x-frame-options"] == "DENY"
    assert client.get("/api/nope").headers["x-content-type-options"] == "nosniff"


# ------------------------------------------------------------------ another signed-in user

@pytest.fixture
def two(db, user):
    """`user` owns everything; the attacker holds a valid token for an empty account."""
    acct = db.scalars(select(Account).where(Account.user_id == user.id)).first()
    p = Person(user_id=user.id, name=SECRET)
    ev = EmailEvent(user_id=user.id, provider="gmail", message_id="v1", sender=SECRET, subject=SECRET, status="parsed",
                    received_at=datetime.now())
    db.add_all([p, ev])
    db.flush()

    def txn(**kw):
        t = Transaction(user_id=user.id, account_id=acct.id, source_type="email", source_id=ev.id,
                        fingerprint=uuid.uuid4().hex, transaction_date=datetime.now(), amount=918273.45, direction="debit",
                        raw_description=SECRET, counterparty_name=SECRET, classification_reason=[],
                        category="Food", transaction_type="purchase", accounting_treatment="expense",
                        classification_source="manual", confidence=1.0, **kw)
        db.add(t)
        db.flush()
        return t
    t, waiting = txn(person_id=p.id), txn(needs_review=True)
    o = Order(user_id=user.id, merchant=SECRET, order_ref="1", order_time=datetime.now(), total=918273.45, source_id=ev.id)
    db.add(o)
    db.flush()
    rows = [OrderItem(order_id=o.id, user_id=user.id, name=SECRET, normalized_name="x", quantity=1, total_price=918273.45),
            Reimbursement(user_id=user.id, person_id=p.id, expense_transaction_id=t.id, amount_expected=5),
            ClassificationRule(user_id=user.id, match_field="counterparty_name", match_value=SECRET),
            Subscription(user_id=user.id, name=SECRET, amount=7, cadence="monthly", detection_source="x"),
            CashEntry(user_id=user.id, description=SECRET, amount=7, spent_on=date.today(), channel="dashboard"),
            ApiToken(user_id=user.id, name=SECRET, token_prefix="pat_victim", token_hash=hash_token("pat_victim")),
            Integration(user_id=user.id, provider="google", encrypted_refresh_token=encrypt("r"), status="connected",
                        account_email=f"{SECRET}@example.com")]
    attacker = User(display_name="Mallory", ingest_token="mallorymallorymallory1")
    db.add_all([*rows, attacker])
    db.flush()
    db.add(ApiToken(user_id=attacker.id, name="m", token_prefix="pat_m", token_hash=hash_token("pat_mallory")))
    db.commit()
    ids = [str(x.id) for x in (user, acct, p, ev, t, waiting, o, *rows)]
    return ids, [str(t.id), str(waiting.id)], str(p.id), str(user.id)


def owned(db, user_id):
    """Every row of every table that belongs to this user."""
    db.expire_all()
    return {t.name: sorted(str(tuple(r)) for r in db.execute(t.select().where(t.c.user_id == uuid.UUID(user_id))))
            for t in Base.metadata.sorted_tables if "user_id" in t.c}


def test_another_user_can_neither_read_nor_change_your_data(client, db, two, monkeypatch):
    monkeypatch.setitem(app.dependency_overrides, interactive_user, current_user)      # as if signed in on the website
    ids, txns, person, victim = two
    before = owned(db, victim)
    h = {"Authorization": "Bearer pat_mallory"}
    tried = 0
    for method, path in ROUTES:
        if path in NO_SESSION:
            continue
        for victim_id in (ids if "{" in path else [None]):
            for extra in ({}, {"transaction_id": txns[0], "person_id": person, "option": f"like:{txns[0]}",
                               "expense_transaction_id": txns[0], "transaction_type": "reimbursement",
                               "shared_with": [{"person_id": person, "amount": 1}]}):
                url = re.sub(r"\{\w+\}", victim_id or "", path)
                r = client.request(method, url, json=BODY | extra, headers=h,
                                   params={"person_id": person, "include_contacts": "true"} if method == "GET" else None)
                assert SECRET not in r.text and "918273" not in r.text, (method, path)
                assert r.status_code != 200 or "{" not in path, (method, path, victim_id)
                tried += 1
    assert tried > 300 and owned(db, victim) == before


def test_an_access_token_cannot_take_over_the_account(client, db, two):
    h = {"Authorization": "Bearer pat_mallory"}
    for method, path in [("POST", "/api/tokens"), ("POST", "/api/inbound/rotate"), ("DELETE", "/api/integrations/google"),
                         ("GET", "/api/integrations/google/start"), ("POST", "/api/cash/muse"), ("PATCH", "/api/me")]:
        assert client.request(method, path, json=BODY, headers=h).status_code == 403, path


# ------------------------------------------------------------------ junk input

@pytest.mark.parametrize("junk", ["'; DROP TABLE users;--", "%00", "٣" * 40, "../../etc/passwd", "-1", "9" * 400,
                                  "<script>alert(1)</script>"])
def test_junk_in_the_address_never_breaks_a_page(client, db, user, junk):
    from fastapi.testclient import TestClient
    soft = TestClient(app, raise_server_exceptions=False)
    for method, path in ROUTES:
        if method != "GET" or path in NO_SESSION or path.endswith("google/start"):
            continue
        q = {k: junk for k in ("month", "search", "category", "merchant", "limit", "offset", "months", "person_id")}
        for params in ({}, *({k: v} for k, v in q.items())):
            r = soft.get(re.sub(r"\{\w+\}", "x", path), params=params)
            assert r.status_code < 500, (path, params, r.status_code)
    assert db.query(User).count() == 1


# ------------------------------------------------------------------ forged email

BANK = "bankalerts@kotak.bank.in"


@pytest.mark.parametrize("header,address", [
    (f"Kotak <{BANK}>", BANK), (BANK, BANK), (f'"{BANK}" <x@evil.example>', "x@evil.example"),
    (f"<x@evil.example> {BANK}", ""), (f"x@evil.example, {BANK}", ""), (f"<x@evil.example><{BANK}>", ""),
    (f"x@evil.example@{BANK}", "")])
def test_a_disguised_sender_is_not_the_bank(header, address):
    assert google.sender_address(header) == address


@pytest.mark.parametrize("verdict,ok", [
    ("dkim=pass header.i=@kotak.bank.in; spf=pass smtp.mailfrom=a@kotak.bank.in; dmarc=pass header.from=kotak.bank.in", 1),
    ("dkim=pass header.i=@evil.example; spf=pass smtp.mailfrom=evil.example; dmarc=fail header.from=kotak.bank.in", 0),
    ("spf=softfail smtp.mailfrom=x@kotak.bank.in", 0), ("dkim=pass header.i=@evil.example", 0),
    ("dkim=pass header.i=@mail.kotak.bank.in header.s=k", 1), ("spf=pass smtp.mailfrom=bounce@kotak.bank.in", 1)])
def test_only_mail_gmail_can_vouch_for_is_booked(db, user, verdict, ok):
    db.add(Integration(user_id=user.id, provider="google", encrypted_refresh_token=encrypt("r"), status="connected"))
    db.commit()
    m = gmail_msg("m1", BANK, ALERT.format(amt=240, ref="111111111111"))
    forged = {"name": "Authentication-Results", "value": "mx.google.com; dmarc=pass"}
    m["payload"]["headers"] += [{"name": "Authentication-Results", "value": f"mx.google.com; {verdict}"}, forged]
    sync_user(db, user, client=FakeGmail([m]), now=datetime(2026, 12, 15, 10, 0))
    ev = db.query(EmailEvent).one()
    assert db.query(Transaction).count() == ok
    assert (ev.status, ev.error) == (("parsed", None) if ok else ("failed", google.UNPROVEN))


def test_spam_is_listed_not_booked():
    m = gmail_msg("m1", BANK, ALERT.format(amt=240, ref="1")) | {"labelIds": ["SPAM"]}
    assert google.to_email_message(m).doubt == google.IN_SPAM


@pytest.mark.parametrize("body", ["<" * 60_000, "<style" * 10_000, "-" * 60_000, '{"type":' * 7_500,
                                  "Rs " + " " * 60_000 + "x", "Rs." + "1," * 30_000, "a." * 30_000 + "@"])
def test_a_hostile_email_cannot_stall_the_reader(body):
    from app.ingestion.inbound import unwrap_forward
    from app.ingestion.parsers import cash_log
    at = datetime.now()
    for sender, subject in ((BANK, "Alert"), ("muse-a@muse.ai", "CASH-LOG 2026-12-27")):
        m = EmailMessage("1", sender, subject, body, at)
        classify(m)
        unwrap_forward(sender, "Fwd: x", body)
        try:
            cash_log.parse(m)
        except cash_log.BadLog:
            pass
    assert datetime.now() - at < timedelta(seconds=3)
