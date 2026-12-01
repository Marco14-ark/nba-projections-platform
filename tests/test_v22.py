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


# ---------------------------------------------------------------- health monitor
def _health_db(tmp_path):
    from nba_platform.db.store import Store
    D = tmp_path / "data"; (D / "live").mkdir(parents=True)
    s = Store(str(D / "live" / "prospective.db"))
    s.upsert_game({"game_id": "G1", "season": "2026-27", "game_date_et": "2026-11-30", "tip_utc": "2026-12-01T03:00:00+00:00",
                   "home_team_id": 1, "away_team_id": 2, "status": 1})
    s.commit()
    return str(D), s


def _cyclelog(tmp_path, prospective, shadow, errors=None):
    mk = lambda st: json.dumps({"results": [{"game_id": "G1", "window": "30M", "status": st}]})
    p = tmp_path / "cycle.log"
    p.write_text(json.dumps({"forecast": {"PROSPECTIVE": mk(prospective), "SHADOW:STACK_V10_MINUTES": mk(shadow)},
                             "refresh_errors": errors or {}}))
    return str(p)


import json


def test_health_champion_failing_while_shadow_ok_is_critical(tmp_path):
    hl = _load("scripts/ci/health.py", "hl")
    D, s = _health_db(tmp_path)
    for i, t in enumerate(("2026-12-01T01:00:00+00:00", "2026-12-01T02:00:00+00:00")):
        s.x("INSERT INTO job_runs VALUES (?,?,?,?,?,?)", (f"G1:30M:{i}", "refresh:G1", t, t, "FAILED", "ValueError('pvals')"))
    s.commit()
    now = datetime(2026, 12, 1, 2, 10, tzinfo=timezone.utc)
    h = hl.check(D, _cyclelog(tmp_path, "FAILED", "SKIPPED_NO_CHANGE", {"PROSPECTIVE": "ValueError: pvals < 0"}), {}, now)
    codes = {i["code"]: i["severity"] for i in h["issues"]}
    assert h["status"] == "CRITICAL"
    assert codes["CHAMPION_REFRESH_FAILED"] == "CRITICAL" and codes["SHADOWS_OK_CHAMPION_FAILED"] == "CRITICAL"
    assert codes["MONTE_CARLO_ERROR"] == "CRITICAL" and codes["NO_PREDICTION"] == "CRITICAL"


def test_health_injury_not_incorporated_and_failed_run_is_not_success(tmp_path):
    hl = _load("scripts/ci/health.py", "hl2")
    D, s = _health_db(tmp_path)
    s.x("INSERT INTO forecast_snapshots (snapshot_id, game_id, refresh_window, created_at, model_name, model_version, input_hash, hashes, flag, context, seed, n_sims) "
        "VALUES ('S1','G1','6H','2026-11-30T21:00:00+00:00','m','v','h','{}','OK','{}',1,10)")
    s.x("INSERT INTO injury_status(player_id, team_id, game_id, status, origin, source, observed_at) VALUES ('P1',1,'G1','OUT','OFFICIAL','nba','2026-12-01T00:30:00+00:00')")
    s.x("INSERT INTO job_runs VALUES (?,?,?,?,?,?)", ("G1:EVENT:x", "refresh:G1", "2026-12-01T00:40:00+00:00", "2026-12-01T00:40:00+00:00", "FAILED", "x"))
    s.commit()
    h = hl.check(D, None, {"cycle": "success", "settle_evals": "failure"}, datetime(2026, 12, 1, 1, 40, tzinfo=timezone.utc))
    codes = {i["code"] for i in h["issues"]}
    assert "INJURY_NOT_INCORPORATED" in codes                     # a FAILED attempt never counts as processed
    assert "STEP_FAILED" in codes and h["status"] == "CRITICAL"   # green GitHub tick but a required step failed


