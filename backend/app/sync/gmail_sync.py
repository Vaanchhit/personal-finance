"""Gmail sync for one user, without Claude. Resumable across cron ticks.

A sync is a *backlog run*: first the candidate message ids are listed, then
they are fetched and ingested a bounded number per tick. Progress lives in
sync_state["gmail_run"], so a run cut short by the per-sync cap or the
function's time budget continues on the next tick. The mailbox cursor
(integrations.history_id) only moves once a run has drained completely, so
no mail is ever skipped.

  first sync / expired history   messages.list with the sender allow-list
                                 query and after:<date>, paged (pageToken is
                                 persisted); the mailbox historyId is captured
                                 *before* listing so nothing slips between
  incremental                    history.list(startHistoryId) → new ids →
                                 headers only (From) → full fetch only for
                                 allowed senders
Each id leaves the backlog once handled — ingested, skipped as another
sender's mail, or gone (deleted since it was listed: Gmail answers 404) — so
no id is paid for twice and one bad id never blocks the rest. A transient
error on one message stops the tick and keeps the backlog for the next."""
import logging
import time
from datetime import datetime, timedelta

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..clock import now_local
from ..config import get_settings
from ..crypto import decrypt
from ..ingestion.parsers import PARSER_VERSION
from ..ingestion.parsers.orders import ORDER_DOMAINS
from ..ingestion.pipeline import MAX_ATTEMPTS, ingest_email, run_post_ingest_jobs
from ..cash import muse
from ..ingestion.senders import gmail_query, is_bank, is_wanted, unread_bank
from ..integrations import google
from ..models import EmailEvent, Integration, User
from . import gmail_cadence, state

log = logging.getLogger(__name__)

RUN_KEY = "gmail_run"
RETRY_KEY = "gmail_retry"
NOTICE_KEY = "gmail_notice"
MAX_FETCH_ERRORS = 3                 # Gmail errors on one message before it leaves the backlog for the retry list
RETRY_AFTER = timedelta(minutes=25)  # a failed message is retried on a later tick, not the same one
RETRIES_PER_TICK = 10
PARSER_KEY = "parsers"
UNREAD_BANKS_KEY = "unread_banks"    # {domain: emails seen} for banks that are not on the sender list
REREADS_PER_TICK = 40
MAX_RETRY_BACKOFF = timedelta(hours=24)
LEASE_KEY = "gmail_lock"
LEASE_SECONDS = 120                  # longer than any sync call (tick budget 45 s); expires if the holder dies
MAX_LIST_PAGES_PER_TICK = 20
MAX_BACKLOG = 5000


def integration_for(db: Session, user_id) -> Integration | None:
    return db.scalar(select(Integration).where(Integration.user_id == user_id, Integration.provider == "google"))


def client_for(integ: Integration) -> google.GmailClient:
    return google.GmailClient(decrypt(integ.encrypted_refresh_token))


def _known_ids(db: Session, user_id, ids: list[str]) -> set[str]:
    """Ids already handled: anything ingested, plus failures out of retries."""
    if not ids:
        return set()
    known: set[str] = set()
    for i in range(0, len(ids), 500):
        known |= set(db.scalars(select(EmailEvent.message_id).where(
            EmailEvent.user_id == user_id, EmailEvent.provider == "gmail", EmailEvent.message_id.in_(ids[i:i + 500]),
            or_(EmailEvent.status != "failed", EmailEvent.attempts >= MAX_ATTEMPTS))).all())
    return known


def _start_run(db: Session, user: User, integ: Integration, client, now: datetime) -> dict:
    """Decide what this run must cover; history ids are cheap, so list them all now."""
    s = get_settings()
    notice = None
    parsers = state.get(db, user.id, PARSER_KEY)
    if relist := parsers.pop("relist", False):
        integ.history_id = None
        state.put(db, user.id, PARSER_KEY, parsers)
    if integ.history_id:
        ids, token, latest = [], None, None
        try:
            while True:
                page = client.list_history(integ.history_id, token)
                latest = page.get("historyId", latest)
                for h in page.get("history", []):
                    for added in h.get("messagesAdded", []):
                        mid = added.get("message", {}).get("id")
                        if mid:
                            ids.append(mid)
                token = page.get("nextPageToken")
                ids = list(dict.fromkeys(ids))
                if not token or len(ids) > MAX_BACKLOG:   # past the cap: stop paging, use the sender query
                    break
            if len(ids) <= MAX_BACKLOG:
                return {"mode": "history", "pending": ids, "target_history": latest or integ.history_id,
                        "listing_done": True}
            # Too much new mail to hold as one id list: switch to the sender-filtered listing below,
            # which pages through only allowed senders and loses nothing.
            notice = (f"more than {MAX_BACKLOG} new messages since the last sync; "
                      "switched to a sender-filtered catch-up")
            log.warning("gmail history overflow for user %s: %s", user.id, notice)
        except google.HistoryExpired:
            notice = "Gmail's change history had expired; caught up with a sender-filtered listing"
        integ.history_id = None
    cad = state.get(db, user.id, gmail_cadence.KEY)
    since = (datetime.fromisoformat(cad["last_message_at"]) - timedelta(days=1)) if cad.get("last_message_at") and not relist \
        else now - timedelta(days=s.gmail_backfill_days)
    return {"mode": "query", "pending": [], "query": gmail_query(since.date()), "page_token": None,
            "target_history": str(client.profile().get("historyId") or ""), "listing_done": False,
            "notice": notice}


