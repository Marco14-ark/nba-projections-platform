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
