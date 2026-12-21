from sqlalchemy.orm import Session

from ..models import SyncState


def get(db: Session, user_id, key: str) -> dict:
    row = db.get(SyncState, (user_id, key))
    return dict(row.value) if row else {}


def put(db: Session, user_id, key: str, value: dict) -> None:
    row = db.get(SyncState, (user_id, key))
    if row:
        row.value = value
    else:
        db.add(SyncState(user_id=user_id, key=key, value=value))
    db.flush()


# ---------------------------------------------------------------- leases
# A per-user lock that works on SQLite and through Supabase's transaction
# pooler (where session-level advisory locks are unsafe: consecutive
# statements may run on different server connections). The lease is a
# sync_state row whose updated_at is its start; it is taken by an atomic
# UPDATE … WHERE updated_at < cutoff (or the INSERT of a new row, guarded by
# the primary key) and expires by itself if its holder dies.

def acquire_lease(db: Session, user_id, key: str, seconds: float) -> str | None:
    """Take the lease and commit; returns its token, or None when someone holds it."""
    import secrets
    from datetime import timedelta

    from sqlalchemy import select, text, update
    from sqlalchemy.exc import IntegrityError

    from ..clock import now_local
    token = secrets.token_hex(8)
    now = now_local()
    if db.get_bind().dialect.name == "postgresql":
        # serialise concurrent acquirers of this lease (released at commit)
        db.execute(text("select pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": f"{user_id}:{key}"})
    taken = db.execute(update(SyncState).where(
        SyncState.user_id == user_id, SyncState.key == key,
        SyncState.updated_at < now - timedelta(seconds=seconds)).values(value={"token": token}, updated_at=now)
        .execution_options(synchronize_session=False)).rowcount
    if not taken:
        if db.execute(select(SyncState.key).where(SyncState.user_id == user_id, SyncState.key == key)).first():
            db.rollback()
            return None
        db.add(SyncState(user_id=user_id, key=key, value={"token": token}, updated_at=now))
    try:
        db.commit()
    except IntegrityError:   # another process inserted it first
        db.rollback()
        return None
    return token


def release_lease(db: Session, user_id, key: str, token: str) -> None:
    from sqlalchemy import delete, select
    value = db.execute(select(SyncState.value).where(SyncState.user_id == user_id, SyncState.key == key)).scalar()
    if value and value.get("token") == token:
        db.execute(delete(SyncState).where(SyncState.user_id == user_id, SyncState.key == key)
                   .execution_options(synchronize_session=False))
        db.commit()
