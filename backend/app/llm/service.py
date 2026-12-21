"""The one gateway to an LLM. Cost controls, in the order they apply:

  1. cache      every result is stored per (user, purpose, cache key); the
                key is a format fingerprint, so a repeat format never calls twice
  2. provider   LLM_PROVIDER=none (the default) short-circuits here
  3. daily cap  LLM_DAILY_CALL_LIMIT calls per user per local day
  4. validation the reply must be JSON matching a pydantic schema; anything
                else is rejected (and cached as invalid) so the caller falls
                back to the review queue
Every provider call is logged to llm_calls with tokens and latency."""
import json
import re
import time
from dataclasses import dataclass
from datetime import datetime

from pydantic import BaseModel, ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import budget
from ..config import get_settings
from ..models import LlmCache, LlmCall
from . import providers
from .providers import LLMError
from ..clock import now_local


@dataclass
class Outcome:
    status: str                 # ok | cached | disabled | capped | error | invalid | cached_invalid
    value: BaseModel | None = None
    provider: str | None = None

    @property
    def usable(self) -> bool:
        return self.value is not None


def _today_start() -> datetime:
    return now_local().replace(hour=0, minute=0, second=0, microsecond=0)


def calls_today(db: Session, user_id) -> int:
    return db.scalar(select(func.count()).select_from(LlmCall).where(
        LlmCall.user_id == user_id, LlmCall.created_at >= _today_start())) or 0


def _parse_json(text: str):
    t = text.strip()
    fence = re.match(r"^```(?:json)?\s*(.*?)\s*```$", t, re.S)
    if fence:
        t = fence.group(1)
    return json.loads(t)


def _cache(db: Session, user_id, purpose: str, key: str) -> LlmCache | None:
    return db.scalar(select(LlmCache).where(LlmCache.user_id == user_id, LlmCache.purpose == purpose,
                                            LlmCache.cache_key == key))


def _store(db: Session, user_id, purpose: str, key: str, status: str, result: dict | None) -> None:
    row = _cache(db, user_id, purpose, key)
    if row:
        row.status, row.result = status, result
    else:
        db.add(LlmCache(user_id=user_id, purpose=purpose, cache_key=key, status=status, result=result))
    db.flush()


FORMAT_MAX_FAILURES = 2


def format_blocked(db: Session, user_id, purpose: str, template: str) -> bool:
    """A layout that produced unusable answers FORMAT_MAX_FAILURES times is
    not sent again. Only a failure count is kept per layout — never values."""
    row = _cache(db, user_id, purpose, "t:" + template)
    return bool(row and (row.result or {}).get("failures", 0) >= FORMAT_MAX_FAILURES)


def note_format_failure(db: Session, user_id, purpose: str, template: str) -> None:
    row = _cache(db, user_id, purpose, "t:" + template)
    failures = ((row.result or {}).get("failures", 0) if row else 0) + 1
    _store(db, user_id, purpose, "t:" + template, "negative", {"failures": failures})


def mark_invalid(db: Session, user_id, purpose: str, key: str) -> None:
    """The caller rejected a schema-valid answer (e.g. an amount that is not in
    the email). Keep it cached as invalid so the format is not retried."""
    _store(db, user_id, purpose, key, "invalid", None)


def run_json(db: Session, user_id, *, purpose: str, cache_key: str, system: str, prompt: str,
             schema: type[BaseModel], max_tokens: int = 800) -> Outcome:
    cached = _cache(db, user_id, purpose, cache_key)
    if cached:
        cached.hits = (cached.hits or 0) + 1
        if cached.status == "ok" and cached.result is not None:
            try:
                return Outcome("cached", schema.model_validate(cached.result))
            except ValidationError:
                pass
        return Outcome(f"cached_{cached.status}")

    provider = providers.get_provider()
    if not provider.enabled:
        return Outcome("disabled")
    if calls_today(db, user_id) >= get_settings().llm_daily_call_limit:
        return Outcome("capped", provider=provider.name)
    if (left := budget.remaining()) is not None and left < budget.MIN_TIMEOUT + 1:
        return Outcome("no_time", provider=provider.name)   # the request's deadline is too close for a call

    started = time.monotonic()
    log = LlmCall(user_id=user_id, provider=provider.name, model=provider.model, purpose=purpose,
                  cache_key=cache_key, status="error")
    db.add(log)
    try:
        resp = provider.complete_json(system, prompt, max_tokens)
    except LLMError as exc:
        log.latency_ms = int((time.monotonic() - started) * 1000)
        log.error = str(exc)[:500]
        db.flush()
        return Outcome("error", provider=provider.name)
    log.latency_ms = int((time.monotonic() - started) * 1000)
    log.input_tokens, log.output_tokens = resp.input_tokens, resp.output_tokens
    try:
        value = schema.model_validate(_parse_json(resp.text))
    except (ValueError, ValidationError) as exc:
        log.status, log.error = "invalid", str(exc)[:500]
        _store(db, user_id, purpose, cache_key, "invalid", None)
        return Outcome("invalid", provider=provider.name)
    log.status = "ok"
    _store(db, user_id, purpose, cache_key, "ok", value.model_dump(mode="json"))
    return Outcome("ok", value, provider.name)


def usage_summary(db: Session, user_id) -> dict:
    s = get_settings()
    month_start = _today_start().replace(day=1)
    rows = db.execute(select(LlmCall.purpose, LlmCall.status, func.count(), func.sum(LlmCall.input_tokens),
                             func.sum(LlmCall.output_tokens))
                      .where(LlmCall.user_id == user_id, LlmCall.created_at >= month_start)
                      .group_by(LlmCall.purpose, LlmCall.status)).all()
    by_purpose: dict[str, dict] = {}
    for purpose, status, n, tin, tout in rows:
        p = by_purpose.setdefault(purpose, {"calls": 0, "ok": 0, "failed": 0, "input_tokens": 0, "output_tokens": 0})
        p["calls"] += n
        p["ok" if status == "ok" else "failed"] += n
        p["input_tokens"] += tin or 0
        p["output_tokens"] += tout or 0
    cache_hits = db.scalar(select(func.coalesce(func.sum(LlmCache.hits), 0)).where(LlmCache.user_id == user_id))
    provider = providers.get_provider()
    return {"provider": provider.name, "model": provider.model, "enabled": provider.enabled,
            "daily_limit": s.llm_daily_call_limit, "calls_today": calls_today(db, user_id),
            "month": {"calls": sum(p["calls"] for p in by_purpose.values()), "by_purpose": by_purpose},
            "cache_hits": int(cache_hits or 0)}
