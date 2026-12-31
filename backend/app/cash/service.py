"""Cash capture: dashboard entries, the WhatsApp check-in conversation and
the adaptive reminder interval.

A reminder that gets no reply is recorded as 'no_response' — it is never
read as 'no cash was spent'; that period simply stays unknown."""
from datetime import date, datetime, timedelta
from statistics import median

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import flat
from ..models import CashEntry, ReminderHistory
from ..processing.ledger import add_manual
from .parser import CashItem, is_done, parse_items
from ..clock import now_local

DEFAULT_INTERVAL, MIN_INTERVAL, MAX_INTERVAL = 4.0, 2.0, 10.0
NO_RESPONSE_AFTER = timedelta(hours=24)


def record_items(db: Session, user_id, items: list[CashItem], spent_on: date, channel: str,
                 raw: str | None = None) -> list[CashEntry]:
    entries = []
    for it in items:
        when = datetime.combine(spent_on, now_local().time()).replace(microsecond=0)
        txn = add_manual(db, user_id, amount=it.amount, direction="debit", when=when,
                         description=f"Cash: {it.description}", source_type="cash" if channel == "dashboard" else "whatsapp",
                         payment_method="cash", category=it.category, subcategory=it.subcategory)
        flat.auto(db, txn)
        e = CashEntry(user_id=user_id, transaction_id=txn.id, description=it.description, amount=it.amount,
                      category=it.category, spent_on=spent_on, channel=channel, raw_message=raw)
        db.add(e)
        entries.append(e)
    db.flush()
    return entries


def _open_checkin(db: Session, user_id) -> ReminderHistory | None:
    return db.scalar(select(ReminderHistory).where(
        ReminderHistory.user_id == user_id,
        ReminderHistory.status.in_(("sent", "in_conversation"))).order_by(ReminderHistory.sent_at.desc()))


def handle_message(db: Session, user_id, text: str, now: datetime | None = None) -> str:
    """One turn of the cash conversation. Returns the reply to send."""
    now = now or now_local()
    checkin = _open_checkin(db, user_id)
    if is_done(text):
        if checkin:
            checkin.status, checkin.responded_at = "completed", checkin.responded_at or now
            db.flush()
        recorded = checkin.entries_recorded if checkin else 0
        return "Thanks — all noted." if recorded else "Got it — no cash payments since the last check-in."
    items = parse_items(text)
    if not items:
        return ("I couldn't find any amounts there. Try something like: ₹80 auto, ₹150 lunch and ₹40 chai. "
                "Or reply 'no' if there's nothing to add.")
    return record_conversation_items(db, user_id, items, now, raw=text)


def record_conversation_items(db: Session, user_id, items: list[CashItem], now: datetime, raw: str,
                              note: str | None = None) -> str:
    """Record items reported in the conversation and keep the check-in open."""
    record_items(db, user_id, items, now.date(), "whatsapp", raw=f"{note} {raw}" if note else raw)
    checkin = _open_checkin(db, user_id)
    if not checkin:   # user reported without being prompted
        checkin = ReminderHistory(user_id=user_id, sent_at=now, interval_days_used=current_interval(db, user_id),
                                  status="in_conversation", entries_recorded=0)
        db.add(checkin)
    checkin.status = "in_conversation"
    checkin.responded_at = checkin.responded_at or now
    checkin.entries_recorded += len(items)
    db.flush()
    total = sum(i.amount for i in items)
    lines = "\n".join(f"- {i.description.capitalize()}: ₹{i.amount:,.0f}" for i in items)
    return f"I've recorded ₹{total:,.0f}:\n{lines}\n\nAnything else?"


def current_interval(db: Session, user_id) -> float:
    """Adaptive interval: drift gradually (one-third of the way per check-in)
    toward the median gap between the user's actual cash reports."""
    history = db.scalars(select(ReminderHistory).where(ReminderHistory.user_id == user_id)
                         .order_by(ReminderHistory.sent_at)).all()
    interval = DEFAULT_INTERVAL
    report_dates = sorted({e.spent_on for e in db.scalars(select(CashEntry).where(
        CashEntry.user_id == user_id, CashEntry.channel == "whatsapp")).all()})
    gaps = [(b - a).days for a, b in zip(report_dates, report_dates[1:]) if (b - a).days > 0]
    if len(gaps) >= 3:
        target = min(MAX_INTERVAL, max(MIN_INTERVAL, median(gaps[-6:])))
        for _ in history[-6:]:
            interval += (target - interval) / 3
    # repeated silence: check in a little sooner rather than assume nothing was spent
    recent = history[-3:]
    if len(recent) == 3 and all(h.status == "no_response" for h in recent):
        interval = max(MIN_INTERVAL, interval - 1)
    return round(interval, 1)


def expire_unanswered(db: Session, user_id, now: datetime | None = None) -> int:
    now = now or now_local()
    n = 0
    for h in db.scalars(select(ReminderHistory).where(ReminderHistory.user_id == user_id,
                                                      ReminderHistory.status == "sent")).all():
        if now - h.sent_at > NO_RESPONSE_AFTER:
            h.status = "no_response"
            n += 1
    for h in db.scalars(select(ReminderHistory).where(ReminderHistory.user_id == user_id,
                                                      ReminderHistory.status == "in_conversation")).all():
        if h.responded_at and now - h.responded_at > NO_RESPONSE_AFTER:
            h.status = "completed"
    return n


def due_reminder(db: Session, user_id, now: datetime | None = None) -> dict:
    now = now or now_local()
    expire_unanswered(db, user_id, now)
    last = db.scalar(select(ReminderHistory).where(ReminderHistory.user_id == user_id)
                     .order_by(ReminderHistory.sent_at.desc()))
    interval = current_interval(db, user_id)
    next_at = (last.sent_at if last else now) + timedelta(days=interval)
    return {"interval_days": interval, "last_sent_at": last.sent_at.isoformat() if last else None,
            "next_due_at": next_at.isoformat(), "due": last is None or now >= next_at}


def send_reminder(db: Session, user_id, now: datetime | None = None) -> ReminderHistory:
    now = now or now_local()
    h = ReminderHistory(user_id=user_id, sent_at=now, interval_days_used=current_interval(db, user_id))
    db.add(h)
    db.flush()
    return h


REMINDER_TEXT = "Have you made any cash payments since our last check-in?"
