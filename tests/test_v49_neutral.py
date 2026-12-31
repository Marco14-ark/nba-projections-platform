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


def test_neutral_game_with_unflagged_snapshot_is_rechecked():
    import json
    from nba_platform.pipeline.autopilot import Autopilot

    class S:
        def __init__(self, ctx):
            self.ctx = ctx

        def latest_forecast(self, gid):
            return None if self.ctx is None else {"context": json.dumps(self.ctx)}
    a = object.__new__(Autopilot)
    final, reg = {"game_id": "0062600001"}, {"game_id": "0022601216"}
    a.s = S({"window": "INITIAL"})
    assert a.neutral_unflagged(final) and not a.neutral_unflagged(reg)
    a.s = S({"window": "RECHECK", "neutral_site": True})
    assert not a.neutral_unflagged(final)                 # once re-forecast as neutral: back to the normal windows
    a.s = S(None)
    assert not a.neutral_unflagged(final)                 # no snapshot yet: the INITIAL window handles it


def test_role_prior_off_keeps_champion_and_v14_fingerprints():
    from nba_platform.sim.rates import RatesConfig
    from dataclasses import asdict
    from nba_platform.core.hashing import sha
    d = asdict(RatesConfig())
    for cfg in (RatesConfig(), RatesConfig(k_use=50.0, hl_use_games=20.0)):
        x = asdict(cfg)
        for k in ("pace_norm", "hl_use_games", "env_recent_games", "pbp_estimate", "box_volume", "role_prior", "role_prior_league", "use_gamma", "use_gamma_miss"):
            if x[k] == {"pace_norm": "league", "use_gamma": 1.0}[k] if k in ("pace_norm", "use_gamma") else not x[k]:
                x.pop(k)
        assert cfg.digest() == sha(x)                       # role_prior=False leaves the digest byte-identical
    assert RatesConfig(role_prior=True).digest() != RatesConfig().digest()
    assert "role_prior" in d


def test_v18_role_shadow_registered_and_prioritised():
    import os
    import importlib.util
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    src = open(os.path.join(root, "scripts", "prospective_cycle.py")).read()
    assert '"STACK_V18_ROLE": {"k_use": 50.0, "hl_use_games": 20.0, "role_prior": True}' in src
    assert '"STACK_V14_USAGE": {"k_use": 50.0, "hl_use_games": 20.0}' in src            # V14 itself unchanged
    spec = importlib.util.spec_from_file_location("urg50", os.path.join(root, "scripts", "ci", "urgent.py"))
    u = importlib.util.module_from_spec(spec); spec.loader.exec_module(u)
    assert "STACK_V18_ROLE" in u.PRIORITY_SHADOWS
    v = open(os.path.join(root, "scripts", "eval", "v18_compare.py")).read()
    assert 'MIN_GAMES = 30' in v and 'REF_DB = "shadow_STACK_V14_USAGE.db"' in v
