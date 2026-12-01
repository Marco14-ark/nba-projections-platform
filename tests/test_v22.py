"""V22 regressions: pregame summary bootstrap with arrays, odds coverage diagnostic, wide commence window."""
import importlib.util, os, sys
from datetime import datetime, timedelta, timezone

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load(rel, name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, rel))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_boot_accepts_numpy_arrays_per_game():
    sp = _load("scripts/odds/settle_pregame_evals.py", "spe")
    per = {f"G{i}": np.array([0.1 * i, 0.2]) for i in range(6)}
    lo, hi = sp.boot(per)
    assert lo is not None and lo <= hi
    assert sp.boot({"G1": np.array([0.1, 0.2])}) == [None, None]      # fewer than 5 games: no interval


def test_coverage_reports_listed_unlisted_and_offset_events(monkeypatch):
    oc = _load("scripts/odds_cycle.py", "oc")
    from nba_platform.odds.match import team_index
    from nba_platform.sources.teams import TEAMS
    tidx = team_index([{"team_id": t[0], "tricode": t[1], "city": t[2], "name": t[3]} for t in TEAMS])
    tri = {t[1]: t[0] for t in TEAMS}
    now = datetime(2026, 12, 1, 1, 50, tzinfo=timezone.utc)
    games = [{"game_id": "NOPSAC", "home_team_id": tri["SAC"], "away_team_id": tri["NOP"], "tip_utc": "2026-12-01T03:00:00+00:00"},
             {"game_id": "BOSDAL", "home_team_id": tri["DAL"], "away_team_id": tri["BOS"], "tip_utc": "2026-12-01T01:00:00+00:00"}]

    class P:
        def list_events(self, a, b):
            return [("e1", "Sacramento Kings", "New Orleans Pelicans", "2026-12-01T03:10:00Z")], None
    cov = oc.coverage(P(), games, tidx, now)
    assert cov["games"]["NOPSAC"]["status"] == "MATCHED" and cov["games"]["NOPSAC"]["delta_min"] == 10
    assert cov["games"]["BOSDAL"]["status"] == "NOT_LISTED_BY_PROVIDER"
    assert oc.WINDOW_PAD_MIN >= 60        # a 10-minute offset is inside the query window (it was +-5 min before V22)
