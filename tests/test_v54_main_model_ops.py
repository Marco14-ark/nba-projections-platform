"""V54 operational fixes for the single main model V18-B (no model change)."""
import json
import os
import sqlite3
import sys
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "ci"))
import health  # noqa: E402


def _dq(tmp, states):
    os.makedirs(tmp / "live", exist_ok=True)
    with open(tmp / "live" / "data_quality_log.jsonl", "w") as f:
        for at, st in states:
            f.write(json.dumps({"at": at, "cycle_at": at, "state": st}) + "\n")


def _games(tmp, rows):
    c = sqlite3.connect(tmp / "live" / "prospective.db")
    c.execute("CREATE TABLE games (game_id TEXT, tip_utc TEXT, status INTEGER)")
    c.executemany("INSERT INTO games VALUES (?,?,?)", rows)
    c.commit(); c.close()


def test_lineup_capture_state_degraded_hours_and_games_soon(tmp_path):
    now = datetime(2026, 12, 11, 23, 30, tzinfo=timezone.utc)
    _dq(tmp_path, [("2026-12-10T10:00:00+00:00", "FULL"), ("2026-12-10T11:00:00+00:00", "DEGRADED"), ("2026-12-11T23:20:00+00:00", "DEGRADED")])
    _games(tmp_path, [("A", "2026-12-12T00:00:00+00:00", 1), ("B", "2026-12-12T02:00:00+00:00", 1)])
    s = health.lineup_capture_state(str(tmp_path), now)
    assert s["degraded"] and 36 < s["degraded_hours"] < 37 and s["games_within_45m"] == ["A"]


def test_lineup_capture_state_full_is_not_degraded(tmp_path):
    now = datetime(2026, 12, 11, 23, 30, tzinfo=timezone.utc)
    _dq(tmp_path, [("2026-12-11T10:00:00+00:00", "DEGRADED"), ("2026-12-11T23:20:00+00:00", "FULL")])
    _games(tmp_path, [("A", "2026-12-12T00:00:00+00:00", 1)])
    s = health.lineup_capture_state(str(tmp_path), now)
    assert not s["degraded"] and s["degraded_hours"] == 0 and s["games_within_45m"] == []


def test_health_documents_the_new_check():
    src = open(os.path.join(ROOT, "scripts", "ci", "health.py")).read()
    assert "PREGAME_LINEUPS_UNAVAILABLE" in src and 'lu["degraded_hours"] > 24' in src