def _list_query_pages(client, run: dict, deadline: float | None) -> None:
    """List more ids while the backlog has room. The page token is kept, so
    listing continues once the backlog drains: the cap bounds memory, not mail."""
    for _ in range(MAX_LIST_PAGES_PER_TICK):
        if run["listing_done"] or len(run["pending"]) >= MAX_BACKLOG or _out_of_time(deadline):
            return
        page = client.list_messages(run["query"], run.get("page_token"), max_results=100)
        run["pending"] = list(dict.fromkeys(run["pending"] + [m["id"] for m in page.get("messages", [])]))
        run["page_token"] = page.get("nextPageToken")
        run["listing_done"] = not run["page_token"]


def _out_of_time(deadline: float | None, margin: float = 3.0) -> bool:
    return bool(deadline and time.monotonic() > deadline - margin)


# ---------------------------------------------------------------- retry list
# Messages whose ingest failed (e.g. the LLM was briefly down) or that Gmail
# would not serve are re-fetched on later ticks — in history mode they would
# never be listed again otherwise. Each entry: {"fetch_errors": n, "since": iso}.

def _retry_add(retry: dict, mid: str, now: datetime, fetch_error: bool = False) -> None:
    """Put `mid` on the retry list, or restart its wait if it is already there."""
    e = retry.setdefault(mid, {"fetch_errors": 0})
    e["since"] = now.isoformat()
    if fetch_error:
        e["fetch_errors"] += 1


def _queue_rereads(db: Session, user_id, retry: dict) -> None:
    """After a parser learned a new layout: put bank emails that were skipped or
    never understood, and ride receipts that were never understood, back on the
    retry list, once per version."""
    if state.get(db, user_id, PARSER_KEY).get("version") == PARSER_VERSION:
        return
    for ev in db.scalars(select(EmailEvent).where(
            EmailEvent.user_id == user_id, EmailEvent.provider == "gmail",
            EmailEvent.status.in_(("ignored", "failed")))).all():
        if is_bank(ev.sender or "") or (ev.status == "failed" and ev.message_kind == "receipt"):
            retry[ev.message_id] = {"fetch_errors": 0, "since": datetime.min.isoformat(), "reread": True}
    # the sender list may have grown too: list the backfill period once more (known ids are skipped)
    integ = integration_for(db, user_id)
    state.put(db, user_id, PARSER_KEY, {"version": PARSER_VERSION, "relist": bool(integ and integ.last_sync_at)})


def _retry_due(e: dict, now: datetime) -> bool:
    """Ingest failures wait RETRY_AFTER; repeated fetch errors back off exponentially (up to a day).
    An id is never dropped for fetch errors alone."""
    wait = min(RETRY_AFTER * (2 ** max(0, e.get("fetch_errors", 0) - 1)), MAX_RETRY_BACKOFF)
    return datetime.fromisoformat(e["since"]) <= now - wait


def _process_retries(db: Session, user: User, client, retry: dict, now: datetime, deadline: float | None,
                     stats: dict, done: set) -> None:
    ready = [m for m, e in retry.items() if m not in done and _retry_due(e, now)]
    due = ([m for m in ready if not retry[m].get("reread")][:RETRIES_PER_TICK]
           + [m for m in ready if retry[m].get("reread")][:REREADS_PER_TICK])
    for mid in due:
        if _out_of_time(deadline):
            return
        done.add(mid)            # at most one attempt per id per tick
        ev = db.scalar(select(EmailEvent).where(EmailEvent.user_id == user.id, EmailEvent.provider == "gmail",
                                                EmailEvent.message_id == mid))
        reread = retry[mid].get("reread") and ev and ev.status in ("ignored", "failed")
        if ev and not reread and (ev.status != "failed" or (ev.attempts or 1) >= MAX_ATTEMPTS):
            retry.pop(mid)          # handled since, or out of attempts
            continue
        try:
            raw = client.get_message(mid, "full")
        except google.MessageGone:
            retry.pop(mid)
            continue
        except (google.AuthRevoked, google.GoogleTimeout):
            raise                   # stop the tick; says nothing about this message
        except google.GoogleError as exc:
            _retry_add(retry, mid, now, fetch_error=True)
            log.warning("gmail message %s still unavailable (%s fetch errors): %s",
                        mid, retry[mid]["fetch_errors"], exc)
            continue
        if reread:                  # open the finished event again, for one fresh set of attempts
            ev.status, ev.attempts = "failed", 0
            db.flush()
            retry[mid].pop("reread")
        r = _ingest_raw(db, user, raw, stats)
        if r is None or r.get("status") != "failed":
            retry.pop(mid)
        else:
            _retry_add(retry, mid, now)
        stats["retried"] += 1


