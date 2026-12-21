"""Idempotent start-up work: the global merchant master, and one-time moves
of legacy single-user settings onto the owner's profile."""
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from .config import get_settings
from .models import Person, PersonIdentifier, User
from .seed_merchants import ensure_merchants


def _legacy_whatsapp_number(db: Session) -> None:
    """Older versions kept the owner's WhatsApp number in WHATSAPP_USER_NUMBER.
    With a single user and no number on the profile yet, copy it over."""
    legacy = get_settings().whatsapp_user_number.strip()
    if not legacy or db.scalar(select(func.count()).select_from(User)) != 1:
        return
    owner = db.scalar(select(User))
    if not owner.whatsapp_number:
        from .phones import normalise_phone
        owner.whatsapp_number = normalise_phone(legacy)


def _backfill_identifier_owner(db: Session) -> None:
    """Identifiers became per-user; rows from older local databases get the
    owner of their person (Postgres does this in migration 0003)."""
    db.execute(update(PersonIdentifier).where(PersonIdentifier.user_id.is_(None)).values(
        user_id=select(Person.user_id).where(Person.id == PersonIdentifier.person_id).scalar_subquery()))


def bootstrap(db: Session) -> None:
    ensure_merchants(db)
    _legacy_whatsapp_number(db)
    _backfill_identifier_owner(db)
