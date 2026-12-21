"""M3: the server clock may be UTC (Vercel, GitHub runners); the ledger lives
in the user's zone (Asia/Kolkata). 19:00 UTC on 14 Dec is already 15 Dec in IST."""
import ast
import os
import time
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

import app.clock as clock

UTC_EVENING = datetime(2026, 12, 14, 19, 0, tzinfo=timezone.utc)   # 00:30 IST on 15 Dec


class FrozenUTC(datetime):
    @classmethod
    def now(cls, tz=None):
        return UTC_EVENING.astimezone(tz) if tz else UTC_EVENING.replace(tzinfo=None)   # naive = "server time"


@pytest.fixture
def server_in_utc(monkeypatch):
    monkeypatch.setattr(clock, "datetime", FrozenUTC)
    old = os.environ.get("TZ")
    os.environ["TZ"] = "UTC"
    time.tzset()
    yield
    if old is None:
        os.environ.pop("TZ")
    else:
        os.environ["TZ"] = old
    time.tzset()


def test_clock_uses_the_configured_zone_not_the_server_zone(server_in_utc):
    assert clock.now_local() == datetime(2026, 12, 15, 0, 30)
    assert clock.today_local() == date(2026, 12, 15)
    assert clock.to_local(UTC_EVENING) == datetime(2026, 12, 15, 0, 30)


def test_cash_entry_without_a_date_lands_on_the_local_day(client, db, user, server_in_utc):
    from app.models import CashEntry
    assert client.post("/api/cash", json={"text": "₹80 auto"}).status_code == 200
    assert db.query(CashEntry).one().spent_on == date(2026, 12, 15)


def test_llm_daily_cap_resets_at_local_midnight(db, user, server_in_utc):
    from app.llm.service import calls_today
    from app.models import LlmCall
    db.add(LlmCall(user_id=user.id, purpose="bank_alert", provider="fake", model="m", status="ok",
                   created_at=datetime(2026, 12, 14, 23, 50)))   # yesterday, IST
    db.add(LlmCall(user_id=user.id, purpose="bank_alert", provider="fake", model="m", status="ok",
                   created_at=datetime(2026, 12, 15, 0, 10)))    # today, IST
    db.commit()
    assert calls_today(db, user.id) == 1


def test_no_naive_clock_calls_in_app_code():
    app_dir = Path(__file__).resolve().parents[1] / "app"
    offenders = []
    for path in app_dir.rglob("*.py"):
        if path.name == "clock.py":
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and \
                    isinstance(node.func.value, ast.Name):
                naive_now = node.func.attr in ("now", "utcnow") and node.func.value.id == "datetime" and not node.args \
                    and not node.keywords
                naive_today = node.func.attr == "today" and node.func.value.id in ("date", "datetime")
                if naive_now or naive_today:
                    offenders.append(f"{path.relative_to(app_dir)}:{node.lineno}")
    assert offenders == []
