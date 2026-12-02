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
