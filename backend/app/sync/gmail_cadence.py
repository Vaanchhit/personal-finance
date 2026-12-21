"""Adaptive Gmail sync cadence.

Starts at once a day. After each sync the observed rate of new transactions
(smoothed) sets a target interval that aims for roughly TARGET_PER_SYNC new
transactions per sync, so busy periods sync more often and quiet ones less.
The interval moves halfway to the target each time, clamped to 2–24 hours.
The cron tick (every 30 minutes) only reads Gmail for users whose sync is due."""
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from ..ingestion.senders import gmail_query
from ..clock import now_local
from ..config import get_settings
from . import state

KEY = "gmail"
START_HOURS, MIN_HOURS, MAX_HOURS = 24.0, 2.0, 24.0
TARGET_PER_SYNC = 4


def status(db: Session, user_id, now: datetime | None = None) -> dict:
    now = now or now_local()
    s = state.get(db, user_id, KEY)
    interval = s.get("interval_hours", START_HOURS)
    last = datetime.fromisoformat(s["last_sync_at"]) if s.get("last_sync_at") else None
    next_due = last + timedelta(hours=interval) if last else now
    since = (datetime.fromisoformat(s["last_message_at"]) - timedelta(days=1)) if s.get("last_message_at") \
        else now - timedelta(days=get_settings().gmail_backfill_days)
    return {
        "due": last is None or now >= next_due,
        "interval_hours": interval,
        "last_sync_at": s.get("last_sync_at"),
        "next_due_at": next_due.isoformat(timespec="minutes"),
        "rate_per_day": s.get("rate_per_day"),
        "reason": s.get("reason", "First sync: starting with a daily cadence."),
        "history": s.get("history", [])[-10:],
        # overlap one day so nothing at the boundary is missed; dedup makes it safe
        "query": gmail_query(since.date()),
    }


def record_sync(db: Session, user_id, created: int, seen: int, newest_message_at: datetime | None,
                now: datetime | None = None) -> dict:
    now = now or now_local()
    s = state.get(db, user_id, KEY)
    interval = s.get("interval_hours", START_HOURS)
    last = datetime.fromisoformat(s["last_sync_at"]) if s.get("last_sync_at") else None
    first = last is None
    if not first:
        hours = max((now - last).total_seconds() / 3600, 1.0)
        rate = created / (hours / 24)
        prev = s.get("rate_per_day")
        rate = rate if prev is None else 0.5 * rate + 0.5 * prev
        target = min(MAX_HOURS, max(MIN_HOURS, TARGET_PER_SYNC / rate * 24)) if rate > 0 else MAX_HOURS
        new_interval = round(interval + (target - interval) / 2)
        new_interval = float(min(MAX_HOURS, max(MIN_HOURS, new_interval)))
        if new_interval < interval:
            reason = (f"About {rate:.1f} new transactions a day lately, so syncing every {new_interval:.0f}h "
                      f"(was {interval:.0f}h) to keep the ledger fresh.")
        elif new_interval > interval:
            reason = f"Quieter lately (~{rate:.1f}/day), so easing off to every {new_interval:.0f}h."
        else:
            reason = f"Steady at ~{rate:.1f} transactions/day; keeping a {new_interval:.0f}h cadence."
        s["rate_per_day"] = round(rate, 2)
        interval = new_interval
    else:
        reason = f"Initial backfill of the last {get_settings().gmail_backfill_days} days done; starting with a daily cadence."
    s["interval_hours"] = interval
    s["reason"] = reason
    s["last_sync_at"] = now.isoformat(timespec="seconds")
    if newest_message_at and (not s.get("last_message_at") or newest_message_at.isoformat() > s["last_message_at"]):
        s["last_message_at"] = newest_message_at.isoformat(timespec="seconds")
    s["history"] = (s.get("history", []) + [{"at": s["last_sync_at"], "seen": seen, "created": created,
                                             "interval_hours": interval}])[-30:]
    state.put(db, user_id, KEY, s)
    return status(db, user_id, now)
