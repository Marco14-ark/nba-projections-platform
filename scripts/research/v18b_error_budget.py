"""V18-B error budget (research only): which components cost the most accuracy, from the full Monte Carlo walk-forward
shards of V53 (player rows, minutes of every available player) and V51 (game rows). Reads pickles, writes one JSON.

  python scripts/research/v18b_error_budget.py OUT.json --v53 PREFIX... --v51 PREFIX...

Sections (V18-B only, EXPLORATORY = 2026-11-01..12-10 and HOLDOUT = 2025-26 sample, reported separately)
  player     MSE of PTS / PRA / REB / AST and how much disappears when the forecast is rescaled to the ACTUAL minutes
             (minutes share) and, for PTS, to the actual scoring opportunities FGA + 0.44 FTA (opportunity share); the rest
             is efficiency + irreducible noise. "systematic" = share of the MSE explained by the mean error of pre-game
             segments (category x key teammate out) - the part a segment-level correction could remove.
  minutes    MAE, bias, DNP Brier, share of MSE from segment bias, and the largest-miss segments (all available players)
  calib      pseudo-line log loss of the raw P(over) vs the same after an in-sample per (category, market) logistic
             recalibration: an UPPER BOUND of what calibration can still gain
  games      total / margin bias with game-clustered CI and share of total MSE that is bias^2"""
from __future__ import annotations

import argparse
import json
import os
import sys

import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts", "research"))
from v53_role_mc import LMK, _ci, _clean, _ll, _platt, _pseudo, _r  # noqa: E402

PER = ("EXPLORATORY", "HOLDOUT")


def load(prefixes, kind):
    out = {p: [] for p in PER}
    for pre in prefixes:
        b = os.path.basename(pre)
        for p in PER:
            if (b.startswith(p) or f"_{p}_" in b) and os.path.exists(f"{pre}.{kind}.pkl"):
                out[p].append(pd.read_pickle(f"{pre}.{kind}.pkl"))
    return {p: pd.concat(v, ignore_index=True) for p, v in out.items() if v}


def seg_share(err, seg):
    """Share of sum of squared errors explained by segment means (n_s * mean_s^2 / SSE)."""
    d = pd.DataFrame({"e": err, "s": seg})
    g = d.groupby("s")["e"].agg(["mean", "size"])
    return float((g["size"] * g["mean"] ** 2).sum() / max(1e-9, (d.e ** 2).sum()))


def player(P):
    P = P.copy()
    P["seg"] = P.cat + "|" + (P.key_out > 0).map({True: "baja", False: "sin"})
    out = {}
    r = (P.MIN_act / P.MIN_pred.clip(lower=1.0)).clip(0, 4)
    u_pred = P.FGA_pred + 0.44 * P.FTA_pred
    u_act = P.FGA_act + 0.44 * P.FTA_act.fillna(0)
    for mk in ("PTS", "PRA", "REB", "AST"):
        e = P[f"{mk}_pred"] - P[f"{mk}_act"]
        mse = float((e ** 2).mean())
        em = P[f"{mk}_pred"] * r - P[f"{mk}_act"]
        o = {"n": int(len(P)), "mse": _r(mse, 3), "mae": _r(e.abs().mean(), 3), "bias": _r(e.mean(), 3),
             "mse_given_actual_minutes": _r((em ** 2).mean(), 3),
             "minutes_share": _r(1 - (em ** 2).mean() / mse),
             "systematic_share_segments": _r(seg_share(e, P.seg)),
             "segments": {s: {"n": int(len(g)), "bias": _r(g.mean(), 3), "bias_ci95": _ci(g, P.loc[g.index, "game_id"])}
                          for s, g in e.groupby(P.seg)}}
        if mk == "PTS":
            eo = P.PTS_pred * (u_act / u_pred.clip(lower=0.5)).clip(0, 5) - P.PTS_act
            o["mse_given_actual_opportunities"] = _r((eo ** 2).mean(), 3)
            o["opportunity_per_minute_share"] = _r(((em ** 2).mean() - (eo ** 2).mean()) / mse)
            o["efficiency_and_noise_share"] = _r((eo ** 2).mean() / mse)
        out[mk] = o
    return out


