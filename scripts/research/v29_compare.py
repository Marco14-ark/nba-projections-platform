"""V29: paired comparison Champion (ORACLE) vs challenger on the same player-games (rows from v29_usage_tiers.py).

  python scripts/research/v29_compare.py PREFIX OUT.json [--base ORACLE --chal USAGE_V2]

Per market: CRPS, MAE, bias, P10-P90 coverage, pseudo-line Brier/logloss (lines built only from pre-game data), with
game-clustered bootstrap 95% CI of challenger - champion. Per volume tier: PTS bias/MAE, FGA/3PA/FTA bias, minutes bias,
pseudo-line P(over) vs real. Team: share of team points by tier, game total bias."""
import argparse
import json

import numpy as np
import pandas as pd

MKTS = ("pts", "reb", "ast", "3pm", "pra", "fga", "3pa", "fta")


def ci(d: pd.Series, games: pd.Series, reps=1000, seed=4):
    g = d.groupby(games).sum(); n = d.groupby(games).size()
    idx = np.random.default_rng(seed).integers(0, len(g), (reps, len(g)))
    b = g.to_numpy()[idx].sum(1) / n.to_numpy()[idx].sum(1)
    return [round(float(np.percentile(b, 2.5)), 4), round(float(np.percentile(b, 97.5)), 4)]


def ll(p, y):
    p = np.clip(p, 1e-4, 1 - 1e-4)
    return -(y * np.log(p) + (1 - y) * np.log(1 - p))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("prefix"), ap.add_argument("out")
    ap.add_argument("--base", default="ORACLE"), ap.add_argument("--chal", default="USAGE_V2")
    a = ap.parse_args()
    R = pd.read_pickle(a.prefix + ".rows.pkl"); G = pd.read_pickle(a.prefix + ".games.pkl")
    k = ["game_id", "player_id"]
    B = R[R.variant == a.base].set_index(k); C = R[R.variant == a.chal].set_index(k)
    ix = B.index.intersection(C.index)
    B, C = B.loc[ix], C.loc[ix]
    gid = pd.Series(ix.get_level_values(0), index=ix)
    out = {"n_player_games": len(ix), "games": int(gid.nunique()), "markets": {}, "tiers": {}}
    for m in MKTS:
        ok = B[f"actual_{m}"].notna()
        r = {}
        for name, X in ((a.base, B), (a.chal, C)):
            e = X[f"mean_{m}"][ok] - X[f"actual_{m}"][ok]
            cov = ((X[f"p10_{m}"] <= X[f"actual_{m}"]) & (X[f"actual_{m}"] <= X[f"p90_{m}"]))[ok]
            po, y = X[f"p_over_{m}"][ok], X[f"over_{m}"][ok]
            okl = po.notna() & y.notna()
            r[name] = {"crps": round(float(X[f"crps_{m}"][ok].mean()), 4), "mae": round(float(e.abs().mean()), 4),
                       "bias": round(float(e.mean()), 4), "cov80": round(float(cov.mean()), 4),
                       "brier": round(float(((po - y) ** 2)[okl].mean()), 4), "logloss": round(float(ll(po[okl], y[okl]).mean()), 4)}
        d = (C[f"crps_{m}"] - B[f"crps_{m}"])[ok]
        dae = ((C[f"mean_{m}"] - C[f"actual_{m}"]).abs() - (B[f"mean_{m}"] - B[f"actual_{m}"]).abs())[ok]
        okl = (B[f"p_over_{m}"].notna() & C[f"p_over_{m}"].notna() & B[f"over_{m}"].notna())[ok]
        dl = (ll(C[f"p_over_{m}"], B[f"over_{m}"]) - ll(B[f"p_over_{m}"], B[f"over_{m}"]))[ok][okl]
        r["delta"] = {"crps": round(float(d.mean()), 4), "crps_ci95": ci(d, gid[ok]), "mae": round(float(dae.mean()), 4),
                      "mae_ci95": ci(dae, gid[ok]), "logloss": round(float(dl.mean()), 4), "logloss_ci95": ci(dl, gid[ok][okl])}
        out["markets"][m.upper()] = r
    for t in ("T1", "T2", "T3"):
        s = B.tier == t
        o = {"n": int(s.sum())}
        for name, X in ((a.base, B), (a.chal, C)):
            X = X[s]
            o[name] = {"pts_bias": round(float((X.mean_pts - X.actual_pts).mean()), 3), "pts_mae": round(float((X.mean_pts - X.actual_pts).abs().mean()), 3),
                       "fga_bias": round(float((X.mean_fga - X.actual_fga).mean()), 3), "3pa_bias": round(float((X.mean_3pa - X.actual_3pa).mean()), 3),
                       "fta_bias": round(float((X.mean_fta - X.actual_fta).mean()), 3), "min_bias": round(float((X.mean_min - X.actual_min).mean()), 3),
                       "pts_crps": round(float(X.crps_pts.mean()), 4),
                       "pseudo_p_over": round(float(X.p_over_pts.mean()), 4), "pseudo_real_over": round(float(X.over_pts.mean()), 4)}
        dp = (C.crps_pts - B.crps_pts)[s]
        db = ((C.mean_pts - C.actual_pts) - (B.mean_pts - B.actual_pts))[s]
        o["delta_pts_crps"] = {"mean": round(float(dp.mean()), 4), "ci95": ci(dp, gid[s])}
        o["delta_pts_bias"] = {"mean": round(float(db.mean()), 4), "ci95": ci(db, gid[s])}
        out["tiers"][t] = o
    for name, X in ((a.base, B), (a.chal, C)):
        X = X.reset_index()
        tot = X.groupby(["game_id", "team_id"]).agg(h=("mean_pts", "sum"), a=("actual_pts", "sum"))
        sh = X.groupby(["tier", "game_id", "team_id"]).agg(h=("mean_pts", "sum"), a=("actual_pts", "sum")).reset_index().join(tot, on=["game_id", "team_id"], rsuffix="_t")
        out.setdefault("team_share", {})[name] = {t: {"proj": round(float((x.h / x.h_t).mean()), 4), "actual": round(float((x.a / x.a_t).mean()), 4)}
                                                  for t, x in sh.groupby("tier")}
        g = G[G.variant == name]
        out.setdefault("game_total_bias", {})[name] = round(float((g.model_total - g.actual_total).mean()), 3)
    json.dump(out, open(a.out, "w"), indent=1)
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
