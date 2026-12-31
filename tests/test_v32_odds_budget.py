"""V32: The Odds API credits are shared by games of the ET slate; PTS for every game first, one game-lines sweep, extras."""
import importlib
import json
import sys
from datetime import datetime, timezone

import pytest

from nba_platform.odds.budget import day_plan, slate_allowance
from nba_platform.odds.providers import FetchResult
from nba_platform.odds.store import OddsStore


def test_share_follows_the_slate_and_a_short_schedule_cannot_inflate_it():
    big = slate_allowance(448, 32, 0, 11, 200, 30)
    small = slate_allowance(448, 32, 0, 3, 200, 30)
    assert big["daily_share"] == pytest.approx(small["daily_share"] * 11 / 3)
    # only 30 games stored for 30 remaining days: floored at 6.5/day, so the share stays ~1.9 credits per game
    short = slate_allowance(448, 32, 0, 11, 30, 30)
    assert short["per_game"] == pytest.approx((403 - 32) / 195, abs=0.01)
    assert short["remaining_today"] <= short["remaining_month"]


def test_pts_for_every_game_comes_before_game_lines_and_extras():
    # 3 games in this batch, 8 more later today, 12 credits: PTS for the 3, 8 kept, nothing left for lines or extras
    p = day_plan(12, 11, 3, lines_done=False, lines_due=True, n_markets=9)
    assert p == {**p, "prop_games": 3, "markets": 1, "game_lines": False, "kept_for_later_pts": 8}
    # last batch of the day with room: lines once, then REB/AST/... for the batch
    p = day_plan(12, 3, 3, lines_done=False, lines_due=True, n_markets=9)
    assert p["game_lines"] and p["markets"] == 3                 # 12 - 3 PTS - 3 lines = 6 -> 2 extra markets each
    # lines already bought today: never a second sweep
    assert not day_plan(30, 3, 3, lines_done=True, lines_due=True, n_markets=9)["game_lines"]
    # not enough for every batch game: as many PTS as fit, never beyond the share
    p = day_plan(2.5, 5, 5, lines_done=True, lines_due=True, n_markets=9)
    assert p["prop_games"] == 2 and p["markets"] == 1
    # lines not due yet: their 3 credits are kept for later instead of buying a 2nd market now
    p = day_plan(7, 2, 2, lines_done=False, lines_due=False, n_markets=9)
    assert not p["game_lines"] and p["markets"] == 2             # 7 - 2 PTS - 3 kept = 2 -> 1 extra each


def test_priority_order_matches_the_owner_request(monkeypatch, tmp_path):
    monkeypatch.setenv("NBA_DATA_DIR", str(tmp_path))
    sys.modules.pop("scripts.odds_cycle", None)
    oc = importlib.import_module("scripts.odds_cycle")
    assert oc.TOA_PROP_MARKETS[:5] == ["player_points", "player_rebounds", "player_assists", "player_threes", "player_points_rebounds_assists"]
    assert oc.TOA_PROP_MARKETS[-1] == "team_totals"
    day, d0, d1 = oc.et_day_bounds(datetime(2026, 12, 3, 3, 30, tzinfo=timezone.utc))   # 22:30 ET on Dec 2
    assert day == "2026-12-02" and d0.startswith("2026-12-02T05:00") and d1.startswith("2026-12-03T05:00")


def test_store_day_usage_excludes_results_call_and_reads_provider_counter():
    s = OddsStore()
    for t, ep, cost, rem in (("2026-12-02T06:00:00+00:00", "v4/odds", 3, "450"), ("2026-12-02T08:00:00+00:00", "v4/scores", 2, "448"),
                             ("2026-12-03T06:00:00+00:00", "v4/odds", 5, None)):
        r = FetchResult("the_odds_api", ep, t, 200, True, cost_units=cost, n_events=2,
                        headers={"x-requests-remaining": rem, "calls": [{"type": "game_lines"}]} if rem else {"calls": [{"type": "props"}]})
        s.record(r, [], [])
    assert s.usage_between("the_odds_api", "2026-12-02T05:00:00+00:00", "2026-12-03T05:00:00+00:00") == 5
    assert s.usage_between("the_odds_api", "2026-12-02T05:00:00+00:00", "2026-12-03T05:00:00+00:00", odds_only=True) == 3
    assert s.game_lines_between("the_odds_api", "2026-12-02T05:00:00+00:00", "2026-12-03T05:00:00+00:00")
    assert not s.game_lines_between("the_odds_api", "2026-12-03T05:00:00+00:00", "2026-12-04T05:00:00+00:00")
    assert s.last_remaining("the_odds_api") == 448