def _ingest_raw(db: Session, user: User, raw: dict, stats: dict) -> dict | None:
    """Ingest one fetched message; never raises. None = not from an allowed sender."""
    sender = google.sender_address(google.headers_of(raw).get("from", ""))
    if not is_wanted(sender, google.headers_of(raw).get("subject", "")):
        stats["skipped_other_senders"] += 1
        return None
    msg = google.to_email_message(raw, prefer_html=any(sender.endswith(d) for d in ORDER_DOMAINS))
    try:
        r = ingest_email(db, user.id, msg, defer_jobs=True)
    except Exception as exc:   # a parser bug on one email must not stop the sync
        db.rollback()
        log.exception("ingest of gmail message %s failed", raw.get("id"))
        r = {"status": "failed", "error": str(exc)[:200]}
    stats["seen"] += 1
    if r.get("created") or r.get("order_id"):
        stats["created"] += 1
    if not stats.get("newest") or msg.received_at.isoformat() > stats["newest"]:
        stats["newest"] = msg.received_at.isoformat()
    return r


def sync_user(db: Session, user: User, client: google.GmailClient | None = None,
              now: datetime | None = None, deadline: float | None = None) -> dict:
    """Advance this user's Gmail backlog run. Commits as it goes. Only one sync
    per user runs at a time (cron, push and "Sync now" can overlap): a second
    caller gets status "busy" and the running one carries on."""
    integ = integration_for(db, user.id)
    if not integ or integ.status == "revoked" or not integ.encrypted_refresh_token:
        return {"status": "not_connected"}
    user_id = user.id
    lease = state.acquire_lease(db, user_id, LEASE_KEY, LEASE_SECONDS)
    if not lease:
        return {"status": "busy"}
    try:
        return _sync_locked(db, user, client, now or now_local(), deadline)
    finally:
        try:
            db.rollback()
            state.release_lease(db, user_id, LEASE_KEY, lease)
        except Exception:   # an unreleased lease simply expires
            log.exception("could not release the gmail sync lease")


