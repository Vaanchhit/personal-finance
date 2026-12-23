"""Regressions for the final review's minors: timeouts are not message errors,
one sync per user at a time, a retried id gets one attempt per tick, and
smaller edges (history paging cap, LINK counter, error-exit bookkeeping)."""
from datetime import datetime, timedelta

import httpx
import pytest

from app.cash import linking
from app.ingestion import pipeline
from app.integrations import google
from app.models import EmailEvent, SyncState, Transaction
from app.sync import gmail_sync, state
from app.sync.gmail_sync import LEASE_KEY, RETRY_KEY, RUN_KEY, sync_user
from tests.test_gmail_sync import ALERT, FakeGmail, gmail_msg
from tests.test_rereview import connect, mk, real_client

NOW = datetime(2026, 12, 15, 10, 0)


def kotak(i):
    return gmail_msg(f"m{i}", "bankalerts@kotak.bank.in", ALERT.format(amt=100 + i, ref=f"2222222222{i:02d}"))


# ---------------------------------------------------------------- 1. timeouts are not message errors

def test_client_maps_budget_and_network_timeouts_to_google_timeout():
    from app import budget

    def slow(request):
        if request.url.path.endswith("/token"):
            return httpx.Response(200, json={"access_token": "a"})
        raise httpx.ReadTimeout("slow", request=request)
    c = google.GmailClient("x", http=httpx.Client(transport=httpx.MockTransport(slow)))
    with pytest.raises(google.GoogleTimeout):
        c.get_message("m0")
    import time
    with budget.deadline(time.monotonic() + 0.5):
        with pytest.raises(google.GoogleTimeout):
            google.GmailClient("x", http=httpx.Client(transport=httpx.MockTransport(slow))).get_message("m0")


class TimingOut(FakeGmail):
    def get_message(self, mid, fmt="full"):
        if mid == "m0":
            raise google.GoogleTimeout("time budget used up before a Gmail call")
        return super().get_message(mid, fmt)


def test_timeouts_never_count_against_the_message(db, user):
    connect(db, user, "400")
    fake = TimingOut([kotak(0), kotak(1)], history=["m0", "m1"])
    for _ in range(gmail_sync.MAX_FETCH_ERRORS + 2):
        r = sync_user(db, user, client=fake, now=NOW)
        assert r["status"] == "error" and r["timed_out"]
    run = state.get(db, user.id, RUN_KEY)
    assert run["pending"][0] == "m0" and not run.get("fetch_errors")        # still first, no strikes
    assert not state.get(db, user.id, RETRY_KEY).get("ids")


def test_fetch_errors_back_off_but_never_drop_the_id(db, user):
    connect(db, user, "400")
    c, calls = real_client(mk(1), history=[], fail_ids={"m0"})
    state.put(db, user.id, RETRY_KEY, {"ids": {"m0": {"fetch_errors": 5, "since": NOW.isoformat()}}})
    db.commit()
    sync_user(db, user, client=c, now=NOW + timedelta(hours=1))             # backoff not over: not fetched
    assert not any(p.endswith("/m0") for p in calls)
    r = sync_user(db, user, client=c, now=NOW + timedelta(hours=25))       # backoff (max 24 h) over: tried
    entry = state.get(db, user.id, RETRY_KEY)["ids"]["m0"]
    assert any(p.endswith("/m0") for p in calls) and entry["fetch_errors"] == 6 and r["retry_queue"] == 1


# ---------------------------------------------------------------- 2. one sync per user at a time

def test_second_sync_for_the_same_user_is_busy(db, user):
    connect(db, user, "400")
    token = state.acquire_lease(db, user.id, LEASE_KEY, gmail_sync.LEASE_SECONDS)
    assert token
    fake = FakeGmail([kotak(0)], history=["m0"])
    assert sync_user(db, user, client=fake, now=NOW) == {"status": "busy"}
    assert fake.fetched == [] and not state.get(db, user.id, RUN_KEY)
    state.release_lease(db, user.id, LEASE_KEY, token)
    assert sync_user(db, user, client=fake, now=NOW)["status"] == "ok"
    assert db.get(SyncState, (user.id, LEASE_KEY)) is None                   # released afterwards


def test_a_dead_holders_lease_expires(db, user):
    from app.clock import now_local
    connect(db, user, "400")
    assert state.acquire_lease(db, user.id, LEASE_KEY, gmail_sync.LEASE_SECONDS)
    row = db.get(SyncState, (user.id, LEASE_KEY))
    row.updated_at = now_local() - timedelta(seconds=gmail_sync.LEASE_SECONDS + 5)
    db.commit()
    assert sync_user(db, user, client=FakeGmail([kotak(0)], history=["m0"]), now=NOW)["status"] == "ok"