def test_health_warns_when_a_compared_shadow_has_no_pregame_snapshot(tmp_path):
    from nba_platform.db.store import Store
    from tests.test_v22 import _health_db, _load
    hl = _load("scripts/ci/health.py", "hl32")
    D, s = _health_db(tmp_path)
    ins = ("INSERT INTO forecast_snapshots (snapshot_id, game_id, refresh_window, created_at, model_name, model_version, input_hash, hashes, flag, context, seed, n_sims) "
           "VALUES (?,'G1','90M',?,'m','v','h','{}','OK','{}',1,10)")
    s.x(ins, ("S1", "2026-12-01T01:30:00+00:00"))
    s.commit()
    v14 = Store(str(tmp_path / "data" / "live" / "shadow_STACK_V14_USAGE.db"))
    v14.upsert_game({"game_id": "G1", "season": "2026-27", "game_date_et": "2026-11-30", "tip_utc": "2026-12-01T03:00:00+00:00",
                     "home_team_id": 1, "away_team_id": 2, "status": 1})
    v14.x(ins, ("T1", "2026-12-01T01:35:00+00:00"))
    v14.commit()
    v17 = Store(str(tmp_path / "data" / "live" / "shadow_STACK_V17_BOX_VOLUME.db"))
    v17.commit()
    h = hl.check(D, None, {}, datetime(2026, 12, 1, 2, 20, tzinfo=timezone.utc))
    w = [i for i in h["issues"] if i["code"] == "SHADOW_NO_PREGAME_SNAPSHOT"]
    assert [i["key"] for i in w] == ["G1:V17"]                       # V14 froze in time, V17 did not
    after = hl.check(D, None, {}, datetime(2026, 12, 1, 3, 30, tzinfo=timezone.utc))
    assert any(i["code"] == "SHADOW_NO_PREGAME_SNAPSHOT" and i["model"] == "V17" for i in after["incidents_new"])


def test_leftover_credits_buy_one_more_market_for_some_games_and_provider_uses_per_event_markets():
    p = day_plan(21.9, 9, 9, lines_done=False, lines_due=True, n_markets=9)       # 9 PTS + 3 lines = 12 -> 9.9 spare
    assert p["prop_games"] == 9 and p["markets"] == 2 and p["plus_one"] == 0      # one extra market (REB) for all 9
    p = day_plan(19, 9, 9, lines_done=False, lines_due=True, n_markets=9)         # 7 spare -> REB for 7 of 9
    assert p["markets"] == 1 and p["plus_one"] == 7 and p["spare_after"] == 0

    from nba_platform.odds.providers import TheOddsAPI

    class R:
        status_code, content = 200, b"{}"
        headers = {"x-requests-last": "1"}

        @staticmethod
        def json():
            return {"id": "E", "home_team": "a", "away_team": "b", "commence_time": "t", "bookmakers": []}

    asked = []

    class Sess:
        def get(self, url, params=None, headers=None, timeout=None):
            asked.append((url, params.get("markets")))
            return R()
    TheOddsAPI(key="k", session=Sess()).fetch("2026-12-02T00:00:00", "2026-12-03T00:00:00", prop_event_ids=["E1", "E2"],
                                              prop_markets={"E1": ["player_points", "player_rebounds"], "E2": ["player_points"]}, game_lines=False)
    assert [m for _, m in asked] == ["player_points,player_rebounds", "player_points"]


def test_line_states_actual_previous_and_rechecks_are_append_only():
    from nba_platform.odds.evaluate import line_state
    now = datetime(2026, 12, 2, 23, 0, tzinfo=timezone.utc)
    assert line_state("CURRENT", "2026-12-02T21:30:00+00:00", now) == "CURRENT"           # verified 90 min ago
    assert line_state("CURRENT", "2026-12-02T20:30:00+00:00", now) == "PREVIOUS"          # 150 min ago: never shown as current
    assert line_state("CURRENT", None, now) == "PREVIOUS"
    assert line_state("PREGAME_LAST", "2026-12-02T20:30:00+00:00", now) == "PREGAME_LAST"
    s = OddsStore()
    for t in ("2026-12-02T20:00:00+00:00", "2026-12-02T22:00:00+00:00"):
        r = FetchResult("the_odds_api", "v4/odds", t, 200, True, n_events=1)
        r.markets_checked = [("E1", "PTS")]
        s.record(r, [], [{"provider_event_id": "E1", "game_id": "G", "match_status": "MATCHED"}])
    assert s.last_checked("the_odds_api", "E1", "PTS") == "2026-12-02T22:00:00+00:00"
    assert s.last_checked("the_odds_api", "E1", "PTS", before="2026-12-02T21:00:00+00:00") == "2026-12-02T20:00:00+00:00"
    assert s.last_checked("the_odds_api", "E1", "REB") is None
    with pytest.raises(Exception):
        s.c.execute("DELETE FROM odds_checks")
