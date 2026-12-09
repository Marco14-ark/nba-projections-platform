"""V49: neutral site (NBA Cup Championship) removes every home edge — rating anchor, lineup rating, rotation script
and shot efficiency — while ordinary games are unchanged."""
from nba_platform.pipeline.autopilot import is_neutral
from nba_platform.rating.team_rating import LineupRating, PointDiffRating
from nba_platform.sim.game_sim import GameSimulator


def test_final_is_neutral_and_regular_games_are_not():
    assert is_neutral({"game_id": "0062600001"}) is True
    assert is_neutral({"game_id": "0022601229"}) is False      # semifinal: played at the higher seed's arena
    assert is_neutral({"game_id": "0022601216"}) is False


def test_point_diff_rating_drops_home_edge_only_when_neutral():
    r = object.__new__(PointDiffRating)
    r.ratings, r.home_edge = {1: 3.0, 2: 1.0}, 2.5
    assert r.margin(1, 2) == 4.5 and r.margin(1, 2, neutral=True) == 2.0
    assert r.margin(1, 2, neutral=True) == -r.margin(2, 1, neutral=True)   # symmetric: no side is "home"


def test_lineup_rating_neutral_keeps_total_and_removes_margin_edge():
    r = object.__new__(LineupRating)
    r.mean_ortg, r.home_off, r.b2b_effect = 112.0, 2.0, 0.0
    r.team_ratings = lambda mins: (0.0, 0.0)
    h, n = r.predict({}, {}, 100.0), r.predict({}, {}, 100.0, neutral=True)
    assert abs(h["margin"] - 2.0) < 1e-9 and abs(n["margin"]) < 1e-9
    assert abs(h["total"] - n["total"]) < 1e-9


def test_simulator_rating_margin_and_efficiency_neutral():
    class M:
        ratings, home_edge = {1: 1.0, 2: 0.0}, 2.0
    s = object.__new__(GameSimulator)
    s.m = M()
    assert s.rating_margin(1, 2) == 3.0
    s._neutral = True
    assert s.rating_margin(1, 2) == 1.0
    import os
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    src = open(os.path.join(root, "nba_platform", "sim", "game_sim.py")).read()
    assert 'h_eff = 1.0 if getattr(self, "_neutral", False) else self.r.home_eff' in src
