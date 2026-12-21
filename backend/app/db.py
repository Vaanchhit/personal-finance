import threading
from datetime import datetime
from importlib import import_module

from sqlalchemy import DateTime, create_engine, inspect, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from sqlalchemy.pool import NullPool
from sqlalchemy.types import TypeDecorator

from .config import get_settings


class LocalDateTime(TypeDecorator):
    """Stores timestamps as timestamptz in Postgres but always hands Python
    naive datetimes in the user's local timezone, so SQLite and Postgres behave
    the same and comparisons never mix aware/naive values."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect):
        if value is None:
            return None
        tz = get_settings().tz
        if value.tzinfo is None:
            value = value.replace(tzinfo=tz)
        return value if dialect.name == "postgresql" else value.astimezone(tz).replace(tzinfo=None)

    def process_result_value(self, value: datetime | None, dialect):
        if value is None:
            return None
        if value.tzinfo is not None:
            value = value.astimezone(get_settings().tz).replace(tzinfo=None)
        return value


class Base(DeclarativeBase):
    pass


def normalise_database_url(url: str) -> str:
    """Supabase shows postgres:// / postgresql:// URLs; SQLAlchemy needs the
    psycopg (v3) driver named explicitly."""
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


def _make_engine():
    s = get_settings()
    url = normalise_database_url(s.database_url)
    kwargs: dict = {"pool_pre_ping": True}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
    else:
        # Supabase's transaction pooler (port 6543) cannot use prepared statements.
        kwargs["connect_args"] = {"prepare_threshold": None}
        if s.is_serverless:
            kwargs["poolclass"] = NullPool   # each function instance is short-lived; the pooler pools
    return create_engine(url, **kwargs)


engine = _make_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

_boot_lock = threading.Lock()
_booted = False


def get_db():
    ensure_bootstrapped()
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def sqlite_add_missing_columns(eng=None) -> list[str]:
    """Local SQLite databases created by older versions get new nullable
    columns added in place (Postgres is migrated with supabase/migrations).
    Returns the columns added, as table.column."""
    eng = eng or engine
    insp = inspect(eng)
    added = []
    with eng.begin() as conn:
        for table in Base.metadata.sorted_tables:
            if not insp.has_table(table.name):
                continue
            have = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name in have:
                    continue
                ddl = col.type.compile(dialect=eng.dialect)
                conn.execute(text(f'ALTER TABLE "{table.name}" ADD COLUMN "{col.name}" {ddl}'))
                added.append(f"{table.name}.{col.name}")
    return added


def init_models() -> None:
    """Import the models so every table is registered on Base.metadata."""
    import_module(".models", __package__)


def init_db() -> None:
    """Create tables on SQLite (local use and tests), adding columns that newer
    versions introduced. Postgres is never touched here: the SQL files in
    supabase/migrations are authoritative there."""
    init_models()
    if engine.dialect.name == "sqlite":
        sqlite_add_missing_columns()
        Base.metadata.create_all(engine)


def ensure_bootstrapped() -> None:
    """Idempotent start-up work, run once per process. Serverless runtimes do
    not always deliver ASGI lifespan events, so the first request triggers it."""
    global _booted
    if _booted:
        return
    with _boot_lock:
        if _booted:
            return
        from .bootstrap import bootstrap
        init_db()
        with SessionLocal() as db:
            bootstrap(db)
            db.commit()
        _booted = True