def _sync_locked(db: Session, user: User, client, now: datetime, deadline: float | None) -> dict:
    s = get_settings()
    integ = integration_for(db, user.id)
    client = client or client_for(integ)
    run = state.get(db, user.id, RUN_KEY)
    retry = dict(state.get(db, user.id, RETRY_KEY).get("ids", {}))
    stats = {"seen": 0, "created": 0, "skipped_other_senders": 0, "gone": 0, "failed": 0, "retried": 0,
             "newest": None}
    _queue_rereads(db, user.id, retry)
    for mid in muse.take_rereads(db, user.id):      # cash logs that waited for their address to be confirmed
        retry[mid] = {"fetch_errors": 0, "since": datetime.min.isoformat(), "reread": True}
    known: set = set()
    unread = state.get(db, user.id, UNREAD_BANKS_KEY)
    done: set = set()     # ids already tried this tick: never tried twice in one tick

    def fold_stats():
        if not run.get("mode"):
            return
        run["created"] += stats["created"]
        run["seen"] += stats["seen"]
        if stats["newest"] and (not run.get("newest") or stats["newest"] > run["newest"]):
            run["newest"] = stats["newest"]

    def save_progress():
        state.put(db, user.id, RUN_KEY, run if run.get("mode") else {})
        state.put(db, user.id, RETRY_KEY, {"ids": retry})
        state.put(db, user.id, UNREAD_BANKS_KEY, unread)

    try:
        if not run.get("mode"):
            run = {**_start_run(db, user, integ, client, now), "created": 0, "seen": 0, "newest": None,
                   "fetch_errors": {}}
        if run["mode"] == "query":
            _list_query_pages(client, run, deadline)
        known = _known_ids(db, user.id, run["pending"])
        run["pending"] = [m for m in run["pending"] if m not in known]
        processed, stopped = 0, None
        while run["pending"] or (run["mode"] == "query" and not run["listing_done"]):
            if not run["pending"]:          # backlog drained: list the next pages
                _list_query_pages(client, run, deadline)
                if not run["pending"]:
                    break
                continue
            if processed >= s.gmail_max_messages_per_sync:
                stopped = "cap"
                break
            if _out_of_time(deadline):
                stopped = "time"
                break
            mid = run["pending"][0]
            processed += 1
            try:
                if run["mode"] == "history":   # whole-mailbox history: check the sender before reading the body
                    meta = client.get_message(mid, "metadata")
                    sender = google.sender_address(google.headers_of(meta).get("from", ""))
                    if not is_wanted(sender, google.headers_of(meta).get("subject", "")):
                        if domain := unread_bank(sender):
                            unread[domain] = unread.get(domain, 0) + 1
                        stats["skipped_other_senders"] += 1
                        run["pending"].pop(0)
                        continue
                raw = client.get_message(mid, "full")
            except google.MessageGone:
                stats["gone"] += 1
                run["pending"].pop(0)
                continue
            except (google.AuthRevoked, google.GoogleTimeout):
                raise   # out of time / access gone: stop the tick, no error counted against this message
            except google.GoogleError as exc:
                # Gmail failed on this one message: retry it a few ticks, then move it to the retry list
                errors = run.setdefault("fetch_errors", {})
                errors[mid] = errors.get(mid, 0) + 1
                if errors[mid] < MAX_FETCH_ERRORS:
                    raise
                log.warning("gmail message %s moved to the retry list after %s errors: %s", mid, errors[mid], exc)
                errors.pop(mid)
                run["pending"].pop(0)
                _retry_add(retry, mid, now, fetch_error=True)
                continue
            run["pending"].pop(0)
            done.add(mid)
            r = _ingest_raw(db, user, raw, stats)
            if r and r.get("status") == "failed":
                stats["failed"] += 1
                _retry_add(retry, mid, now)      # (re)starts its wait, also if it was already listed
            elif mid in retry:
                retry.pop(mid)
        if not _out_of_time(deadline):
            _process_retries(db, user, client, retry, now, deadline, stats, done)
        fold_stats()
        complete = not run["pending"] and run.get("listing_done")
        mode = run["mode"]
        if stats["created"]:
            run_post_ingest_jobs(db, user.id)
        integ.status, integ.last_error, integ.last_sync_at = "connected", None, now
        notice = run.get("notice")
        if notice:
            state.put(db, user.id, NOTICE_KEY, {"notice": notice, "at": now.isoformat()})
        if complete:
            if run.get("target_history"):
                integ.history_id = str(run["target_history"])
            newest = datetime.fromisoformat(run["newest"]) if run.get("newest") else None
            next_due = gmail_cadence.record_sync(db, user.id, run["created"], run["seen"], newest, now)["next_due_at"]
            run = {}
        else:   # resume on the next tick, from exactly here
            next_due = "now"
        save_progress()
        db.commit()
        return {"status": "ok", "mode": mode,
                "complete": bool(complete), "remaining": len((run or {}).get("pending", [])), "stopped": stopped,
                "truncated": not complete, "already_known": len(known), "notice": notice,
                "retry_queue": len(retry), "next_due_at": next_due,
                **{k: v for k, v in stats.items() if k != "newest"}}
    except google.AuthRevoked as exc:
        db.rollback()
        integ = integration_for(db, user.id)
        integ.status, integ.last_error = "error", str(exc)
        db.commit()
        return {"status": "auth_error", "error": str(exc)}
    except google.GoogleError as exc:
        # keep whatever progress was made (ingested mail is already committed); the message
        # being fetched stays first in the backlog
        db.rollback()
        fold_stats()
        if stats["created"]:
            run_post_ingest_jobs(db, user.id)
        save_progress()
        integ = integration_for(db, user.id)
        integ.last_error = str(exc)[:500]
        db.commit()
        return {"status": "error", "error": str(exc)[:300], "timed_out": isinstance(exc, google.GoogleTimeout),
                **{k: v for k, v in stats.items() if k != "newest"}}


def run_in_progress(db: Session, user_id) -> bool:
    return bool(state.get(db, user_id, RUN_KEY).get("mode"))


def renew_watch(db: Session, integ: Integration, client: google.GmailClient | None = None) -> bool:
    """Gmail push (optional): re-register users.watch before it lapses (7 days)."""
    topic = get_settings().gmail_pubsub_topic
    if not topic or integ.status != "connected":
        return False
    if integ.watch_expires_at and integ.watch_expires_at > now_local() + timedelta(days=1):
        return False
    resp = (client or client_for(integ)).watch(topic)
    if resp.get("expiration"):
        integ.watch_expires_at = datetime.fromtimestamp(int(resp["expiration"]) / 1000, get_settings().tz) \
            .replace(tzinfo=None)
    return True
