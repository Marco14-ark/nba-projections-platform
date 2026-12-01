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


# ---------------------------------------------------------------- completeness (incident 2026-11-29 and variants)
import pandas as pd
import pytest
from nba_platform.core.completeness import GAME_STATS, INCOMPLETE, PLAYER_BOX, SCORE_ONLY, annotate, classify, usable


def test_classify_levels():
    full = {"game_id": "a", "home_score": 100, "away_score": 99, "home_poss": 98, "away_poss": 99, "periods": 4}
    assert classify(full, True) == GAME_STATS
    assert classify({**full, "home_poss": None, "away_poss": None, "periods": None}, True) == PLAYER_BOX   # box, no possessions
    assert classify({**full, "home_poss": float("nan")}, False) == SCORE_ONLY                               # score only
    assert classify({**full, "home_score": None}, True) == INCOMPLETE


def test_usable_excludes_only_from_calculations_that_need_the_field():
    g = pd.DataFrame([{"game_id": "full", "home_score": 100, "away_score": 90, "home_poss": 98, "away_poss": 98, "periods": 4},
                      {"game_id": "score", "home_score": 101, "away_score": 95, "home_poss": None, "away_poss": None, "periods": None}])
    assert set(usable(g, "margin_model")["game_id"]) == {"full", "score"}      # the score still serves margins/settlement
    assert set(usable(g, "pace")["game_id"]) == {"full"}                      # but never pace/efficiency
    assert set(usable(g, "ot_prior")["game_id"]) == {"full"}                  # nor the OT prior (no 'periods = 4' assumption)
    a = annotate(g, pd.DataFrame({"game_id": ["full"]}))
    assert list(a["completeness"]) == [GAME_STATS, SCORE_ONLY]


def test_sim_guard_names_nan_inf_and_bad_minutes():
    from nba_platform.sim.game_sim import SimInputError, check_inputs
    ok = np.full((4, 10), 24.0)
    check_inputs(100.0, 5.0, ok, ok, np.full(4, 48.0))
    with pytest.raises(SimInputError, match="pace_sd"):
        check_inputs(100.0, float("nan"), ok, ok, np.full(4, 48.0))
    with pytest.raises(SimInputError, match="expected_pace"):
        check_inputs(float("inf"), 5.0, ok, ok, np.full(4, 48.0))
    bad = ok.copy(); bad[0, 0] = np.nan
    with pytest.raises(SimInputError, match="home_minutes_nonfinite"):
        check_inputs(100.0, 5.0, bad, ok, np.full(4, 48.0))
    neg = ok.copy(); neg[1, 2] = -3
    with pytest.raises(SimInputError, match="away_minutes_negative"):
        check_inputs(100.0, 5.0, ok, neg, np.full(4, 48.0))
    with pytest.raises(SimInputError, match="game_minutes"):
        check_inputs(100.0, 5.0, ok, ok, np.array([48.0, 0, 48, 48]))
