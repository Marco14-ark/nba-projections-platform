"""V50 WALK-FORWARD BACKTEST (research only): role-band priors for player rates (RatesConfig.role_prior).

  python scripts/research/v50_role_prior.py DB OUT.json --start D --end D [--every 2]

For each test date d, the opportunity-rates model is fitted ONLY on games strictly before d (the same code the stacks
run; leakage guard in OpportunityRates) under each variant, and every player who played on d is scored GIVEN his real
on-court opportunity (team possessions, misses and teammate makes while he was on court). This isolates the rates from
the minutes model and from the simulation: the error is purely "per-opportunity" (usage, shot mix, shooting, FT, rebound
and assist rates). Opponent and home factors are omitted for every variant alike.

Variants: CHAMPION (RatesConfig()), V14 (k_use 50, usage half-life 20), V14_ROLE (V14 + role_prior), CH_ROLE.
Metrics per market (PTS, FGA, 3PA, FTA, REB, AST): bias and MAE per player-game, by pre-game minutes band, and the paired
difference V14_ROLE - V14 with a game-clustered bootstrap 95% CI. Official play-by-play rows only (ground truth)."""
from __future__ import annotations

import argparse
import json
import os
import sys

import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from nba_platform.sim.rates import OpportunityRates, RatesConfig  # noqa: E402
import v28_rates_estimation as V28  # noqa: E402

VARIANTS = {"CHAMPION": {}, "V14": {"k_use": 50.0, "hl_use_games": 20.0},
            "V14_ROLE": {"k_use": 50.0, "hl_use_games": 20.0, "role_prior": True}, "CH_ROLE": {"role_prior": True}}
MKTS = ("PTS", "FGA", "3PA", "FTA", "REB", "AST")
BANDS = [0, 15, 25, 32, 60]


def predict(r, x):
    use = r["use"] * x.team_poss_on
    fga = use * r["f_fga"]
    fg3a = fga * r["p3"]
    fg2a = fga - fg3a
    trips = use * r["f_trip"]
    fta = trips * r["fta_trip"]
    pts = 3 * fg3a * r["pct3"] + 2 * fg2a * (r["prim"] * r["pctrim"] + (1 - r["prim"]) * r["pctmid"]) + fta * r["pctft"]
    reb = r["oreb"] * x.team_miss_on + r["dreb"] * x.opp_miss_on
    ast = r["ast"] * (x.team_fgm_on - x.fgm)
    return {"PTS": pts, "FGA": fga, "3PA": fg3a, "FTA": fta, "REB": reb, "AST": ast}


def boot(d, reps=2000, seed=3):
    g = pd.Series(d)
    s, n = g.apply(sum).to_numpy(), g.apply(len).to_numpy()
    idx = np.random.default_rng(seed).integers(0, len(g), (reps, len(g)))
    bs = s[idx].sum(1) / n[idx].sum(1)
    return [round(float(np.percentile(bs, 2.5)), 4), round(float(np.percentile(bs, 97.5)), 4)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("db"), ap.add_argument("out")
    ap.add_argument("--start", required=True), ap.add_argument("--end", required=True), ap.add_argument("--every", type=int, default=2)
    a = ap.parse_args()
    logs, games = V28.load(a.db)
    games = games[games.game_id.isin(logs.dropna(subset=["team_poss_on"]).game_id)]
    logs = logs[logs.game_id.isin(games.game_id)]
    dates = sorted(d for d in games.game_date_et.unique() if a.start <= d <= a.end)[::a.every]
    rows = []
    for d in dates:
        hist, gh = logs[logs.game_date_et < d], games[games.game_date_et < d]
        R = {k: OpportunityRates(hist, gh, d, RatesConfig(**v)) for k, v in VARIANTS.items()}
        mpg = hist[hist.played == 1].sort_values("game_date_et").groupby("player_id")["minutes"].apply(lambda s: s.tail(10).mean())
        day = logs[(logs.game_date_et == d) & (logs.played == 1)].dropna(subset=["team_poss_on", "ft_trips", "team_miss_on", "opp_miss_on", "team_fgm_on"])
        for x in day.itertuples():
            if x.player_id not in R["CHAMPION"].P.index or x.team_poss_on <= 0:
                continue
            act = {"PTS": x.pts, "FGA": x.fga, "3PA": x.fg3a, "FTA": x.fta, "REB": x.oreb + x.dreb, "AST": x.ast}
            rec = {"date": d, "gid": x.game_id, "pid": x.player_id, "mpg": float(mpg.get(x.player_id, 0.0)), "act": act}
            for k, Rk in R.items():
                rec[k] = predict(Rk.P.loc[x.player_id].to_dict(), x)
            rows.append(rec)
        print(d, len(rows), flush=True)
    out = {"dates": [dates[0], dates[-1], len(dates)], "n": len(rows), "games": len({r["gid"] for r in rows}), "markets": {}}
    for mk in MKTS:
        blk = {}
        for k in VARIANTS:
            e = np.array([r[k][mk] - r["act"][mk] for r in rows])
            blk[k] = {"bias": round(float(e.mean()), 4), "mae": round(float(np.abs(e).mean()), 4), "bands": {}}
            for lo, hi in zip(BANDS[:-1], BANDS[1:]):
                m = np.array([lo <= r["mpg"] < hi for r in rows])
                if m.any():
                    blk[k]["bands"][f"{lo}-{hi}"] = {"n": int(m.sum()), "bias": round(float(e[m].mean()), 4), "mae": round(float(np.abs(e[m]).mean()), 4),
                                                    "pred_over_act": round(float(sum(r[k][mk] for r, mm in zip(rows, m) if mm) / max(1e-9, sum(r["act"][mk] for r, mm in zip(rows, m) if mm))), 4)}
        for a_, b_ in (("V14_ROLE", "V14"), ("CH_ROLE", "CHAMPION"), ("V14", "CHAMPION")):
            dd = {}
            for r in rows:
                dd.setdefault(r["gid"], []).append(abs(r[a_][mk] - r["act"][mk]) - abs(r[b_][mk] - r["act"][mk]))
            blk[f"{a_}-{b_}_mae"] = {"diff": round(float(np.mean([v for l in dd.values() for v in l])), 4), "ci95": boot(dd)}
        out["markets"][mk] = blk
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    json.dump(out, open(a.out, "w"), indent=1)
    for mk, b in out["markets"].items():
        print(mk, {k: (b[k]["bias"], b[k]["mae"]) for k in VARIANTS}, b["V14_ROLE-V14_mae"], b["CH_ROLE-CHAMPION_mae"])


if __name__ == "__main__":
    main()