def minutes(M):
    M = M.copy()
    e = M.min_pred - M.min_act
    M["seg"] = M.cat + "|" + (M.key_out > 0).map({True: "baja", False: "sin"})
    big = M[e.abs() >= 10]
    return {"n": int(len(M)), "mae": _r(e.abs().mean(), 3), "rmse": _r(np.sqrt((e ** 2).mean()), 3), "bias": _r(e.mean(), 3),
            "brier_dnp": _r(((M.p_dnp - M.dnp) ** 2).mean()), "systematic_share_segments": _r(seg_share(e, M.seg)),
            "share_abs_err_ge_10": _r((e.abs() >= 10).mean()), "share_sse_from_ge_10": _r((e[e.abs() >= 10] ** 2).sum() / (e ** 2).sum()),
            "big_miss_by_segment": {s: {"n": int(len(g)), "pred_minus_act": _r((g.min_pred - g.min_act).mean(), 2),
                                        "dnp_rate": _r(g.dnp.mean())} for s, g in big.groupby("seg")},
            "segments": {s: {"n": int(len(g)), "mae": _r((g.min_pred - g.min_act).abs().mean(), 2),
                             "bias": _r((g.min_pred - g.min_act).mean(), 2), "bias_ci95": _ci(g.min_pred - g.min_act, g.game_id),
                             "dnp_rate": _r(g.dnp.mean()), "p_dnp": _r(g.p_dnp.mean())} for s, g in M.groupby("seg")}}


def calib(P):
    out = {}
    for mk in LMK:
        q = _pseudo(P, mk)
        if len(q) < 200:
            continue
        base = _ll(q[f"{mk}_pp"], q.py).mean()
        new = np.empty(len(q))
        for c, idx in q.groupby("cat").groups.items():
            s = q.loc[idx]
            p = np.clip(s[f"{mk}_pp"].to_numpy(float), 1e-3, 1 - 1e-3)
            x = np.log(p / (1 - p))
            a, b = _platt(x, s.py.to_numpy(float))
            new[q.index.get_indexer(idx)] = 1 / (1 + np.exp(-(a + b * x)))
        out[mk] = {"n": int(len(q)), "logloss_raw": _r(base), "logloss_in_sample_recal": _r(_ll(new, q.py).mean()),
                   "upper_bound_gain": _r(base - _ll(new, q.py).mean())}
    return out


def games(G):
    G = G[G.variant == "V18B"]
    et, em = G.total - G.actual_total, G.margin - G.actual_margin
    G = G.assign(month=G.date.str[:7])
    return {"games": int(len(G)), "total_bias": _r(et.mean(), 3), "total_bias_ci95": _ci(et, G.game_id),
            "total_mae": _r(et.abs().mean(), 3), "total_bias_sq_share_of_mse": _r(et.mean() ** 2 / (et ** 2).mean()),
            "margin_bias": _r(em.mean(), 3), "margin_bias_ci95": _ci(em, G.game_id), "margin_mae": _r(em.abs().mean(), 3),
            "total_bias_by_month": {m: {"n": int(len(g)), "bias": _r((g.total - g.actual_total).mean(), 2)} for m, g in G.groupby("month")},
            "home_team_bias": _r(((G.total + G.margin) / 2 - (G.actual_total + G.actual_margin) / 2).mean(), 3),
            "away_team_bias": _r(((G.total - G.margin) / 2 - (G.actual_total - G.actual_margin) / 2).mean(), 3)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out"), ap.add_argument("--v53", nargs="+", default=[]), ap.add_argument("--v51", nargs="+", default=[])
    a = ap.parse_args()
    R, M, G = load(a.v53, "rows"), load(a.v53, "minutes"), load(a.v51, "games")
    res = {}
    for p in PER:
        blk = {}
        if p in R:
            pv = R[p][R[p].variant == "V18B"]
            blk["player"] = player(pv)
            blk["calibration_upper_bound"] = calib(pv)
        if p in M:
            blk["minutes"] = minutes(M[p][M[p].variant == "V18B"])
        if p in G:
            blk["games"] = games(G[p])
        res[p] = blk
    json.dump(_clean(res), open(a.out, "w"), indent=1)
    print(json.dumps(_clean(res), indent=1)[:6000])


if __name__ == "__main__":
    main()
