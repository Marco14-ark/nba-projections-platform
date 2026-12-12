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


def test_coverage_flag_official_pregame_box_counts_as_availability(tmp_path):
    """V55: a team absent from the injury PDF (nothing to report) is not PARTIAL_DATA once the league's pregame box
    (CONFIRMED starters + inactive list) is captured; without the box, the flag stays."""
    sys.path.insert(0, ROOT)
    from nba_platform.db.store import Store
    from nba_platform.pipeline.autopilot import Autopilot
    s = Store(str(tmp_path / "p.db"))
    s.upsert_game({"game_id": "G1", "season": "2026-27", "game_date_et": "2026-12-11", "tip_utc": "2026-12-12T01:00:00+00:00",
                   "home_team_id": 1, "away_team_id": 2, "status": 1})
    s.x("INSERT OR REPLACE INTO injury_report_coverage VALUES (?,?,?,?,?)", ("G1", 2, 1, "2026-12-11T19:30:00-05:00", "2026-12-12T00:33:00+00:00"))
    s.commit()
    ap = Autopilot(s)
    assert ap._coverage_flag("G1", (1, 2), "2026-12-12T00:34:00+00:00") == ["NO_OFFICIAL_INJURY_REPORT:1"]
    s.insert_lineup("G1", 1, "EXPECTED", ["P1", "P2", "P3", "P4", "P5"], "highlightly", "2026-12-12T00:20:00+00:00")
    s.commit()
    assert ap._coverage_flag("G1", (1, 2), "2026-12-12T00:34:00+00:00") == ["NO_OFFICIAL_INJURY_REPORT:1"]   # reported != official
    s.insert_lineup("G1", 1, "CONFIRMED", ["P1", "P2", "P3", "P4", "P5"], "nba_cdn_pregame_box", "2026-12-12T00:33:50+00:00")
    s.commit()
    assert ap._coverage_flag("G1", (1, 2), "2026-12-12T00:33:00+00:00") == ["NO_OFFICIAL_INJURY_REPORT:1"]   # no look-ahead
    assert ap._coverage_flag("G1", (1, 2), "2026-12-12T00:34:00+00:00") == []
