"""Person-name similarity for linking bank payee names to contacts.

Kotak prints 'RIYA KAPOOR' where a contact says 'Riya Kapoor (College)', and
other banks print 'R KAPOOR' or 'KAPOOR RIYA'. Names are compared as token sets:
case, punctuation, honorifics and word order are ignored, a single letter
matches a token with that initial, and near-spellings ('Mehta'/'Mehata')
score by character similarity."""
import re
from difflib import SequenceMatcher
from functools import lru_cache

HONORIFICS = {"mr", "mrs", "ms", "miss", "dr", "shri", "smt", "sri", "kumari", "prof", "mx"}
NOISE = {"college", "school", "office", "work", "home", "mobile", "new", "old", "gym", "landlord", "maid"}


def tokens(name: str) -> list[str]:
    return list(_tokens(name))


@lru_cache(maxsize=20_000)      # the same contacts are compared with every payee
def _tokens(name: str) -> tuple[str, ...]:
    name = re.sub(r"\(.*?\)", " ", name.lower())
    return tuple(t for t in re.findall(r"[a-z]+", name) if t not in HONORIFICS and t not in NOISE)


def normalise(name: str) -> str:
    return " ".join(tokens(name))


@lru_cache(maxsize=100_000)
def _token_score(a: str, b: str) -> float:
    if a == b:
        return 1.0
    if len(a) == 1 or len(b) == 1:
        return 0.85 if a[0] == b[0] else 0.0
    m = SequenceMatcher(None, a, b)
    if m.real_quick_ratio() < 0.75 or m.quick_ratio() < 0.75:      # cheap upper bounds on ratio()
        return 0.0
    r = m.ratio()
    return r if r >= 0.75 else 0.0


def similarity(a: str, b: str) -> float:
    """0..1. Every token of the shorter name must find a partner in the
    longer one; unmatched extra tokens (a middle name) cost a little."""
    ta, tb = tokens(a), tokens(b)
    if not ta or not tb:
        return 0.0
    short, long_ = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    if len(short) == 1 and len(long_) > 1:
        return 0.0       # 'Riya' alone is not enough to identify 'Riya Kapoor'
    remaining = list(long_)
    total = 0.0
    for t in short:
        best = max(remaining, key=lambda r: _token_score(t, r))
        s = _token_score(t, best)
        if s == 0:
            return 0.0
        total += s
        remaining.remove(best)
    if all(len(t) == 1 for t in short):
        return 0.0       # initials only
    score = total / len(short)
    return round(score - 0.04 * len(remaining), 3)


def best_match(name: str, candidates: list[tuple[object, str]], threshold: float) -> tuple[object, float] | None:
    """candidates: (key, name). Returns the single best key above threshold,
    or None when nothing qualifies or two different keys tie closely."""
    scored: dict[object, float] = {}
    for key, cand in candidates:
        s = similarity(name, cand)
        if s > scored.get(key, 0):
            scored[key] = s
    ranked = sorted(scored.items(), key=lambda kv: -kv[1])
    if not ranked or ranked[0][1] < threshold:
        return None
    if len(ranked) > 1 and ranked[1][1] >= threshold and ranked[0][1] - ranked[1][1] < 0.03:
        return None      # ambiguous: two contacts look alike
    return ranked[0]
