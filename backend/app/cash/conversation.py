"""The WhatsApp cash conversation for one user, whichever channel it arrives
on (Twilio webhook, polling fallback, Meta webhook, dashboard simulator).

Regex first (cash.parser); only a message it cannot read goes to the LLM
fallback, and only if one is configured. Messages are logged per user so the
24-hour free-form window can be honoured for check-ins."""
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from ..config import get_settings
from ..llm import extract as llm
from ..models import User
from ..sync import state
from . import service as cash
from . import twilio, whatsapp
from .parser import CashItem, categorise, is_done, parse_items
from ..clock import now_local

KEY = "whatsapp"
LOG_KEY = "whatsapp_log"
WINDOW = timedelta(hours=23)          # stay safely inside WhatsApp's 24h customer-service window


def already_handled(db: Session, user_id, message_id: str | None) -> bool:
    """Providers retry webhooks; remember recent message ids so a retry isn't recorded twice."""
    if not message_id:
        return False
    s = state.get(db, user_id, "whatsapp_seen")
    ids = s.get("ids", [])
    if message_id in ids:
        return True
    state.put(db, user_id, "whatsapp_seen", {"ids": (ids + [message_id])[-200:]})
    return False


def log_event(db: Session, user_id, entry: dict) -> None:
    log = state.get(db, user_id, LOG_KEY)
    log["items"] = (log.get("items", []) + [{"at": now_local().isoformat(timespec="seconds"), **entry}])[-50:]
    state.put(db, user_id, LOG_KEY, log)


def respond(db: Session, user_id, text: str, now: datetime | None = None) -> str:
    """One inbound message → the reply text. Records any cash it reports."""
    now = now or now_local()
    text = text.strip()
    if is_done(text) or parse_items(text):
        return cash.handle_message(db, user_id, text, now=now)
    x, how = llm.cash_message(db, user_id, text)
    if x and x.items:
        items = []
        for it in x.items:
            cat, sub = categorise(it.description)
            if cat == "Other" and it.category:
                cat = it.category
            items.append(CashItem(it.description.lower()[:60], round(it.amount, 2), cat, sub))
        return cash.record_conversation_items(db, user_id, items, now, raw=text, note=f"[llm:{how}]")
    if x and x.user_is_done:
        return cash.handle_message(db, user_id, "no", now=now)
    return cash.handle_message(db, user_id, text, now=now)   # the regex's "couldn't find amounts" help


def note_inbound(db: Session, user_id, at: datetime, text: str) -> None:
    s = state.get(db, user_id, KEY)
    s["last_inbound_at"] = at.isoformat(timespec="seconds")
    state.put(db, user_id, KEY, s)
    log_event(db, user_id, {"in": text[:500]})


def in_window(db: Session, user_id, now: datetime | None = None) -> bool:
    last = state.get(db, user_id, KEY).get("last_inbound_at")
    return bool(last) and (now or now_local()) - datetime.fromisoformat(last) < WINDOW


def send(db: Session, user: User, text: str | None = None, content_sid: str | None = None) -> dict:
    """Send to the user's own number through whichever transport is configured."""
    if not user.whatsapp_number:
        return {"ok": False, "error": "No WhatsApp number on your profile"}
    if twilio.configured():
        r = twilio.send(user.whatsapp_number, text, content_sid)
    elif whatsapp.configured() and text:
        r = {"ok": whatsapp.send_text(text, user.whatsapp_number)}
    else:
        r = {"ok": False, "error": "No WhatsApp transport configured"}
    log_event(db, user.id, {"out": text or f"[template {content_sid}]", "ok": r.get("ok"), "error": r.get("error")})
    return r


def send_checkin_if_due(db: Session, user: User, now: datetime | None = None) -> dict | None:
    """Cron: send the adaptive cash check-in when due. Inside the 24h window a
    free-form message is used; outside it, the approved template (if any)."""
    now = now or now_local()
    if not user.whatsapp_number or not (twilio.configured() or whatsapp.configured()):
        return None
    due = cash.due_reminder(db, user.id, now)
    if not due["due"]:
        return None
    content_sid = get_settings().twilio_checkin_content_sid
    if in_window(db, user.id, now):
        r = send(db, user, cash.REMINDER_TEXT)
    elif content_sid and twilio.configured():
        r = send(db, user, content_sid=content_sid)
    else:
        return {"ok": False, "skipped": "outside the 24h window and no TWILIO_CHECKIN_CONTENT_SID template"}
    if r.get("ok"):
        cash.send_reminder(db, user.id, now)
    return r


def poll(db: Session, user: User, now: datetime | None = None) -> dict:
    """TWILIO_MODE=poll fallback: read the user's replies from Twilio's message log."""
    from datetime import timezone
    if not twilio.configured() or not user.whatsapp_number:
        return {"configured": False}
    s = state.get(db, user.id, KEY)
    now_utc = datetime.now(timezone.utc)
    since = datetime.fromisoformat(s["cursor"]) if s.get("cursor") else now_utc - timedelta(days=2)
    done = set(s.get("processed", []))
    handled = []
    tz = get_settings().tz
    for m in twilio.inbound_since(user.whatsapp_number, since):
        if m["sid"] in done:
            continue
        local = m["sent_at"].astimezone(tz).replace(tzinfo=None)
        note_inbound(db, user.id, local, m["body"])
        reply = respond(db, user.id, m["body"], now=local)
        send(db, user, reply)
        handled.append({"sid": m["sid"], "reply": reply})
        done.add(m["sid"])
        s = state.get(db, user.id, KEY)
        s["cursor"] = m["sent_at"].isoformat()
    s["processed"] = list(done)[-200:]
    s["last_poll_at"] = now_utc.isoformat(timespec="seconds")
    state.put(db, user.id, KEY, s)
    return {"configured": True, "handled": handled}


def poll_link(db: Session, user: User) -> str | None:
    """TWILIO_MODE=poll: look for the 'LINK <code>' message from a pending number."""
    from datetime import timezone

    from . import linking
    if not twilio.configured() or not user.whatsapp_pending_number:
        return None
    since = datetime.now(timezone.utc) - linking.CODE_TTL
    for m in twilio.inbound_since(user.whatsapp_pending_number, since):
        if linking.LINK.match(m["body"] or ""):
            number = user.whatsapp_pending_number
            reply = linking.try_link(db, number, m["body"])
            if reply:
                twilio.send(number, reply)
                return reply
    return None