def test_lease_is_released_even_when_the_sync_raises(db, user, monkeypatch):
    connect(db, user, "400")
    monkeypatch.setattr(gmail_sync, "_sync_locked", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("bug")))
    with pytest.raises(RuntimeError):
        sync_user(db, user, client=FakeGmail([]), now=NOW)
    assert state.acquire_lease(db, user.id, LEASE_KEY, gmail_sync.LEASE_SECONDS)


# ---------------------------------------------------------------- 3. one attempt per id per tick

def test_retried_ids_get_one_attempt_per_tick(db, user):
    """Reviewer repro: unparseable mail that history keeps re-listing."""
    connect(db, user, "400")
    msgs = {f"u{k}": gmail_msg(f"u{k}", "alerts@hdfcbank.net", f"Gibberish Rs 5 notice {k} nothing parseable here")
            for k in range(15)}
    c, _ = real_client(msgs, history=list(msgs))
    now, previous = NOW, 0
    for tick in range(5):
        sync_user(db, user, client=c, now=now)
        attempts = {e.attempts for e in db.query(EmailEvent).all()}
        assert max(attempts) <= min(tick + 1, pipeline.MAX_ATTEMPTS) and max(attempts) - previous <= 1
        previous = max(attempts)
        now += timedelta(minutes=30)
    assert {e.attempts for e in db.query(EmailEvent).all()} == {pipeline.MAX_ATTEMPTS}


def test_backlog_processing_restarts_the_retry_wait(db, user, monkeypatch):
    monkeypatch.setattr(pipeline, "_parse_bank_alert", lambda *a: (None, None, None))
    connect(db, user, "400")
    state.put(db, user.id, RETRY_KEY, {"ids": {"m0": {"fetch_errors": 0, "since": (NOW - timedelta(hours=2)).isoformat()}}})
    db.commit()
    c, _ = real_client(mk(1), history=["m0"])
    r = sync_user(db, user, client=c, now=NOW)
    assert r["retried"] == 0                                                  # tried via the backlog only
    assert state.get(db, user.id, RETRY_KEY)["ids"]["m0"]["since"] == NOW.isoformat()
    assert db.query(EmailEvent).one().attempts == 1


# ---------------------------------------------------------------- 4. small items

class EndlessHistory(FakeGmail):
    def __init__(self):
        super().__init__([])
        self.pages = 0

    def list_history(self, start, page_token=None):
        self.pages += 1
        n = self.pages
        return {"history": [{"messagesAdded": [{"message": {"id": f"h{n}-{k}"}}]} for k in range(3)],
                "historyId": "900", "nextPageToken": str(n)}


def test_history_paging_stops_once_past_the_cap(db, user, monkeypatch):
    monkeypatch.setattr(gmail_sync, "MAX_BACKLOG", 4)
    connect(db, user, "400")
    fake = EndlessHistory()
    r = sync_user(db, user, client=fake, now=NOW)
    assert fake.pages == 2 and r["mode"] == "query" and "sender-filtered" in r["notice"]


def test_new_link_code_resets_the_wrong_guess_counter(db, user):
    linking.start(db, user, "+919800000002")
    for _ in range(linking.MAX_WRONG_CODES - 1):
        linking.try_link(db, "+919800000002", "LINK 000001")
    code = linking.start(db, user, "+919800000002")           # fresh code: counter back to zero
    wrong = "000001" if code != "000001" else "000002"
    assert "Too many" not in linking.try_link(db, "+919800000002", f"LINK {wrong}")
    db.refresh(user)
    assert user.whatsapp_pending_number == "+919800000002"


class FailsOnSecond(FakeGmail):
    def get_message(self, mid, fmt="full"):
        if mid == "m1":
            raise google.GoogleError("Gmail API failed (503)")
        return super().get_message(mid, fmt)


def test_error_exit_keeps_this_ticks_counts_and_runs_matching(db, user, monkeypatch):
    jobs = []
    monkeypatch.setattr(gmail_sync, "run_post_ingest_jobs", lambda db_, uid: jobs.append(uid))
    connect(db, user, "400")
    r = sync_user(db, user, client=FailsOnSecond([kotak(0), kotak(1)], history=["m0", "m1"]), now=NOW)
    run = state.get(db, user.id, RUN_KEY)
    assert r["status"] == "error" and r["created"] == 1
    assert run["created"] == 1 and run["seen"] == 1 and run["pending"] == ["m1"] and jobs == [user.id]
    assert db.query(Transaction).count() == 1
