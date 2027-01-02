"""V58 prospective tracking: only V58 snapshots count and nothing is concluded early."""
import importlib.util, json, os, sys
import numpy as np
import pandas as pd
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
pytest.importorskip("scipy")


def _t():
    s = importlib.util.spec_from_file_location("v58t", os.path.join(ROOT, "scripts", "eval", "v58_tracking.py"))
    m = importlib.util.module_from_spec(s); s.loader.exec_module(m)
    return m


def test_settings_are_those_of_production():
    T = _t()
    from nba_platform.minutes.engine import MinutesConfig
    from nba_platform.sim.rates import RatesConfig
    s = importlib.util.spec_from_file_location("fl58", os.path.join(ROOT, "scripts", "ci", "fastlane.py"))
    f = importlib.util.module_from_spec(s); s.loader.exec_module(f)
    a = f.stack_args("STACK_V18B_ROLE")
    assert T.DIGEST == MinutesConfig(**json.loads(a[3])).digest() + ":" + RatesConfig(**json.loads(a[5])).digest()


def test_no_verdict_before_enough_games_and_interval_decides():
    T = _t()
    good = {"ci95": [-0.05, -0.01]}
    assert T.verdict(good, T.MIN_GAMES - 1) == "INSUFFICIENT_DATA"
    assert T.verdict(good, T.MIN_GAMES) == "IMPROVED"
    assert T.verdict({"ci95": [-0.05, 0.01]}, 500) == "NOT_SHOWN" and T.verdict({"ci95": [0.01, 0.05]}, 500) == "WORSE"


def test_change_measures_the_distance_to_the_champion_on_both_sides():
    T = _t()
    f = lambda tag, d: pd.DataFrame({"g": [f"{tag}{i // 5}" for i in range(200)], "y": 10.0, "m": 10.0, "m_ch": 10.0, "crps": 3.0 + d, "crps_ch": 3.0})
    c = T.change(f("a", -0.2), f("b", -0.05))
    assert abs(c["value"] + 0.15) < 1e-9 and c["ci95"][1] < 0
    assert T.change(f("a", 0.0).head(20), f("b", 0.0)) is None


def test_means_distributions_and_over_under_are_reported_apart():
    T = _t()
    from nba_platform.minutes.engine import MinutesConfig  # noqa: F401
    rng = np.random.default_rng(3)
    y = rng.poisson(12, 400)
    from v56_monitor import score
    c = np.bincount(rng.poisson(12, 20000)).tolist()
    wide = np.bincount(rng.negative_binomial(4, 4 / 16, 20000)).tolist()
    for counts, lo, hi in ((c, .8, 1.2), (wide, 0, .6)):
        s = [score(0, counts, v) for v in y]
        q = pd.DataFrame({"g": [f"g{i // 20}" for i in range(400)], "role": ["ESTRELLA", "SUPLENTE"] * 200, "mk": "PTS", "gone": "NONE", "y": y.astype(float), "m": [v[0] for v in s],
                          "crps": [v[2] for v in s], "pit": [v[3] for v in s], "pit2": [v[4] for v in s], "in50": [float(v[5]) for v in s], "in80": [float(v[6]) for v in s]})
        o = pd.DataFrame({"g": q.g, "mk": "PTS", "p": .5, "book": .5, "y": (y > 11.5).astype(float), "v58": True, "role": q.role, "med": 12.0, "line": 11.5, "act": q.y,
                          "lead": [30.0, 200.0, 30.0, 30.0] * 100})
        r = T.separate(q, o)
        assert lo < r["distributions"]["ALL"]["PTS"]["width"] < hi                       # right width ~1; a distribution too wide < 1
        assert r["means"]["ESTRELLA"]["PTS"]["n"] == 200 and abs(r["means"]["ALL"]["PTS"]["bias"]) < 1
        assert r["over_under"]["ALL"]["all"]["n"] == 400 and r["over_under"]["ALL"]["current"]["n"] == 300
    assert T.quotes(o)["status"] == "INSUFFICIENT_DATA"


def test_new_team_counts_games_with_the_new_team_and_shows_who_was_not_projected():
    T = _t()
    L = pd.DataFrame([(f"00226{i:05d}", "P1", 1 if i < 12 else 2, f"2026-11-{i + 1:02d}", 1, 30.0 if i < 12 else 10.0) for i in range(22)]
                     + [("0012600001", "P2", 1, "2026-10-01", 1, 30.0), ("0022600001", "P2", 2, "2026-11-02", 1, 30.0)],
                     columns=["game_id", "player_id", "team_id", "game_date_et", "played", "minutes"])
    m = T.moves(L)
    assert len(m) == 8 and m["0022600012", "P1"] == (0, 30.0) and m["0022600019", "P1"] == (7, 30.0)      # preseason is not a move
    q = pd.DataFrame({"g": ["a", "b"], "pid": "P1", "v58": True, "grp": "REGULAR_GAMES_1_3", "lineup": "CONFIRMED_STARTER", "mk": "MIN", "y": [30.0, 30.0], "m": [20.0, np.nan]})
    r = T.new_team(q)["REGULAR_GAMES_1_3"]["MIN"]["ALL"]
    assert (r["n"], r["not_projected"], r["bias"]) == (1, 1, -10.0) and "bias_ci95" not in r
