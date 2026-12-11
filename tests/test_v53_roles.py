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
