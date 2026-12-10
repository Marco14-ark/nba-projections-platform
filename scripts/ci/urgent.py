"""V42 fast path for runs close to tip (operational only: no model, no snapshot rewrite, no timestamp change).

A run is URGENT when a scheduled game tips within the next URGENT_MIN minutes. Then the cycle freezes forecasts BEFORE
settling finals, freezes the Champion first and the shadows under an active prospective test right after it (so their
last pregame snapshot is as close as possible to the Champion's), and the workflow defers the heavy read-only reports to
the next run. Every snapshot keeps its real wall-clock created_at.

  python scripts/ci/urgent.py PROSPECTIVE_DB [NOW_ISO]   -> prints "urgent=true|false" and "games=..." (GITHUB_OUTPUT)"""
from __future__ import annotations

import sqlite3
import sys
from datetime import datetime, timedelta, timezone

URGENT_MIN = 40          # V44: covers the T-30 run too (a full run takes ~18 min)
# shadows under an active prospective comparison with the Champion, frozen right after it (in this order)
PRIORITY_SHADOWS = ("STACK_V16_A2_STARTERS", "STACK_V11_STARTERS", "STACK_V14_USAGE", "STACK_V15_EST_RATES", "STACK_V13_TOTALS",
                    "STACK_V17_BOX_VOLUME", "STACK_V18_ROLE", "STACK_V18B_ROLE")


def urgent_shadows(shadows) -> list[str]:
    """V44: in an urgent run only the shadows under an active prospective test are frozen; the others are left to the next
    run (they could not freeze after tip anyway, and running them first would delay the pregame freeze)"""
    return [p for p in PRIORITY_SHADOWS if p in list(shadows)]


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