def test_health_missed_window_after_tip_is_an_incident_not_a_rebuild(tmp_path):
    hl = _load("scripts/ci/health.py", "hl3")
    D, s = _health_db(tmp_path)
    s.x("INSERT INTO forecast_snapshots (snapshot_id, game_id, refresh_window, created_at, model_name, model_version, input_hash, hashes, flag, context, seed, n_sims) "
        "VALUES ('S1','G1','6H','2026-11-30T21:00:00+00:00','m','v','h','{}','OK','{}',1,10)")
    s.commit()
    (tmp_path / "data" / "live" / "data_quality_log.jsonl").write_text(
        json.dumps({"cycle_at": "2026-12-01T00:00:00+00:00"}) + "\n" + json.dumps({"cycle_at": "2026-12-01T03:20:00+00:00"}) + "\n")
    h = hl.check(D, None, {}, datetime(2026, 12, 1, 3, 20, tzinfo=timezone.utc))
    keys = {i["key"] for i in h["incidents_new"]}
    assert {"G1:90M", "G1:30M"} <= keys and all(i["kept"] == "2026-11-30T21:00:00+00:00" for i in h["incidents_new"])
    assert any(i["code"] == "CYCLES_MISSED" and i["severity"] == "CRITICAL" for i in h["issues"])     # 200 min gap
    assert hl.record_incidents(D, h["incidents_new"]) == 2 and hl.record_incidents(D, h["incidents_new"]) == 0


def test_wrong_market_and_event_without_markets_yield_no_quotes():
    from nba_platform.odds.providers import TheOddsAPI
    ev = {"id": "e", "home_team": "Sacramento Kings", "away_team": "New Orleans Pelicans", "commence_time": "2026-12-01T03:10:00Z",
          "bookmakers": [{"key": "fanduel", "markets": [
              {"key": "player_blocks_steals_turnovers_unknown", "outcomes": [{"name": "Over", "description": "A B", "price": -110, "point": 1.5}]},
              {"key": "player_points", "outcomes": [{"name": "Over", "description": "Zion Williamson", "price": -110, "point": 24.5},
                                                    {"name": "Sideways", "description": "Zion Williamson", "price": -110, "point": 24.5}]}]}]}
    q = TheOddsAPI.parse_event(ev)
    assert [(x.market, x.side) for x in q] == [("PTS", "over")]          # unknown market and invalid side dropped
    assert TheOddsAPI.parse_event({**ev, "bookmakers": []}) == []        # listed event without markets -> NO_MARKET_DATA


def test_same_teams_on_another_date_is_not_matched():
    from nba_platform.odds.match import match_event, team_index
    from nba_platform.sources.teams import TEAMS
    tidx = team_index([{"team_id": t[0], "tricode": t[1], "city": t[2], "name": t[3]} for t in TEAMS])
    tri = {t[1]: t[0] for t in TEAMS}
    games = [{"game_id": "G", "home_team_id": tri["SAC"], "away_team_id": tri["NOP"], "tip_utc": "2026-12-01T03:00:00+00:00"}]
    assert match_event("Sacramento Kings", "New Orleans Pelicans", "2026-12-01T03:10:00Z", games, tidx) == ("G", "MATCHED")
    assert match_event("Sacramento Kings", "New Orleans Pelicans", "2026-12-09T03:00:00Z", games, tidx)[1] == "UNMATCHED_GAME"


def test_starter_challenger_flag_keeps_champion_fingerprint():
    from nba_platform.minutes.engine import MinutesConfig
    assert MinutesConfig().digest() == MinutesConfig(start_recent_games=0).digest()
    assert MinutesConfig(start_recent_games=5).digest() != MinutesConfig().digest()


def test_totals_challenger_keeps_champion_rates_fingerprint_and_uses_recent_games():
    from nba_platform.sim.rates import RatesConfig
    assert RatesConfig().digest() == RatesConfig(env_recent_games=0).digest()
    assert RatesConfig(env_recent_games=50, k_env_games=10.0).digest() != RatesConfig().digest()
