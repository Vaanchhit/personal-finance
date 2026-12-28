"""The daily cash log a Muse assistant emails: read strictly, corrected safely, never guessed."""
import json
from datetime import date, datetime, timedelta

import pytest

from app.cash import muse
from app.crypto import encrypt
from app.ingestion.parsers import cash_log, classify
from app.ingestion.parsers.base import EmailMessage
from app.ingestion.pipeline import ingest_email
from app.ingestion.senders import is_wanted
from app.models import CashEntry, EmailEvent, Integration, Reimbursement, Transaction
from app.sync.gmail_sync import sync_user
from tests.test_gmail_sync import FakeGmail, gmail_msg

ME = "muse-asha@muse.ai"
DAY = "2026-12-14"
AUTO = {"amount": 80, "category": "auto_cab", "note": "auto to metro"}
CHAI = {"amount": 40, "category": "tea_snacks", "note": "chai twice"}


def body(items=(AUTO, CHAI), **kw):
    d = {"type": "cash_log", "version": 1, "date": DAY, "revision": 1, "status": "confirmed", "currency": "INR",
         "items": list(items), "total": sum(i["amount"] for i in items), **kw}
    return json.dumps(d, ensure_ascii=False)


def mail(text, mid="m1", sender=ME, at=datetime(2026, 12, 14, 22, 0), subject=f"CASH-LOG {DAY}"):
    return EmailMessage(mid, sender, subject, text, at)


@pytest.fixture
def mine(db, user):
    muse.link(db, user.id, ME)
    db.commit()
    return user


def listed(db):
    return sorted((e.amount, e.description) for e in db.query(CashEntry).all())


def spent(db):
    return sum(t.amount for t in db.query(Transaction).filter_by(status="success", direction="debit").all())


# ------------------------------------------------------------------ reading

def test_reads_the_agreed_format():
    log = cash_log.parse(mail(body()))
    assert (log.day, log.revision, log.status, log.doubt) == (date(2026, 12, 14), 1, "confirmed", None)
    assert [(i.amount, i.code) for i in log.items] == [(80, "auto_cab"), (40, "tea_snacks")]


@pytest.mark.parametrize("wrap", [
    "Here is today's log:\n```json\n{}\n```\nGood night!", "<p>Hi</p><pre>{}</pre><p>-- Muse</p>",
    "Use {{braces}} freely. {}"])
def test_text_around_the_json_is_fine(wrap):
    assert len(cash_log.parse(mail(wrap.replace("{}", body()))).items) == 2


def test_html_escapes_and_curly_quotes_are_fine():
    assert len(cash_log.parse(mail("<p>" + body().replace('"', "&quot;") + "</p>")).items) == 2
    assert len(cash_log.parse(mail(body().replace('"', "”"))).items) == 2


@pytest.mark.parametrize("text", [
    "Hi, how are you?", body()[:-5], body(version=2), body(currency="USD"), body(date="yesterday"),
    body(date="2026-12-15"), body(date="2026-01-01"), body(status="maybe"), body(revision=0), body(revision=True),
    body(items=[], total=50), body([{**AUTO, "amount": -5}]), body([{**AUTO, "amount": 0}]),
    body([AUTO], total=None), body([AUTO]).replace("80,", '"80",'), body([AUTO]).replace("80,", "NaN,"),
    body().replace(json.dumps(CHAI), '"chai"')])
def test_anything_unclear_is_refused(text):
    with pytest.raises(cash_log.BadLog):
        cash_log.parse(mail(text))


def test_doubtful_lists_are_kept_but_marked():
    for text in (body(status="unconfirmed"), body(total=500), body([{**AUTO, "category": "rickshaw"}]),
                 body(status="none"), body(status="no_reply")):
        log = cash_log.parse(mail(text))
        assert log.items and log.doubt
    assert cash_log.parse(mail(body([]))).status == "none"
    assert cash_log.parse(mail(body([], status="unconfirmed"))).status == "no_reply"


def test_only_muse_cash_logs_are_opened():
    assert is_wanted(ME, f"CASH-LOG {DAY}") and classify(mail(body()))[0] == "cash_log"
    assert not is_wanted(ME, "Hi")
    for other in ("muse-asha@muse.ai.evil.com", "asha@muse.ai", "muse-asha@notmuse.ai"):
        assert not is_wanted(other, f"CASH-LOG {DAY}")


# ------------------------------------------------------------------ saving

def test_confirmed_items_are_saved(db, mine):
    assert ingest_email(db, mine.id, mail(body()))["status"] == "parsed"
    assert listed(db) == [(40, "chai twice"), (80, "auto to metro")]
    t = db.query(Transaction).filter_by(amount=80).one()
    assert (t.category, t.subcategory, t.needs_review, t.payment_method) == ("Transport", "Auto", False, "cash")
    assert t.accounting_treatment == "expense" and t.transaction_date == datetime(2026, 12, 14, 22, 0)


