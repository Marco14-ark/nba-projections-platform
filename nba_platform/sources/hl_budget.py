"""Highlightly free plan (100 requests per UTC day) shared by the lineups and results cycles (V26).

Priority: 1) pregame lineup captures still to come today (reserved), 2) box scores of finished games, 3) secondary
verification / post-game fives (only what is left). 5 requests are kept as margin."""
from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timedelta, timezone

DAILY, MARGIN, PREGAME_PER_GAME, PREGAME_MIN = 100, 5, 3, 100


def _q(path, sql, args=()):
    if not os.path.exists(path):
        return None
    c = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return c.execute(sql, args).fetchall()
    except sqlite3.Error:
        return None
    finally:
        c.close()


def usage_today(D, now: datetime) -> dict:
    day = now.date().isoformat()
    lu = _q(os.path.join(D, "odds", "lineups.db"), "SELECT COALESCE(SUM(calls),0) FROM usage WHERE substr(at,1,10)=?", (day,))
    rs = _q(os.path.join(D, "odds", "alt_results.db"),
            "SELECT COALESCE(SUM(calls),0) FROM alt_usage WHERE provider='highlightly' AND substr(at,1,10)=?", (day,))
    return {"lineups": (lu or [[0]])[0][0], "results": (rs or [[0]])[0][0]}


def pregame_reserve(D, now: datetime) -> int:
    """Requests still needed today for pregame lineup captures (games tipping before tomorrow's first window)."""
    midnight = datetime(now.year, now.month, now.day, tzinfo=timezone.utc) + timedelta(days=1)
    games = _q(os.path.join(D, "live", "prospective.db"), "SELECT game_id FROM games WHERE status=1 AND tip_utc > ? AND tip_utc <= ?",
               (now.isoformat(), (midnight + timedelta(minutes=PREGAME_MIN)).isoformat())) or []
    polled = dict(_q(os.path.join(D, "odds", "lineups.db"),
                     "SELECT game_id, COUNT(DISTINCT observed_at) FROM obs WHERE phase='PREGAME' GROUP BY game_id") or [])
    return sum(max(0, PREGAME_PER_GAME - polled.get(g, 0)) for (g,) in games)


def available(D, now: datetime, who: str) -> int:
    """Requests `who` ('lineups_pregame' | 'results' | 'secondary') may still use today."""
    u = usage_today(D, now)
    left = DAILY - MARGIN - u["lineups"] - u["results"]
    if who == "lineups_pregame":
        return max(0, left)
    reserve = pregame_reserve(D, now)
    return max(0, left - reserve)
