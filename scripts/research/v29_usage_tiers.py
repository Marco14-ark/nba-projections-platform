"""V29 STUDY (research only): is the Champion's points projection biased by offensive-volume tier, and where does the
error come from (minutes, shot volume, efficiency)? Walk-forward on official play-by-play games, no sportsbook data.

  python scripts/research/v29_usage_tiers.py DB OUT_PREFIX --start D --end D [--every 2] [--sims 2000]
         [--variants ORACLE,STALE7,ESTIMATED7]

Tier = rank by (FGA + 0.44 FTA) per game over the season to date, games strictly BEFORE the test date (>= 5 games):
T1 top 30, T2 31-100, T3 rest. Projections are the walk-forward simulation means (same engine as production);
results are scored only after the fact. Variants STALEk / ESTIMATEDk reuse the V28 rates inputs (lag k days).
Writes OUT_PREFIX.rows.pkl (one row per player-game-variant) and OUT_PREFIX.json (summary)."""
from __future__ import annotations

import argparse
import json
import math
import os
import sys

import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nba_platform.sim.validate as V  # noqa: E402
from nba_platform.sim.rates import OpportunityRates  # noqa: E402
import v28_rates_estimation as V28  # noqa: E402

MK = {"PTS": ["pts"], "FGA": ["fga"], "3PA": ["fg3a"], "FTA": ["fta"], "MIN": ["minutes"], "REB": ["reb"], "AST": ["ast"],
      "3PM": ["fg3m"], "PRA": ["pts", "reb", "ast"]}


def tiers(logs: pd.DataFrame, dates: list[str]) -> dict:
    p = logs[logs.played == 1][["player_id", "game_date_et", "fga", "fta"]].copy()
    p["shots"] = p.fga + 0.44 * p.fta
    out = {}
    for d in dates:
        season0 = f"{int(d[:4]) - (0 if int(d[5:7]) >= 8 else 1)}-08-01"
        h = p[(p.game_date_et < d) & (p.game_date_et >= season0)]
        g = h.groupby("player_id")["shots"].agg(["mean", "count"])
        g = g[g["count"] >= 5].sort_values("mean", ascending=False)
        out[d] = {pid: k + 1 for k, pid in enumerate(g.index)}
    return out


CFGS = {"USAGE_V2": dict(k_use=50.0, hl_use_games=20.0)}     # V29 challenger candidate (usage prior only)


def run(variant, logs, games, dates, sims):
    cfg = None
    if variant in CFGS:
        from nba_platform.sim.rates import RatesConfig
        cfg = RatesConfig(**CFGS[variant])
        mode, lag = "ORACLE", 0
    elif variant == "ORACLE":
        mode, lag = "ORACLE", 0
    else:
        mode, lag = variant.rstrip("0123456789"), int(variant[len(variant.rstrip("0123456789")):])
    V.OpportunityRates = V28.make_rates_factory(mode, lag, logs, games)
    try:
        props, gms = V.walk_forward(logs, games, dates, n_sims=sims, seed=17, markets=MK, rates_cfg=cfg)
    finally:
        V.OpportunityRates = OpportunityRates
    w = props.pivot_table(index=["date", "game_id", "player_id"], columns="market",
                          values=["mean", "actual", "crps", "p_over", "over", "p10", "p90"]).reset_index()
    w.columns = ["_".join([c for c in col if c]).lower() for col in w.columns]
    extra = props[props.market == "PTS"][["game_id", "player_id", "minutes_pred", "minutes_actual", "exp_starter", "absent_rot_min",
                                          "flag_return", "line"]].assign(p_over=props.loc[props.market == "PTS", "p_over"],
                                                                         over=props.loc[props.market == "PTS", "over"])
    w = w.merge(extra, on=["game_id", "player_id"], how="left")
    w["variant"] = variant
    gms["variant"] = variant
    return w, gms