def test_every_category_is_one_ledger_has():
    from app.classification.catalogue import CATEGORIES
    for category, sub in cash_log.CATEGORIES.values():
        assert category in CATEGORIES and (sub is None or sub in CATEGORIES[category])


def test_nothing_is_saved_from_an_address_you_have_not_confirmed(db, mine):
    r = ingest_email(db, mine.id, mail(body(), sender="muse-someone@muse.ai"))
    assert r["status"] == "ignored" and listed(db) == []


def test_unreadable_log_is_shown_not_dropped(db, mine, client):
    ingest_email(db, mine.id, mail("sorry, no json today"))
    ev = db.query(EmailEvent).one()
    assert ev.status == "failed" and "JSON" in ev.error
    ev.received_at = datetime.now()
    db.commit()


def test_a_correction_replaces_the_day(db, mine):
    ingest_email(db, mine.id, mail(body()))
    auto = db.query(Transaction).filter_by(amount=80).one()
    auto.category, kept = "Travel", auto.id        # changed in Ledger: survives, as Muse did not change it
    db.commit()
    dinner = {"amount": 300, "category": "eating_out", "note": ""}
    ingest_email(db, mine.id, mail(body([AUTO, dinner], revision=2), "m2", at=datetime(2026, 12, 15, 9, 0)))
    assert listed(db) == [(80, "auto to metro"), (300, "Restaurants")] and spent(db) == 380
    assert db.query(Transaction).filter_by(amount=80).one().id == kept
    assert db.query(Transaction).filter_by(amount=80).one().category == "Travel"
    assert db.query(Transaction).filter_by(amount=300).one().transaction_date.date() == date(2026, 12, 14)


def test_same_item_twice_is_two_payments(db, mine):
    ingest_email(db, mine.id, mail(body([CHAI, CHAI])))
    assert spent(db) == 80
    ingest_email(db, mine.id, mail(body([CHAI], revision=2), "m2", at=datetime(2026, 12, 14, 23, 0)))
    assert spent(db) == 40


def test_older_email_arriving_late_changes_nothing(db, mine):
    ingest_email(db, mine.id, mail(body([AUTO], revision=2), "m2", at=datetime(2026, 12, 14, 23, 0)))
    r = ingest_email(db, mine.id, mail(body(), "m1"))
    assert r["status"] == "duplicate" and spent(db) == 80


def test_going_back_to_an_earlier_list_works(db, mine):
    for i, items in enumerate(([AUTO], [AUTO, CHAI], [AUTO])):      # the third email has the first one's text
        ingest_email(db, mine.id, mail(body(items), f"m{i}", at=datetime(2026, 12, 14, 20 + i, 0)))
    assert spent(db) == 80


def test_no_reply_never_erases_and_is_not_zero(db, mine):
    ingest_email(db, mine.id, mail(body()))
    ingest_email(db, mine.id, mail(body([], status="no_reply", revision=2), "m2", at=datetime(2026, 12, 14, 23, 0)))
    assert spent(db) == 120
    ingest_email(db, mine.id, mail(body([], status="none"), "m3", at=datetime(2026, 12, 14, 23, 5)))
    assert spent(db) == 120         # "none" without a higher revision contradicts a confirmed list
    ingest_email(db, mine.id, mail(body([], status="none", revision=3), "m4", at=datetime(2026, 12, 14, 23, 9)))
    assert spent(db) == 0


def test_dashboard_entries_are_never_replaced(db, mine, client):
    from app.cash.parser import CashItem
    from app.cash.service import record_items
    record_items(db, mine.id, [CashItem("lunch", 150, "Food", "Restaurants")], date(2026, 12, 14), "dashboard")
    ingest_email(db, mine.id, mail(body()))
    ingest_email(db, mine.id, mail(body([], status="none", revision=2), "m2", at=datetime(2026, 12, 14, 23, 0)))
    assert listed(db) == [(150, "lunch")]


def test_split_item_is_asked_about_not_deleted(db, mine):
    from app.models import Person
    ingest_email(db, mine.id, mail(body([AUTO])))
    t = db.query(Transaction).one()
    p = Person(user_id=mine.id, name="Ravi")
    db.add(p)
    db.flush()
    db.add(Reimbursement(user_id=mine.id, person_id=p.id, expense_transaction_id=t.id, amount_expected=40))
    db.commit()
    ingest_email(db, mine.id, mail(body([CHAI], revision=2), "m2", at=datetime(2026, 12, 14, 23, 0)))
    db.refresh(t)
    assert t.needs_review and "Keep it?" in t.review_prompt
    with pytest.raises(ValueError):
        muse.answer(db, t, keep=False)


