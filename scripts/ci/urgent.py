"""V42 fast path for runs close to tip (operational only: no model, no snapshot rewrite, no timestamp change).

A run is URGENT when a scheduled game tips within the next URGENT_MIN minutes. Then the cycle freezes forecasts BEFORE
settling finals and the workflow defers the heavy read-only reports to the next run. Every snapshot keeps its real
wall-clock created_at.
V54 (single main model): every run freezes the MAIN model V18-B first, then the Champion (reference), then the display
fallback chain (V14, V17). In an urgent run ONLY those are frozen; every other shadow is left to the next non-urgent run.
Measured on the urgent runs of 2026-12-11 00:00-03:30 UTC: each model refresh takes 14-40 s and V18-B was the 9th of 9,
so its pregame snapshot started 2.2-3.3 min after the data capture; it now starts right after it.

  python scripts/ci/urgent.py PROSPECTIVE_DB [NOW_ISO]   -> prints "urgent=true|false" and "games=..." (GITHUB_OUTPUT)"""
from __future__ import annotations

import sqlite3
import sys
from datetime import datetime, timedelta, timezone

URGENT_MIN = 40          # V44: covers the T-30 run too (a full run takes ~18 min)
MAIN_STACK = "STACK_V18B_ROLE"                                   # the only main (displayed) model
DISPLAY_FALLBACK = ("STACK_V14_USAGE", "STACK_V17_BOX_VOLUME")    # per-game fallback chain V18-B -> V14 -> V17 -> Champion
# freeze order of a normal run: main model, display fallbacks, then the shadows of running pre-registrations
PRIORITY_SHADOWS = (MAIN_STACK,) + DISPLAY_FALLBACK + ("STACK_V18_ROLE", "STACK_V16_A2_STARTERS", "STACK_V11_STARTERS",
                                                       "STACK_V15_EST_RATES", "STACK_V13_TOTALS")


# V56: every pre-registered comparison of these shadows has concluded (none met its criteria), so they are no longer frozen.
# Their databases and verdicts are kept; only the main model and its display fallbacks run next to the Champion.
ACTIVE_SHADOWS = (MAIN_STACK,) + DISPLAY_FALLBACK


def active_shadows(shadows) -> list[str]:
    return [x for x in shadows if x in ACTIVE_SHADOWS]


def urgent_shadows(shadows) -> list[str]:
    """V59: in an urgent run only the main model is frozen (next to the Champion); every other shadow is left to the
    next run (it could not freeze after tip anyway, and running it first would delay the main model's pregame freeze)"""
    return [p for p in (MAIN_STACK,) if p in list(shadows)]       # V59: the fallbacks V14 / V17 wait for the next normal run


def freeze_order(shadows) -> list[str]:
    """priority shadows first (in PRIORITY_SHADOWS order), then the rest in their original order"""
    s = list(shadows)
    return [p for p in PRIORITY_SHADOWS if p in s] + [x for x in s if x not in PRIORITY_SHADOWS]


def _utc(s: str) -> datetime:
    d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def urgent_games(db: str, now: datetime, minutes: int = URGENT_MIN) -> list[str]:
    try:
        c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        rows = c.execute("SELECT game_id, tip_utc FROM games WHERE status < 3").fetchall()
    except sqlite3.Error:
        return []
    hi = now + timedelta(minutes=minutes)
    return sorted(g for g, t in rows if t and now < _utc(t) <= hi)


if __name__ == "__main__":
    now = _utc(sys.argv[2]) if len(sys.argv) > 2 else datetime.now(timezone.utc)
    g = urgent_games(sys.argv[1], now)
    print(f"urgent={'true' if g else 'false'}")
    print(f"games={','.join(g)}")
