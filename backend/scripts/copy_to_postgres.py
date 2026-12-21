"""Copy a local SQLite ledger into an empty Supabase database, once, when you
move to the hosted setup. Nothing is deleted from the source.

    cd backend
    python -m scripts.copy_to_postgres --source sqlite:///./ledger.db \
        --target "postgresql://postgres.<ref>:<password>@aws-0-<region>.pooler.supabase.com:5432/postgres" \
        --owner-email you@example.com

Run the SQL migrations in supabase/migrations on the target first. The target
must have no users yet. --owner-email is written onto the (single) local user
so that your first Supabase sign-in with that email claims the copied data."""
import argparse
import sys

from sqlalchemy import create_engine, func, inspect, select

from app.db import Base, init_models, normalise_database_url

BATCH = 500


def copy(source_url: str, target_url: str, owner_email: str | None = None) -> dict:
    init_models()
    src = create_engine(normalise_database_url(source_url))
    dst_url = normalise_database_url(target_url)
    dst = create_engine(dst_url, **({"connect_args": {"prepare_threshold": None}} if "+psycopg" in dst_url else {}))
    users = Base.metadata.tables["users"]
    with src.connect() as s:
        n_users = s.scalar(select(func.count()).select_from(users))
    if owner_email and n_users != 1:
        raise SystemExit(f"--owner-email needs exactly one local user, found {n_users}")
    counts: dict[str, int] = {}
    with src.connect() as s, dst.begin() as d:
        if d.scalar(select(func.count()).select_from(users)):
            raise SystemExit("The target already has users; refusing to copy over existing data.")
        d.execute(Base.metadata.tables["merchants"].delete())   # global seed rows; the source has its own copy
        for table in Base.metadata.sorted_tables:
            insp = inspect(src)
            src_cols = {c["name"] for c in insp.get_columns(table.name)} if insp.has_table(table.name) else set()
            if not src_cols:
                continue
            cols = [c for c in table.columns if c.name in src_cols]
            result = s.execute(select(*cols))
            total = 0
            while rows := result.fetchmany(BATCH):
                payload = [dict(r._mapping) for r in rows]
                if table.name == "users" and owner_email:
                    for p in payload:
                        p["email"] = p.get("email") or owner_email.strip().lower()
                d.execute(table.insert(), payload)
                total += len(payload)
            counts[table.name] = total
    return counts


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--source", required=True)
    ap.add_argument("--target", required=True)
    ap.add_argument("--owner-email")
    a = ap.parse_args(argv)
    counts = copy(a.source, a.target, a.owner_email)
    for name, n in counts.items():
        print(f"{name:24} {n}")


if __name__ == "__main__":
    sys.exit(main())
