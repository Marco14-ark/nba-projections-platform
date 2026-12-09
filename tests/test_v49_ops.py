"""V49 operations: frozen official stats raise a WARN then a CRITICAL alert (never silent for days); the settlement and
research scripts are read-only."""
import importlib.util
import json
import os
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load(rel, name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, rel))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _data(tmp_path, through, tips):
    from nba_platform.db.store import Store
    live = tmp_path / "live"
    live.mkdir(parents=True)
    (live / "data_quality_log.jsonl").write_text(json.dumps({"cycle_at": "x", "stats_through_utc": through}) + "\n")
    s = Store(str(live / "prospective.db"))
    for i, t in enumerate(tips):
        s.upsert_game({"game_id": f"00226{i:05d}", "season": "2026-27", "game_date_et": t[:10], "tip_utc": t,
                       "home_team_id": 1, "away_team_id": 2, "status": 3})
    s.upsert_game({"game_id": "0062600001", "season": "2026-27", "game_date_et": "2026-11-28", "tip_utc": "2026-11-29T01:00:00+00:00",
                   "home_team_id": 0, "away_team_id": 0, "status": 1})               # knockout placeholder: ignored
    s.commit()
    return str(tmp_path)


def test_stats_lag_levels(tmp_path):
    hl = _load("scripts/ci/health.py", "hl49")
    D = _data(tmp_path, "2026-11-28T03:00:00Z", ["2026-11-27T01:00:00+00:00", "2026-11-29T01:00:00+00:00", "2026-11-30T01:00:00+00:00"])
    st = hl.official_stats_lag(D, datetime(2026, 11, 29, 10, tzinfo=timezone.utc))
    assert st["missing_games"] == 1 and 5 < st["oldest_missing_age_h"] < 7            # 6 h after the end: no alert yet
    st = hl.official_stats_lag(D, datetime(2026, 12, 2, 10, tzinfo=timezone.utc))
    assert st["missing_games"] == 2 and st["oldest_missing_age_h"] > 48               # days frozen -> CRITICAL level
    h = hl.check(D, None, {}, datetime(2026, 12, 2, 10, tzinfo=timezone.utc))
    assert any(i["code"] == "OFFICIAL_STATS_STALE" and i["severity"] == "CRITICAL" for i in h["issues"])
    h = hl.check(D, None, {}, datetime(2026, 11, 30, 2, tzinfo=timezone.utc))      # oldest missing finished ~22 h ago
    assert any(i["code"] == "OFFICIAL_STATS_STALE" and i["severity"] == "WARN" for i in h["issues"])


def test_no_archive_record_is_not_an_alarm(tmp_path):
    hl = _load("scripts/ci/health.py", "hl49b")
    D = _data(tmp_path, "", ["2026-11-27T01:00:00+00:00"])
    assert hl.official_stats_lag(D, datetime(2026, 12, 2, tzinfo=timezone.utc)) is None


def test_research_scripts_open_databases_read_only():
    for rel in ("scripts/eval/v49_research.py", "scripts/eval/settlement_check.py"):
        src = open(os.path.join(ROOT, rel)).read()
        assert "mode=ro" in src and "INSERT" not in src and "UPDATE " not in src
    src = open(os.path.join(ROOT, "scripts/eval/v49_research.py")).read()
    assert 'x["date"] < d' in src and 'PRIMARY_FROM, MIN_GAMES = "2026-12-10", 30' in src
