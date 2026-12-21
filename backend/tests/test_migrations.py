"""Schema: models create cleanly on SQLite, old local databases are upgraded in
place, and every table/column in the models exists in the Postgres migrations
with row-level security on."""
import re
from pathlib import Path

from sqlalchemy import create_engine, inspect, text

from app.db import Base, sqlite_add_missing_columns

MIGRATIONS = Path(__file__).resolve().parents[2] / "supabase" / "migrations"
SQL = "\n".join(p.read_text() for p in sorted(MIGRATIONS.glob("*.sql"))).lower()


def test_models_create_on_fresh_sqlite(tmp_path):
    eng = create_engine(f"sqlite:///{tmp_path / 'fresh.db'}")
    Base.metadata.create_all(eng)
    tables = set(inspect(eng).get_table_names())
    assert {"orders", "order_items", "api_tokens", "integrations", "llm_calls", "llm_cache",
            "learned_templates"} <= tables


def test_old_sqlite_database_gets_new_columns(tmp_path):
    eng = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with eng.begin() as conn:   # tables as an earlier version created them
        conn.execute(text("CREATE TABLE users (id CHAR(32) PRIMARY KEY, auth_user_id CHAR(32), display_name VARCHAR, "
                          "created_at DATETIME)"))
        conn.execute(text("CREATE TABLE people (id CHAR(32) PRIMARY KEY, user_id CHAR(32), name VARCHAR, "
                          "notes TEXT, created_at DATETIME)"))
        conn.execute(text("INSERT INTO users (id, display_name) VALUES ('u1', 'Me')"))
    added = sqlite_add_missing_columns(eng)
    Base.metadata.create_all(eng)
    assert {"users.whatsapp_number", "people.source"} <= set(added)
    assert "whatsapp_number" in {c["name"] for c in inspect(eng).get_columns("users")}
    with eng.connect() as conn:   # existing rows survive
        assert conn.execute(text("SELECT display_name FROM users")).scalar() == "Me"
    assert "orders" in inspect(eng).get_table_names()
    assert sqlite_add_missing_columns(eng) == []      # idempotent


def test_every_model_table_and_column_is_in_the_migrations():
    missing = []
    for table in Base.metadata.sorted_tables:
        m = re.search(rf"create table if not exists {table.name}\s*\((.*?)\n\);", SQL, re.S) or \
            re.search(rf"create table {table.name}\s*\((.*?)\n\);", SQL, re.S)
        if not m:
            missing.append(table.name)
            continue
        body = m.group(1)
        for col in table.columns:
            in_create = re.search(rf"^\s*{col.name}\s", body, re.M)
            added_later = re.search(rf"alter table {table.name} add column if not exists {col.name}\b", SQL)
            if not (in_create or added_later):
                missing.append(f"{table.name}.{col.name}")
    assert missing == []


def test_rls_enabled_on_every_table():
    no_rls = []
    for table in Base.metadata.sorted_tables:
        direct = f"alter table {table.name} enable row level security" in SQL
        looped = re.search(rf"array\[[^\]]*'{table.name}'[^\]]*\][^;]*\n[^$]*enable row level security", SQL)
        if not (direct or looped):
            no_rls.append(table.name)
    assert no_rls == []


def test_bootstrap_backfills_identifier_owner(tmp_path):
    """A pre-0.2 local database had person_identifiers without user_id."""
    from sqlalchemy.orm import Session

    from app.bootstrap import _backfill_identifier_owner
    from app.models import PersonIdentifier
    eng = create_engine(f"sqlite:///{tmp_path / 'legacy.db'}")
    with eng.begin() as conn:
        conn.execute(text("CREATE TABLE person_identifiers (id CHAR(32) PRIMARY KEY, person_id CHAR(32), "
                          "kind VARCHAR, value VARCHAR, created_at DATETIME)"))
    Base.metadata.create_all(eng)
    assert "person_identifiers.user_id" in sqlite_add_missing_columns(eng)
    with eng.begin() as conn:
        conn.execute(text("INSERT INTO users (id, currency, timezone, preferences, created_at) "
                          "VALUES ('00000000000000000000000000000001', 'INR', 'Asia/Kolkata', '{}', '2026-01-01')"))
        conn.execute(text("INSERT INTO people (id, user_id, name, source, created_at) VALUES ('00000000000000000000000000000002', "
                          "'00000000000000000000000000000001', 'Riya Kapoor', 'manual', '2026-01-01')"))
        conn.execute(text("INSERT INTO person_identifiers (id, person_id, kind, value, created_at) VALUES "
                          "('00000000000000000000000000000003', '00000000000000000000000000000002', 'upi', "
                          "'riya@okaxis', '2026-01-01')"))
    with Session(eng) as db:
        _backfill_identifier_owner(db)
        db.commit()
        assert str(db.query(PersonIdentifier).one().user_id).replace("-", "") == "0" * 31 + "1"
