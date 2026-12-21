"""Proving you own a WhatsApp number before it can write to your ledger.

Settings → enter your number → the API shows a one-time code. You send
"LINK <code>" from that phone to the bot; the inbound message (signed by
Twilio / Meta) proves the number is yours, and only then does it become
users.whatsapp_number. Until verified, messages from the number are ignored."""
import hashlib
import re
import secrets
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..clock import now_local
from ..models import User
from ..sync import state

KEY = "whatsapp_link"
CODE_TTL = timedelta(minutes=30)
MAX_WRONG_CODES = 5        # wrong codes from the pending number before the code is cancelled
LINK = re.compile(r"^\s*link\s+(\d{6})\s*$", re.I)


def _hash(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()


def start(db: Session, user: User, number: str) -> str:
    """Begin linking `number`; returns the code to show the user (never stored in clear).
    A new code starts a new count of wrong guesses."""
    code = f"{secrets.randbelow(10 ** 6):06d}"
    user.whatsapp_pending_number = number
    user.whatsapp_link_code_hash = _hash(code)
    user.whatsapp_link_expires_at = now_local() + CODE_TTL
    state.put(db, user.id, KEY, {})
    return code


def clear(user: User) -> None:
    user.whatsapp_number = None
    clear_pending(user)


def clear_pending(user: User) -> None:
    user.whatsapp_pending_number = user.whatsapp_link_code_hash = user.whatsapp_link_expires_at = None


def try_link(db: Session, number: str, text: str) -> str | None:
    """Handle 'LINK 123456' from an unverified number. Returns the reply, or
    None when the message is not a link attempt."""
    m = LINK.match(text or "")
    if not m:
        return None
    pending = db.scalars(select(User).where(User.whatsapp_pending_number == number)).all()
    user = next((u for u in pending if u.whatsapp_link_code_hash == _hash(m.group(1))), None)
    if not user:
        for u in pending:   # guessing: count wrong codes, cancel the code after MAX_WRONG_CODES
            tries = state.get(db, u.id, KEY).get("wrong", 0) + 1
            state.put(db, u.id, KEY, {"wrong": tries})
            if tries >= MAX_WRONG_CODES:
                clear_pending(u)
                state.put(db, u.id, KEY, {})
                db.flush()
                return "Too many wrong codes. Get a new one in Ledger → Settings → WhatsApp."
        db.flush()
        return "That code isn't valid (or has expired). Get a new one in Ledger → Settings → WhatsApp."
    if not user.whatsapp_link_expires_at or user.whatsapp_link_expires_at < now_local():
        return "That code isn't valid (or has expired). Get a new one in Ledger → Settings → WhatsApp."
    owner = db.scalar(select(User).where(User.whatsapp_number == number, User.id != user.id))
    if owner:
        return "This number is already linked to another Ledger account."
    user.whatsapp_number = number
    clear_pending(user)
    state.put(db, user.id, KEY, {})
    db.flush()
    return ("Linked! Send me cash spends like '₹80 auto, ₹150 lunch' any time, and I'll check in now and then.")
