"""V53: pre-game role categories and the role Over/Under walk-forward (synthetic TEST-ONLY league)."""
import json
import os
import subprocess
import sys

import pandas as pd

from nba_platform.eval.roles import category, key_out, roles_on, usage_rows
from tests.synthetic import make_league
from tests.test_sim import add_box_stats

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_category_thresholds_frozen():
    assert category(34, 0.30, 10) == "ESTRELLA"
    assert category(34, 0.20, 10) == "TITULAR_SECUNDARIO"
    assert category(25, 0.30, 10) == "TITULAR_SECUNDARIO"
    assert category(18, 0.30, 10) == "ROL"
    assert category(8, 0.30, 10) == "SUPLENTE"
    assert category(34, 0.30, 4) == "SIN_HISTORIA"


def test_roles_use_only_games_before_date():
    logs, games, *_ = make_league()
    L, _ = add_box_stats(logs, games)
    U = usage_rows(L)
    d = sorted(L.game_date_et.unique())[20]
    a = roles_on(U, d)
    L2 = L.copy()
    L2.loc[L2.game_date_et >= d, "minutes"] = 48.0          # future games changed: roles must not move
    assert roles_on(usage_rows(L2), d) == a
    usg = [v[2] for v in a.values()]
    assert 0.1 < sum(usg) / len(usg) < 0.3                     # usage rates average ~ 1/5 of team uses
    star = next(p for p, v in a.items())
    assert key_out({star: ("ESTRELLA", 30.0, 0.3, 10)}, [star]) == (1, 9.0)
    assert key_out(a, []) == (0, 0.0)


def test_role_mc_runs_and_summarizes(tmp_path):
    logs, games, *_ = make_league(n_dates=34)
    L, G = add_box_stats(logs, games)
    L.to_pickle(tmp_path / "real_logs_v3.pkl"); G.to_pickle(tmp_path / "real_games_v3.pkl")
    env = {**os.environ, "NBA_DATA_DIR": str(tmp_path), "PYTHONPATH": ROOT}
    S = os.path.join(ROOT, "scripts", "research", "v53_role_mc.py")
    pres = []
    for per in ("EXPLORATORY", "HOLDOUT"):
        pre = str(tmp_path / "out" / f"{per}_s0")
        subprocess.run([sys.executable, S, "run", pre, "--period", per, "--start", "2026-11-10", "--end", "2026-11-23",
                        "--every", "1", "--sims", "400"], check=True, env=env)
        pres.append(pre)
    out = str(tmp_path / "v53.json")
    subprocess.run([sys.executable, S, "summarize", out, *pres], check=True, env=env)
    r = json.load(open(out))
    ex = r["periods"]["EXPLORATORY"]
    assert set(ex["variants"]) == {"CHAMPION", "V14", "V18B"}
    assert ex["variants"]["V18B"]["accounting_ok_rate"] == 1.0
    assert "ALL" in ex["variants"]["V14"]["categories"] and "corrections" in ex
    assert set(ex["paired_variants"]) == {"V18B-V14", "V18B-CHAMPION", "V14-CHAMPION"}
    assert isinstance(r["demonstrable_biases"], list)
    P = pd.read_pickle(pres[0] + ".rows.pkl")
    assert (P.groupby(["variant", "game_id", "player_id"]).size() == 1).all()


def _c2():
    import importlib.util
    sp = importlib.util.spec_from_file_location("v53c2", os.path.join(ROOT, "scripts", "eval", "v53_c2_compare.py"))
    M = importlib.util.module_from_spec(sp); sp.loader.exec_module(M)
    return M


def test_c2_preregistration_frozen():
    M = _c2()
    assert (M.SHADOW, M.FROM_DATE, M.MIN_GAMES, M.MIN_LINES) == ("STACK_V18B_ROLE", "2026-12-12", 30, 300)
    assert (M.CAT_MIN, M.MKT_MIN, M.GUARD) == (50, 100, 0.005)
    assert M.CATS == ("TITULAR_SECUNDARIO", "ROL", "SUPLENTE")
    P = json.load(open(M.PARAMS))
    assert P["stack"] == "STACK_V18B_ROLE" and P["fitted_through"] < M.FROM_DATE      # no sample game in the fit
    assert not any(k.startswith("ESTRELLA") for k in P["params"])                        # stars never recalibrated
    assert set(P["params"]) == {f"{c}|{m}" for c in M.CATS for m in M.MKTS}


def test_c2_apply_and_pending():
    M = _c2()
    params = {"ROL|PTS": {"a": 0.0, "b": 1.0}, "SUPLENTE|REB": {"a": -0.2, "b": 0.5}}
    assert abs(M.apply_c2(params, "ROL", "PTS", 0.7) - 0.7) < 1e-9                       # identity
    assert M.apply_c2(params, "ESTRELLA", "PTS", 0.7) is None
    q = M.apply_c2(params, "SUPLENTE", "REB", 0.8)
    assert 0.5 < q < 0.8                                                                  # shrunk toward the base rate
    r = M.compare("/nonexistent")
    assert r["status"] == "PENDING" and r["shadow"] == "STACK_V18B_ROLE"


def test_cycle_runs_c2_compare_and_exports_it():
    wf = open(os.path.join(ROOT, ".github", "workflows", "maintenance.yml")).read()
    assert "scripts/eval/v53_c2_compare.py state/data/live/v53_c2_compare.json" in wf
    assert '"v53_c2_compare.json"' in open(os.path.join(ROOT, "scripts", "export_web.py")).read()