def summarize(rows: pd.DataFrame, gms: pd.DataFrame) -> dict:
    out = {}
    for var, R in rows.groupby("variant"):
        o = {}
        for t, S in R.groupby("tier"):
            n = len(S)
            M_h, M_a = S.minutes_pred.sum(), S.minutes_actual.sum()
            Sh = (S.mean_fga + 0.44 * S.mean_fta).sum(); Sa = (S.actual_fga + 0.44 * S.actual_fta).sum()
            P_h, P_a = S.mean_pts.sum(), S.actual_pts.sum()
            e = S.mean_pts - S.actual_pts
            gse = e.groupby(S.game_id).sum()
            gn = e.groupby(S.game_id).size()
            rng = np.random.default_rng(1)
            idx = rng.integers(0, len(gse), (1000, len(gse)))
            bs = gse.to_numpy()[idx].sum(1) / gn.to_numpy()[idx].sum(1)
            ok = S.p_over.notna()
            o[t] = {"n": n, "games": int(S.game_id.nunique()),
                    "pts_proj": round(P_h / n, 2), "pts_actual": round(P_a / n, 2), "pts_bias": round(float(e.mean()), 3),
                    "pts_bias_ci95": [round(float(np.percentile(bs, 2.5)), 3), round(float(np.percentile(bs, 97.5)), 3)],
                    "pts_mae": round(float(e.abs().mean()), 3),
                    "min_bias": round(float((S.minutes_pred - S.minutes_actual).mean()), 3),
                    "fga_bias": round(float((S.mean_fga - S.actual_fga).mean()), 3),
                    "fg3a_bias": round(float((S.mean_3pa - S.actual_3pa).mean()), 3),
                    "fta_bias": round(float((S.mean_fta - S.actual_fta).mean()), 3),
                    "decomp_log_pct": {"total": round(100 * math.log(P_a / P_h), 2), "minutes": round(100 * math.log(M_a / M_h), 2),
                                       "volume": round(100 * math.log((Sa / M_a) / (Sh / M_h)), 2),
                                       "efficiency": round(100 * math.log((P_a / Sa) / (P_h / Sh)), 2)},
                    "pseudo_line_p_over_mean": round(float(S.p_over[ok].mean()), 4) if ok.any() else None,
                    "pseudo_line_real_over": round(float(S.over[ok].mean()), 4) if ok.any() else None}
        # within-team share by tier
        R2 = R.assign(team_tot_h=R.groupby(["game_id", "team_id"]).mean_pts.transform("sum"),
                      team_tot_a=R.groupby(["game_id", "team_id"]).actual_pts.transform("sum"))
        sh = R2.groupby(["tier", "game_id", "team_id"]).agg(h=("mean_pts", "sum"), a=("actual_pts", "sum"),
                                                            th=("team_tot_h", "first"), ta=("team_tot_a", "first")).reset_index()
        o["team_share"] = {t: {"proj": round(float((x.h / x.th).mean()), 4), "actual": round(float((x.a / x.ta).mean()), 4), "team_games": len(x)}
                           for t, x in sh.groupby("tier")}
        g = gms[gms.variant == var]
        o["game_total_bias"] = round(float((g.model_total - g.actual_total).mean()), 3)
        o["team_pts_sum_bias_per_team"] = round(float((R.mean_pts.sum() - R.actual_pts.sum()) / max(1, R.groupby(["game_id", "team_id"]).ngroups)), 3)
        out[var] = o
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("db"), ap.add_argument("out")
    ap.add_argument("--start", required=True), ap.add_argument("--end", required=True)
    ap.add_argument("--every", type=int, default=1), ap.add_argument("--offset", type=int, default=0)
    ap.add_argument("--sims", type=int, default=2000)
    ap.add_argument("--variants", default="ORACLE")
    a = ap.parse_args()
    logs, games = V28.load(a.db)
    games = games[games.game_id.isin(logs.dropna(subset=["team_poss_on"]).game_id)]
    logs = logs[logs.game_id.isin(games.game_id)]
    dates = sorted(d for d in games.game_date_et.unique() if a.start <= d <= a.end)[a.offset::a.every]
    T = tiers(logs, dates)
    team_of = logs.set_index(["game_id", "player_id"])["team_id"]
    allr, allg = [], []
    for v in a.variants.split(","):
        r, g = run(v, logs, games, dates, a.sims)
        allr.append(r); allg.append(g)
        print(v, len(r), flush=True)
    R = pd.concat(allr, ignore_index=True)
    R["rank"] = [T[d].get(p) for d, p in zip(R.date, R.player_id)]
    R["tier"] = np.where(R["rank"].isna(), "T3", np.where(R["rank"] <= 30, "T1", np.where(R["rank"] <= 100, "T2", "T3")))
    R["team_id"] = [team_of.get((g, p)) for g, p in zip(R.game_id, R.player_id)]
    G = pd.concat(allg, ignore_index=True)
    R.to_pickle(a.out + ".rows.pkl"); G.to_pickle(a.out + ".games.pkl")
    s = {"dates": [dates[0], dates[-1], len(dates)], "summary": summarize(R, G)}
    json.dump(s, open(a.out + ".json", "w"), indent=1)
    print(json.dumps(s, indent=1))


if __name__ == "__main__":
    main()
