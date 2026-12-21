"""The scheduled heartbeat. GitHub Actions calls POST /api/cron/tick every 30
minutes; for each user this:

  1. syncs Gmail if the adaptive cadence says a sync is due (and renews the
     optional push watch)
  2. polls Twilio for replies, only in TWILIO_MODE=poll
  3. runs the background jobs (receipt + order matching, subscription
     detection, insights, check-in expiry) when there is new data or every 6h
  4. sends the WhatsApp cash check-in if it is due

Work is bounded by a time budget so a serverless function never times out;
users not reached are picked up by the next tick."""
import logging
import time
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..cash import conversation
from ..cash import service as cash
from .. import budget
from ..config import get_settings
from ..intelligence import insights as I
from ..integrations import google
from ..matching.orders import run_order_matching
from ..matching.receipts import run_matching
from ..models import User
from ..subscriptions.detector import detect
from . import gmail_cadence, state
from .gmail_sync import integration_for, renew_watch, run_in_progress, sync_user
from ..clock import now_local

log = logging.getLogger(__name__)
JOBS_EVERY = timedelta(hours=6)


def run_jobs(db: Session, user_id) -> dict:
    out = {"receipts": run_matching(db, user_id), "orders": run_order_matching(db, user_id),
           "subscriptions": detect(db, user_id)}
    out["insights"] = len(I.generate(db, user_id))
    out["reminders_expired"] = cash.expire_unanswered(db, user_id)
    s = state.get(db, user_id, "jobs")
    s["last_run_at"] = now_local().isoformat(timespec="seconds")
    state.put(db, user_id, "jobs", s)
    return out


def _jobs_due(db: Session, user_id, now: datetime) -> bool:
    last = state.get(db, user_id, "jobs").get("last_run_at")
    return not last or now - datetime.fromisoformat(last) >= JOBS_EVERY


def tick_user(db: Session, user: User, now: datetime, deadline: float) -> dict:
    out: dict = {}
    new_data = False
    integ = integration_for(db, user.id)
    if integ and integ.status == "connected" and google.configured():
        if run_in_progress(db, user.id) or gmail_cadence.status(db, user.id, now)["due"]:
            out["gmail"] = sync_user(db, user, now=now, deadline=deadline)
            new_data = out["gmail"].get("created", 0) > 0
        if get_settings().gmail_pubsub_topic:
            try:
                out["gmail_watch_renewed"] = renew_watch(db, integ)
            except google.GoogleError as exc:
                out["gmail_watch_error"] = str(exc)[:200]
    if get_settings().twilio_mode == "poll" and user.whatsapp_pending_number:
        out["whatsapp_link"] = conversation.poll_link(db, user)
    if get_settings().twilio_mode == "poll" and user.whatsapp_number:
        out["whatsapp_poll"] = conversation.poll(db, user, now)
        new_data = new_data or bool(out["whatsapp_poll"].get("handled"))
    if new_data or _jobs_due(db, user.id, now):
        out["jobs"] = run_jobs(db, user.id)
    checkin = conversation.send_checkin_if_due(db, user, now)
    if checkin is not None:
        out["checkin"] = {k: v for k, v in checkin.items() if k in ("ok", "skipped", "error")}
    db.commit()
    return out


MAX_BUDGET_SECONDS = 45.0   # Vercel maxDuration is 60 s (backend/vercel.json); keep a margin


def tick(db: Session, now: datetime | None = None, budget_seconds: float = 40.0) -> dict:
    now = now or now_local()
    started = time.monotonic()
    deadline = started + min(budget_seconds, MAX_BUDGET_SECONDS)
    users = list(db.scalars(select(User).order_by(User.created_at)).all())
    if users:   # rotate the starting user each tick so a slow user can't starve the ones after it
        k = int(now.timestamp() // 1800) % len(users)
        users = users[k:] + users[:k]
    results, skipped = {}, 0
    for user in users:
        if time.monotonic() > deadline - 5:
            skipped += 1
            continue
        try:
            with budget.deadline(deadline):
                results[str(user.id)] = tick_user(db, user, now, deadline)
        except Exception as exc:   # one user's failure must not stop the others
            db.rollback()
            log.exception("cron tick failed for a user")
            results[str(user.id)] = {"error": f"{exc.__class__.__name__}: {str(exc)[:200]}"}
    return {"at": now.isoformat(timespec="seconds"), "users": len(users), "skipped_for_time": skipped,
            "seconds": round(time.monotonic() - started, 1), "results": results}
