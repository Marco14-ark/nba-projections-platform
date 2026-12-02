"""V37: player lines are looked for from 24 h before tip (free while empty), PTS first for every game, retried every 2 h,
kept once captured, extras with the remaining per-game credits, PTS refreshed near tip only with spare credits."""
import importlib
import sys
from datetime import datetime, timedelta, timezone

from nba_platform.odds.budget import window_plan
from nba_platform.odds.providers import FetchResult
from nba_platform.odds.store import OddsStore

EX = ["player_rebounds", "player_assists", "player_threes", "player_points_rebounds_assists"]


def g(eid, tip_min, have=(), tried=None):
    return {"eid": eid, "tip_min": tip_min, "have": set(have), "tried": tried or {}}


def test_pts_first_for_every_game_then_lines_then_extras_in_order():
    games = [g("A", 600), g("B", 700), g("C", 800)]
    p = window_plan(games, budget=8, lines_done_today=False, lines_cost=3, extras=EX)
    assert all(p["calls"][e][0] == "player_points" for e in "ABC") and p["game_lines"]
    assert p["calls"]["A"] == ["player_points", "player_rebounds"] and p["calls"]["B"] == ["player_points", "player_rebounds"]
    assert p["calls"]["C"] == ["player_points"] and p["spare"] == 0        # 8 - 3 PTS - 3 lines - 2 REB


def test_empty_checks_are_retried_every_two_hours_and_captured_lines_are_kept():
    games = [g("A", 900, tried={"player_points": 30}),                     # checked 30 min ago, nothing posted yet: wait
             g("B", 900, tried={"player_points": 130}),                    # checked 130 min ago: try again (free if empty)
             g("C", 900, have={"player_points"}, tried={"player_points": 300})]   # captured: never bought again early
    p = window_plan(games, budget=2, lines_done_today=True, lines_cost=3, extras=EX)
    assert "A" not in p["calls"] and p["calls"]["B"] == ["player_points"]
    assert p["reserved_pts"] == 2 and "player_points" not in p["calls"].get("C", [])
    assert p["calls"].get("C") is None                                     # spare 0 after keeping a credit for A and B


def test_tight_budget_never_starves_pts_and_refresh_near_tip_only_with_spare():
    p = window_plan([g("A", 600), g("B", 600)], budget=1, lines_done_today=False, lines_cost=3, extras=EX)
    assert p["calls"] == {"A": ["player_points"], "B": ["player_points"]} and not p["game_lines"]   # empty checks are free
    near = [g("A", 60, have={"player_points", "player_rebounds", "player_assists", "player_threes", "player_points_rebounds_assists"},
              tried={"player_points": 400})]
    assert window_plan(near, 1, True, 3, EX)["calls"] == {"A": ["player_points"]}
    assert window_plan(near, 0.5, True, 3, EX)["calls"] == {}


class FakeTOA:
    name, monthly_limit, results_reserve = "the_odds_api", 500, 52
    GAME_MARKETS = ["h2h", "spreads", "totals"]

    def __init__(self, evs):
        self.evs = evs

    def list_events(self, a, b):
        return self.evs, None


def test_decide_looks_24h_ahead_and_counts_spend_per_event(monkeypatch, tmp_path):
    monkeypatch.setenv("NBA_DATA_DIR", str(tmp_path))
    sys.modules.pop("scripts.odds_cycle", None)
    oc = importlib.import_module("scripts.odds_cycle")
    now = datetime(2026, 12, 2, 14, 0, tzinfo=timezone.utc)
    games = [{"game_id": f"G{i}", "tip_utc": (now + timedelta(hours=h)).isoformat(), "game_date_et": "2026-12-02", "status": 1,
              "home_team_id": 1610612737 + i, "away_team_id": 1610612750 + i} for i, h in enumerate((10, 20, 30))]
    monkeypatch.setattr(oc, "match_event", lambda h, a, s, gs, t: (h, "MATCHED"))
    prov = FakeTOA([("G0", "G0", "x", games[0]["tip_utc"]), ("G1", "G1", "x", games[1]["tip_utc"]), ("G2", "G2", "x", games[2]["tip_utc"])])
    st = OddsStore()
    go, calls, why, b = oc.toa_decide(prov, st, games, games, None, now)
    assert set(calls) == {"G0", "G1"} and b["window_games"] == 2           # the game 30 h away waits
    assert all(v[0] == "player_points" for v in calls.values()) and go
    r = FetchResult("the_odds_api", "v4/odds", (now + timedelta(minutes=5)).isoformat(), 200, True, n_events=1,
                    headers={"calls": [{"type": "props", "event": "G0", "cost": 2}]})
    r.markets_checked = [("G0", "PTS"), ("G0", "REB")]
    st.record(r, [], [{"provider_event_id": "G0", "game_id": "G0", "match_status": "MATCHED"}])
    assert st.event_spend("the_odds_api", "G0") == 2 and st.props_spend_since("the_odds_api", now.isoformat()) == 2
    _, calls2, _, b2 = oc.toa_decide(prov, st, games, games, None, now + timedelta(minutes=30))
    assert "G0" not in calls2 and b2["spent_on_window_games"] == 2         # checked 25 min ago, nothing posted: wait 2 h
