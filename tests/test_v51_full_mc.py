"""V51: V18-B rates option and the full Monte Carlo walk-forward (synthetic TEST-ONLY league)."""
import json
import os
import subprocess
import sys
from dataclasses import asdict

import numpy as np

from nba_platform.core.hashing import sha
from nba_platform.sim.rates import OpportunityRates, RatesConfig
from tests.synthetic import make_league
from tests.test_sim import add_box_stats

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
V14 = dict(k_use=50.0, hl_use_games=20.0)


def test_v18_fingerprint_unchanged_by_new_field():
    x = asdict(RatesConfig(**V14, role_prior=True))
    for k in ("pace_norm", "env_recent_games", "pbp_estimate", "box_volume", "role_prior_league", "use_gamma", "use_gamma_miss"):
        if x[k] == {"pace_norm": "league", "use_gamma": 1.0}[k] if k in ("pace_norm", "use_gamma") else not x[k]:
            x.pop(k)
    assert RatesConfig(**V14, role_prior=True).digest() == sha(x)
    assert RatesConfig(**V14, role_prior=True, role_prior_league="p3").digest() != RatesConfig(**V14, role_prior=True).digest()


def test_v18b_keeps_league_prior_only_for_3pt_share():
    logs, games, *_ = make_league()
    L, G = add_box_stats(logs, games)
    d = "2026-11-25"
    h, g = L[L.game_date_et < d], G[G.game_date_et < d]
    a = OpportunityRates(h, g, d, RatesConfig(**V14)).P
    b = OpportunityRates(h, g, d, RatesConfig(**V14, role_prior=True)).P
    c = OpportunityRates(h, g, d, RatesConfig(**V14, role_prior=True, role_prior_league="p3")).P
    assert np.allclose(c["p3"], a["p3"])                   # 3-point share: league prior (as V14)
    for k in ("use", "f_fga", "f_trip", "ast", "pct3", "oreb"):
        assert np.allclose(c[k], b[k]), k                   # everything else: band prior (as V18)


def test_full_mc_backtest_runs_and_is_coherent(tmp_path):
    logs, games, *_ = make_league(n_dates=34)
    L, G = add_box_stats(logs, games)
    L.to_pickle(tmp_path / "real_logs_v3.pkl"); G.to_pickle(tmp_path / "real_games_v3.pkl")
    env = {**os.environ, "NBA_DATA_DIR": str(tmp_path), "PYTHONPATH": ROOT}
    S = os.path.join(ROOT, "scripts", "research", "v51_full_mc.py")
    pre = str(tmp_path / "out" / "EXPLORATORY_s0")
    subprocess.run([sys.executable, S, "run", pre, "--period", "EXPLORATORY", "--start", "2026-11-18", "--end", "2026-11-23",
                    "--every", "2", "--sims", "800"], check=True, env=env)
    out = str(tmp_path / "v51.json")
    subprocess.run([sys.executable, S, "summarize", out, pre], check=True, env=env)
    r = json.load(open(out))
    ex = r["periods"]["EXPLORATORY"]
    assert ex["games"] > 0 and set(ex["variants"]) == {"V14", "V18", "V18B"}
    for v in ex["variants"].values():
        co = v["coherence"]
        assert co["accounting_ok_rate"] == 1.0 and co["inactive_with_minutes"] == 0
        assert co["team_vs_player_points_max_gap"] < 1e-6
        assert {"PTS", "PRA", "FGA", "FTA", "AST", "REB", "3PA", "MIN"} <= set(v["markets"])
    assert {"V18-V14", "V18B-V14", "V18B-V18"} == set(ex["paired"])
    assert r["v18b_selection"]["verdict"] in ("POTENTIAL", "NO_POTENTIAL")


def test_periods_and_selection_rule_frozen():
    src = open(os.path.join(ROOT, "scripts", "research", "v51_full_mc.py")).read()
    assert '"EXPLORATORY": ("2026-11-01", "2026-12-09", 1), "HOLDOUT": ("2026-01-05", "2026-03-31", 3)' in src
    assert 'SEL_GUARD = ("FGA", "FTA", "3PA", "REB", "AST", "MIN")' in src


def test_v18b_shadow_registered_with_own_preregistration():
    src = open(os.path.join(ROOT, "scripts", "prospective_cycle.py")).read()
    assert '"STACK_V18B_ROLE": {"k_use": 50.0, "hl_use_games": 20.0, "role_prior": True, "role_prior_league": "p3",' in src
    assert '"STACK_V18_ROLE": {"k_use": 50.0, "hl_use_games": 20.0, "role_prior": True}' in src      # V18 unchanged
    usrc = open(os.path.join(ROOT, "scripts", "ci", "urgent.py")).read()
    assert 'MAIN_STACK = "STACK_V18B_ROLE"' in usrc and '"STACK_V18_ROLE"' in usrc
    import importlib.util
    sp = importlib.util.spec_from_file_location("v18b", os.path.join(ROOT, "scripts", "eval", "v18b_compare.py"))
    M = importlib.util.module_from_spec(sp); sp.loader.exec_module(M)
    import v18_compare as V18
    assert M.SHADOW == "STACK_V18B_ROLE" and V18.MIN_GAMES == 30 and V18.TOTAL_NOT_WORSE == 0.25
    assert V18.MUST_IMPROVE == ("PTS", "PRA") and V18.NOT_WORSE == ("FGA", "FTA", "3PA", "REB", "AST", "MIN")
    assert V18.REF_DB == "shadow_STACK_V14_USAGE.db"
    r = M.compare("/nonexistent")
    assert r["status"] == "PENDING" and r["shadow"] == "STACK_V18B_ROLE"
