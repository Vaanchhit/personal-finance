"""The ledger's clock. All stored times are naive *local* times in
settings.timezone (Asia/Kolkata by default), whatever the server's own zone
is — Vercel and GitHub runners are UTC. Never call datetime.now() or
date.today() directly in app code; use these."""
from datetime import date, datetime

from .config import get_settings


def now_local() -> datetime:
    """Current wall-clock time in the ledger's timezone, naive."""
    return datetime.now(get_settings().tz).replace(tzinfo=None)


def today_local() -> date:
    return now_local().date()


def to_local(dt: datetime) -> datetime:
    """An aware datetime → naive local; a naive one is assumed local already."""
    return dt.astimezone(get_settings().tz).replace(tzinfo=None) if dt.tzinfo else dt