def test_copy_local_ledger_to_new_database(tmp_path, db, user):
    """scripts.copy_to_postgres, exercised SQLite → SQLite (no Postgres in CI)."""
    from datetime import datetime

    import pytest

    from app.processing.ledger import add_manual
    from scripts.copy_to_postgres import copy
    add_manual(db, user.id, amount=99, direction="debit", when=datetime(2026, 12, 1, 10), description="Cash: tea",
               category="Food", subcategory="Cafe")
    db.commit()
    target = f"sqlite:///{tmp_path / 'target.db'}"
    Base.metadata.create_all(create_engine(target))
    counts = copy("sqlite:///./test_finance.db", target, owner_email="Asha@Example.com")
    assert counts["users"] == 1 and counts["transactions"] == 1 and counts["accounts"] == 3   # HDFC, ICICI + Cash
    with create_engine(target).connect() as conn:
        assert conn.execute(text("SELECT email FROM users")).scalar() == "asha@example.com"
    with pytest.raises(SystemExit):        # never copies over existing data
        copy("sqlite:///./test_finance.db", target)


def _column_defs() -> dict[tuple[str, str], str]:
    """(table, column) → its SQL definition, from create table bodies and later add column statements."""
    defs: dict[tuple[str, str], str] = {}
    for m in re.finditer(r"create table(?: if not exists)? (\w+)\s*\((.*?)\n\);", SQL, re.S):
        for line in m.group(2).splitlines():
            c = re.match(r"\s*(\w+)\s+(.*?),?\s*(?:--.*)?$", line)
            if c and c.group(1) not in ("primary", "unique", "constraint", "foreign", "check"):
                defs[(m.group(1), c.group(1))] = c.group(2)
    for m in re.finditer(r"alter table (\w+) add column if not exists (\w+) ([^;]*);", SQL):
        defs[(m.group(1), m.group(2))] = m.group(3)
    for m in re.finditer(r"alter table (\w+) alter column (\w+) set not null", SQL):
        defs[(m.group(1), m.group(2))] += " not null"
    return defs


def test_migration_types_nullability_and_foreign_keys_match_models():
    from sqlalchemy import Boolean, Date, Float, Integer, Numeric

    from app.db import LocalDateTime
    defs = _column_defs()
    problems = []
    for table in Base.metadata.sorted_tables:
        for col in table.columns:
            d = defs.get((table.name, col.name))
            if d is None:
                continue   # existence is checked above
            sql_not_null = "not null" in d or "primary key" in d
            if not col.nullable and not col.primary_key and not sql_not_null:
                problems.append(f"{table.name}.{col.name}: NOT NULL in model, nullable in SQL")
            if col.nullable and "not null" in d and col.server_default is None:
                problems.append(f"{table.name}.{col.name}: nullable in model, NOT NULL in SQL")
            t = col.type
            expect = ("boolean" if isinstance(t, Boolean) else "date" if isinstance(t, Date) and
                      not isinstance(t, LocalDateTime) else "timestamp" if isinstance(t, LocalDateTime) else
                      "int" if isinstance(t, Integer) else "numeric" if isinstance(t, (Numeric, Float)) else None)
            if expect and expect not in d.split("(")[0] and not (expect == "int" and "serial" in d) \
                    and not (expect == "numeric" and ("double" in d or "real" in d)):
                problems.append(f"{table.name}.{col.name}: model {expect}, SQL '{d[:40]}'")
            for fk in col.foreign_keys:
                if f"references {fk.column.table.name}" not in d:
                    problems.append(f"{table.name}.{col.name}: FK to {fk.column.table.name} missing in SQL")
    assert problems == []


def test_migration_unique_constraints_cover_the_models():
    from sqlalchemy import UniqueConstraint
    missing = []
    for table in Base.metadata.sorted_tables:
        uniques = [tuple(c.name for c in u.columns) for u in table.constraints if isinstance(u, UniqueConstraint)]
        uniques += [(c.name,) for c in table.columns if c.unique]
        for cols in uniques:
            inline = len(cols) == 1 and re.search(rf"\n\s*{cols[0]}\s[^\n]*\bunique\b", _create_body(table.name))
            table_level = re.search(r"unique\s*\(\s*" + r"\s*,\s*".join(cols) + r"\s*\)", _create_body(table.name))
            cols_re = r"\s*,\s*".join(rf"(?:lower\()?{c}\)?" for c in cols)
            index = re.search(rf"create unique index[^;]*on {table.name}\s*\(\s*{cols_re}\s*\)", SQL)
            if not (inline or table_level or index):
                missing.append(f"{table.name}{cols}")
    assert missing == []


def _create_body(name: str) -> str:
    m = re.search(rf"create table(?: if not exists)? {name}\s*\((.*?)\n\);", SQL, re.S)
    return m.group(1) if m else ""


def test_clients_have_no_direct_table_access():
    """The browser only signs in; all data goes through the API."""
    assert "revoke all on all tables    in schema public from anon, authenticated" in SQL
    last = sorted(MIGRATIONS.glob("*.sql"))[-1].read_text().lower()
    assert "for select using" in last or "revoke all on all tables" in last