# ------------------------------------------------------------------ review and the Cash page

@pytest.fixture
def api(db, client):
    """The dev-mode user the API signs in, with their Muse confirmed."""
    client.get("/api/me")
    from app.models import User
    u = db.query(User).order_by(User.created_at.desc()).first()
    muse.link(db, u.id, ME)
    db.commit()
    return client, u


def test_unconfirmed_items_wait_in_review(db, api):
    client, u = api
    now = datetime.now().replace(microsecond=0)
    today = now.date().isoformat()
    ingest_email(db, u.id, mail(body(status="unconfirmed", date=today), at=now))
    items = client.get("/api/review").json()
    assert len(items) == 2 and {o["id"] for o in items[0]["suggest"]["options"]} == {"accept", "remove"}
    assert "confirm" in items[0]["suggest"]["question"]
    a, b = items[0]["id"], items[1]["id"]
    assert client.post(f"/api/transactions/{a}/resolve", json={"option": "accept"}).status_code == 200
    assert client.post(f"/api/transactions/{b}/resolve", json={"option": "remove"}).status_code == 200
    assert client.get("/api/review").json() == []
    left = client.get("/api/cash").json()
    assert [e["amount"] for e in left["entries"]] == [items[0]["amount"]]
    assert left["month"]["reported"] == items[0]["amount"]
    assert client.post(f"/api/transactions/{b}/reopen").status_code == 200
    assert len(client.get("/api/review").json()) == 1 and len(client.get("/api/cash").json()["entries"]) == 2
    # Muse later confirms the same list: nothing left to ask
    ingest_email(db, u.id, mail(body(date=today, revision=2), "m2", at=now + timedelta(seconds=5)))
    assert client.get("/api/review").json() == []


def test_unread_log_reaches_the_couldnt_read_list(db, api):
    client, u = api
    ingest_email(db, u.id, mail("no json", at=datetime.now()))
    row = client.get("/api/emails/skipped").json()[0]
    assert row["unread"] and "JSON" in row["reason"]


def test_days_without_an_answer_are_unknown(db, api):
    client, u = api
    now = datetime.now()
    d = [now.date() - timedelta(days=n) for n in (4, 3, 2, 1)]
    db.add(Integration(user_id=u.id, provider="google", encrypted_refresh_token="x", status="connected",
                       last_sync_at=datetime.combine(d[3], datetime.min.time()) + timedelta(hours=13)))
    db.commit()
    late = lambda x: datetime.combine(x, datetime.min.time()).replace(hour=22)      # noqa: E731
    ingest_email(db, u.id, mail(body([], status="none", date=d[0].isoformat()), "a", at=late(d[0])))
    ingest_email(db, u.id, mail(body([], status="no_reply", date=d[1].isoformat()), "b", at=late(d[1])))
    days = {x["date"]: x["status"] for x in client.get("/api/cash").json()["muse"]["days"]}
    # d[2]: no email though Gmail was checked since; d[3]: not checked late enough to say
    assert days == {d[0].isoformat(): "none", d[1].isoformat(): "no_reply", d[2].isoformat(): "missing"}


# ------------------------------------------------------------------ from Gmail to the ledger

def test_first_log_waits_for_your_yes_then_is_read(db, user):
    db.add(Integration(user_id=user.id, provider="google", encrypted_refresh_token=encrypt("refresh-xyz"),
                       status="connected", last_sync_at=datetime(2026, 12, 14, 12, 0), history_id="500"))
    db.commit()
    now = datetime(2026, 12, 15, 10, 0)
    msgs = [gmail_msg("c1", ME, body(), f"CASH-LOG {DAY}", datetime(2026, 12, 14, 22, 0)),
            gmail_msg("h1", ME, "Hi, how are you?", "Hi", datetime(2026, 12, 14, 22, 1))]
    fake = FakeGmail(msgs, history=["c1", "h1"])
    fake.list_messages = lambda q, page_token=None, max_results=100: fake.queries.append(q) or {"messages": []}
    sync_user(db, user, client=fake, now=now)
    sync_user(db, user, client=fake, now=now)
    assert ("h1", "full") not in fake.fetched and listed(db) == []
    assert muse.overview(db, user.id)["waiting"] == [ME]
    muse.link(db, user.id, ME)
    db.commit()
    fake.history = []
    sync_user(db, user, client=fake, now=now)
    assert spent(db) == 120 and muse.overview(db, user.id)["waiting"] == []
    sync_user(db, user, client=fake, now=now)
    assert spent(db) == 120


def test_search_covers_cash_logs():
    from app.ingestion.senders import gmail_query
    q = gmail_query(date(2026, 12, 1))
    assert '(from:muse.ai subject:"CASH-LOG")' in q and q.endswith("-subject:OTP after:2026/12/01")
