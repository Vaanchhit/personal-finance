"""Request time budget. Vercel stops a function at maxDuration (60 s here), a
Twilio webhook should answer in well under 15 s, and Pub/Sub wants its ack
within 10 s. A caller sets a deadline; every outbound HTTP call (Gmail,
Twilio, Meta, LLM) then

  1. refuses to start when less than MIN_TIMEOUT is left (`check`), and
  2. gets an httpx timeout whose phases (pool, connect, write, read) are each
     at most a quarter of the time left, so connect + send + read together
     end before the deadline. httpx has no single total timeout; the read
     phase is per chunk, and these APIs answer small JSON in one or two.

Outside a budgeted request the normal timeouts apply."""
import time
from contextlib import contextmanager
from contextvars import ContextVar

import httpx

_deadline: ContextVar[float | None] = ContextVar("deadline", default=None)
MIN_TIMEOUT = 1.5


class BudgetExceeded(TimeoutError):
    pass


@contextmanager
def deadline(at: float):
    token = _deadline.set(at)
    try:
        yield
    finally:
        _deadline.reset(token)


@contextmanager
def within(seconds: float):
    """Budget of `seconds` from now, or less if an outer deadline is sooner."""
    outer = _deadline.get()
    at = time.monotonic() + seconds
    with deadline(min(at, outer) if outer else at):
        yield


def remaining() -> float | None:
    d = _deadline.get()
    return None if d is None else d - time.monotonic()


def check(what: str = "call") -> None:
    left = remaining()
    if left is not None and left < MIN_TIMEOUT:
        raise BudgetExceeded(f"time budget used up before {what}")


def timeout(default: float) -> httpx.Timeout:
    left = remaining()
    if left is None:
        return httpx.Timeout(default)
    per_phase = max(0.25, min(default, (left - 0.5) / 4))
    return httpx.Timeout(per_phase)
