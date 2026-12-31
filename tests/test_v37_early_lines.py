"""V57: credits are only spent near tip, PTS first for every game, then extras inside the per-game share; empty checks are free.
(Replaces the V37 plan, which bought lines up to 24 h before tip: they had expired when the game came.)"""
import importlib
import sys
from datetime import datetime, timedelta, timezone

from nba_platform.odds.budget import month_pool, window_plan
from nba_platform.odds.providers import FetchResult
from nba_platform.odds.store import OddsStore

EX = ["player_rebounds", "player_assists", "player_threes", "player_points_rebounds_assists"]


def g(eid, tip_min, have=(), tried=None, spent=0):
    return {"eid": eid, "tip_min": tip_min, "have": set(have), "tried": tried or {}, "spent": spent}


def test_nothing_is_bought_far_from_tip_and_pts_comes_first_for_every_near_game():
    p = window_plan([g("A", 60), g("B", 85), g("C", 600)], 1.5, EX)
    assert p["calls"] == {"A": ["player_points", "player_rebounds"], "B": ["player_points"]}        # 3 credits, C waits
    assert window_plan([g("A", 60), g("B", 85)], 0.5, EX)["calls"] == {"A": ["player_points"]}


def test_a_market_is_bought_once_near_tip_and_an_empty_answer_is_asked_again():
    assert window_plan([g("A", 25, have=["player_points", "player_rebounds"], spent=2)], 2.2, EX)["calls"] == {}
    assert window_plan([g("A", 25, tried={"player_points": 60})], 1, EX)["calls"] == {"A": ["player_points"]}
    assert window_plan([g("A", 25, tried={"player_points": 5})], 1, EX)["calls"] == {}


def test_the_last_credits_of_the_month_are_usable():
    assert month_pool(500, 476, 24, 2, 1) == {"left": 24, "margin": 1, "pool": 21}                   # Dec 31: the old plan gave 0
    assert month_pool(500, 0, None, 62, 31)["pool"] == 413
    assert month_pool(500, 100, 30, 10, 5)["pool"] == 15                                             # the provider's counter wins


class FakeTOA:
    name, monthly_limit, results_reserve = "the_odds_api", 500, 52
    GAME_MARKETS = ["h2h", "spreads", "totals"]

    def __init__(self, evs):
        self.evs = evs

    def list_events(self, a, b):
        return self.evs, None


def test_decide_spends_near_tip_only_and_never_twice(monkeypatch, tmp_path):
    monkeypatch.setenv("NBA_DATA_DIR", str(tmp_path))
    sys.modules.pop("scripts.odds_cycle", None)
    oc = importlib.import_module("scripts.odds_cycle")
    now = datetime(2026, 12, 2, 14, 0, tzinfo=timezone.utc)
    games = [{"game_id": f"G{i}", "tip_utc": (now + timedelta(minutes=m)).isoformat(), "game_date_et": "2026-12-02", "status": 1,
              "home_team_id": 1610612737 + i, "away_team_id": 1610612750 + i} for i, m in enumerate((87, 90, 600))]
    monkeypatch.setattr(oc, "match_event", lambda h, a, s, gs, t: (h, "MATCHED"))
    prov = FakeTOA([(x["game_id"], x["game_id"], "x", x["tip_utc"]) for x in games])
    st = OddsStore()
    go, calls, why, b = oc.toa_decide(prov, st, games, games, None, now)
    assert set(calls) == {"G0", "G1"} and all(v[0] == "player_points" for v in calls.values())
    assert go                                                               # two games near now, one later: the sweep goes now
    assert oc.toa_decide(prov, st, games, games, None, now - timedelta(hours=2))[:3] == (False, {}, "NO_GAMES_NEAR_TIP")
    r = FetchResult("the_odds_api", "v4/odds", (now + timedelta(minutes=1)).isoformat(), 200, True, n_events=1,
                    headers={"calls": [{"type": "props", "event": "G0", "cost": 1}]})
    r.markets_checked = [("G0", "PTS"), ("G1", "PTS")]
    quote = {"provider": "the_odds_api", "book": "b", "provider_event_id": "G0", "game_id": "G0", "kind": "PLAYER", "market": "PTS", "player_key": "x",
             "side": "over", "line": 20.5, "price": 1.9, "match_status": "MATCHED"}
    st.record(r, [quote], [{"provider_event_id": "G0", "game_id": "G0", "match_status": "MATCHED"}])
    calls2 = oc.toa_decide(prov, st, games, games, None, now + timedelta(minutes=30))[1]
    assert "player_points" not in calls2.get("G0", []) and calls2["G1"][0] == "player_points"
