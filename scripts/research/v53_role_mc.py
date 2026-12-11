"""V53 OVER/UNDER BIAS BY PLAYER ROLE - full Monte Carlo walk-forward (research only; nothing is written to the live
state, no snapshot, model or probability of the platform changes).

  python scripts/research/v53_role_mc.py run OUT_PREFIX --period EXPLORATORY|HOLDOUT [--shard i --shards k] [--sims N]
  python scripts/research/v53_role_mc.py summarize OUT.json PREFIX...

Same production simulation as V51 (minutes, expected starters, possessions, usage and opportunities simulated from
games strictly before each date; official inactive list; production rating anchor; common random numbers), for
CHAMPION (RatesConfig(), fingerprint 9de0a484995c0a49), V14 and V18-B (main experimental). V17 (box_volume) only
differs from the Champion on games without official play-by-play, which this official-log backtest does not contain,
so V17 is compared on frozen snapshots only (scripts/eval/v53_role_lines.py).

ROLES: nba_platform/eval/roles.py (pre-game minutes and usage, last 10 played games before the date; fixed before any
result). Lines: real main pregame lines (last quote before tip, most balanced among books) for SCORING ONLY, and
pseudo-lines (floor of the last-10 average + 0.5, pre-game only) where no real line exists.

PERIODS (fixed before results)
  EXPLORATORY  2026-11-01 .. 2026-12-10, every date (diagnosis; real lines exist here)
  HOLDOUT      2026-01-05 .. 2026-03-31, every 3rd date (2025-26 season; never used to design V18-B or any V53 rule)

PRE-REGISTERED RULES (2026-12-11, before any V53 number was computed)
  Demonstrable role bias (per variant, category, market in PTS/PRA/FGA/FTA/AST/MIN): game-clustered 95% CI of mean
    (projection - actual) excludes 0 in EXPLORATORY AND the HOLDOUT estimate has the same sign with CI excluding 0.
  Corrections are tested only for variants/categories where a demonstrable bias exists. Both are walk-forward (each
  date uses only rows from earlier dates of the same period, 7-date warm-up), learnt on the same rule in both periods:
    C1 ROLE_SCALE  per (category, market) multiplicative scale of the simulated draws, k = 1 + (sum act / sum pred - 1)
                   * n / (n + 300), n = prior player-games of that category, last 30 dates.
    C2 ROLE_PLATT  per category logistic recalibration of P(over) at pseudo-lines (logit p -> a + b logit p), fitted on
                   prior pseudo-line rows (>= 300), last 30 dates; then applied to real and pseudo lines.
  A correction is USEFUL only if on HOLDOUT its paired difference vs the uncorrected variant has CI upper < 0 for PTS
  and PRA MAE (C1) / pseudo-line log loss (C1, C2) overall, and CI upper <= +0.002 log loss in every category. Even
  then nothing is promoted: it would become a shadow with its own prospective pre-registration (owner's approval).
  The goal is accuracy, never a balance of Overs and Unders."""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time

import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts", "research"))

from nba_platform.eval.roles import CATS, key_out, roles_on, usage_rows  # noqa: E402

D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")
V14 = {"k_use": 50.0, "hl_use_games": 20.0}
VARIANTS = {"CHAMPION": {}, "V14": V14, "V18B": {**V14, "role_prior": True, "role_prior_league": "p3"}}
PERIODS = {"EXPLORATORY": ("2026-11-01", "2026-12-10", 1), "HOLDOUT": ("2026-01-05", "2026-03-31", 3)}
LMK = {"PTS": ["pts"], "REB": ["reb"], "AST": ["ast"], "3PM": ["fg3m"], "PRA": ["pts", "reb", "ast"]}
OPP = {"MIN": ["minutes"], "FGA": ["fga"], "FTA": ["fta"], "3PA": ["fg3a"], "TOV": ["tov"]}
NDRAW = 400
BIAS_MK = ("PTS", "PRA", "FGA", "FTA", "AST", "MIN")


def run(a):
    from v51_full_mc import real_lines
    from nba_platform.lineups.resolve import expected_starters
    from nba_platform.minutes.engine import MinutesEngine
    from nba_platform.pipeline.autopilot import is_neutral
    from nba_platform.rating.team_rating import LineupRating, PointDiffRating, RatingConfig, rest_days
    from nba_platform.sim.game_sim import GameSimulator, TeamInput, accounting_check
    from nba_platform.sim.rates import OpportunityRates, RatesConfig

    import v51_full_mc
    v51_full_mc.D = D
    logs = pd.read_pickle(f"{D}/real_logs_v3.pkl")
    games = pd.read_pickle(f"{D}/real_games_v3.pkl")
    if "source" in logs:
        logs = logs[logs["source"].isna()]
    if "status" in games:
        games = games[games["status"] == 3]
    segf = [f"{D}/cdnnba_{s}_segments.pkl" for s in ("2024", "2025", "2026") if os.path.exists(f"{D}/cdnnba_{s}_segments.pkl")]
    seg = pd.concat([pd.read_pickle(f) for f in segf]) if segf else None
    bad = set(games.loc[games["flags"].fillna("") != "", "game_id"]) if "flags" in games else set()
    start, end, every = PERIODS[a.period]
    if a.start:                                       # tests only
        start, end, every = a.start, a.end, a.every
    dates = sorted(d for d in games["game_date_et"].unique() if start <= d <= end)[::every]
    dates = dates[a.shard::a.shards]
    PL, _ = real_lines(dates) if a.period == "EXPLORATORY" and dates else ({}, {})
    rd = rest_days(games).set_index(["game_id", "team_id"])["rest"]
    inactive = logs["not_playing_reason"].fillna("").astype(str).str.startswith("INACTIVE")
    played_all = logs[logs["played"] == 1].sort_values("game_date_et")
    U = usage_rows(logs)
    rows, trows, mrows = [], [], []
    t0 = time.time()
    rng = np.random.default_rng(53)
    for di, d in enumerate(dates):
        hist, ghist = logs[logs["game_date_et"] < d], games[games["game_date_et"] < d]
        eng = MinutesEngine(hist, ghist, d, None)
        R = {k: OpportunityRates(hist, ghist, d, RatesConfig(**v)) for k, v in VARIANTS.items()}
        lr, pdr = (LineupRating(seg, games, d, RatingConfig(ridge=1500.0)), PointDiffRating(games, d)) if seg is not None else (None, None)
        av_h = hist[~hist["not_playing_reason"].fillna("").astype(str).str.startswith("INACTIVE")]
        mproxy = av_h.sort_values("game_date_et").groupby("player_id").tail(10).groupby("player_id")["minutes"].mean()
        last = {p: g.tail(10) for p, g in played_all[played_all["game_date_et"] < d].groupby("player_id")}
        roles = roles_on(U, d)
        for g in games[games["game_date_et"] == d].itertuples():
            if g.game_id in bad:
                continue
            day = logs[logs["game_id"] == g.game_id].sort_values("played", ascending=False)
            day = day[~day.duplicated(["player_id"])]
            ina = inactive.reindex(day.index).fillna(False)
            day_av = day[~ina]
            ti, kout = [], {}
            for tid in (g.home_team_id, g.away_team_id):
                av = list(day_av.loc[day_av["team_id"] == tid, "player_id"])
                ti.append(TeamInput(int(tid), av, expected_starters(av, eng.start_scores(int(tid), av))))
                kout[int(tid)] = key_out(roles, list(day.loc[ina & (day["team_id"] == tid), "player_id"]))
            if min(len(t.available) for t in ti) < 8:
                continue
            neu = is_neutral({"game_id": g.game_id})
            for vk, rates in R.items():
                am = None
                if lr is not None:
                    mins = [{p: float(mproxy.get(p, 5.0)) for p in t_.available} for t_ in ti]
                    pr = lr.predict(mins[0], mins[1], rates.expected_pace(int(g.home_team_id), int(g.away_team_id)),
                                    rd.get((g.game_id, g.home_team_id), 2), rd.get((g.game_id, g.away_team_id), 2), neutral=neu)
                    am = 0.295 * pdr.margin(int(g.home_team_id), int(g.away_team_id), neutral=neu) + 0.845 * pr["margin"]
                s = GameSimulator(eng, rates, None).simulate(ti[0], ti[1], n=a.sims, seed=17 + 1000 * di,
                                                            anchor="rating" if am is not None else "bottom_up",
                                                            anchor_margin=am, neutral=neu)
                acc_ok = all(accounting_check(s).values())
                for T in (s.home, s.away):
                    act = day[(day["team_id"] == T.team_id)].set_index("player_id")
                    st = T.stats
                    u_all = st["fga"] + 0.44 * st["fta"] + st["tov"]
                    team_u_pred = float(u_all.sum(1).mean())
                    pl = act[act["played"] == 1]
                    team_u_act = float((pl["fga"].fillna(0) + 0.44 * pl["fta"].fillna(0) + pl["tov"].fillna(0)).sum())
                    ko = kout[int(T.team_id)]
                    tcat = {}
                    for k, pid in enumerate(T.players):
                        c = (roles.get(pid) or ("SIN_HISTORIA", 0, 0, 0))[0]
                        played = pid in act.index and int(act.loc[pid, "played"]) == 1
                        tc = tcat.setdefault(c, [0.0, 0.0, 0.0, 0.0])
                        tc[0] += float(st["pts"][:, k].mean()); tc[2] += float(u_all[:, k].mean())
                        if played:
                            tc[1] += float(act.loc[pid, "pts"]); tc[3] += float(act.loc[pid, "fga"] + 0.44 * act.loc[pid, "fta"] + act.loc[pid, "tov"])
                        mins_k = st["minutes"][:, k]
                        mrows.append({"variant": vk, "date": d, "game_id": g.game_id, "player_id": pid, "cat": c,
                                      "min_pred": float(mins_k.mean()), "min_act": float(act.loc[pid, "minutes"]) if played else 0.0,
                                      "p_dnp": float(np.mean(mins_k <= 0)), "dnp": float(not played), "key_out": ko[0]})
                        keep = mins_k > 0
                        if not played or keep.sum() < 50:
                            continue
                        ro = roles.get(pid) or ("SIN_HISTORIA", float("nan"), float("nan"), 0)
                        L = last.get(pid)
                        r = {"variant": vk, "date": d, "game_id": g.game_id, "team_id": int(T.team_id), "player_id": pid,
                             "cat": ro[0], "mpg": ro[1], "usg": ro[2], "key_out": ko[0], "key_out_load": ko[1],
                             "p_dnp": float(np.mean(~keep)), "acc_ok": acc_ok,
                             "share_pred": float(u_all[keep, k].mean()) / team_u_pred if team_u_pred else float("nan"),
                             "share_act": float(act.loc[pid, "fga"] + 0.44 * act.loc[pid, "fta"] + act.loc[pid, "tov"]) / team_u_act if team_u_act else float("nan")}
                        for mk, cols in {**OPP, **LMK}.items():
                            x = sum(st[c_][:, k] for c_ in cols).astype(float)[keep]
                            y = float(sum(float(act.loc[pid, c_]) for c_ in cols))
                            r[f"{mk}_pred"], r[f"{mk}_act"] = float(x.mean()), y
                            if mk not in LMK:
                                continue
                            r[f"{mk}_draws"] = np.clip(np.rint(rng.choice(x, NDRAW)), 0, 255).astype(np.uint8)
                            if L is not None and len(L) >= 5:
                                line = float(np.floor(sum(L[c_].to_numpy(float) for c_ in cols).mean()) + 0.5)
                                r[f"{mk}_pline"], r[f"{mk}_pp"] = line, float(np.mean(x > line))
                            rl = PL.get((g.game_id, pid, mk))
                            if rl:
                                r[f"{mk}_rline"], r[f"{mk}_rp"], r[f"{mk}_rpush"], r[f"{mk}_book"] = (
                                    rl[0], float(np.mean(x > rl[0])), float(np.mean(x == rl[0])), rl[1])
                        rows.append(r)
                    for c, v in tcat.items():
                        trows.append({"variant": vk, "date": d, "game_id": g.game_id, "team_id": int(T.team_id), "cat": c,
                                      "key_out": ko[0], "pts_pred": v[0], "pts_act": v[1], "u_pred": v[2], "u_act": v[3],
                                      "team_u_pred": team_u_pred, "team_u_act": team_u_act})
        print(json.dumps({"date": d, "rows": len(rows), "s": round(time.time() - t0)}), flush=True)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
    pd.DataFrame(rows).to_pickle(f"{a.out}.rows.pkl")
    pd.DataFrame(trows).to_pickle(f"{a.out}.teams.pkl")
    pd.DataFrame(mrows).to_pickle(f"{a.out}.minutes.pkl")


# ---------------------------------------------------------------- summary
def _ll(p, y):
    p = np.clip(np.asarray(p, float), 1e-4, 1 - 1e-4)
    y = np.asarray(y, float)
    return -(y * np.log(p) + (1 - y) * np.log(1 - p))


def _ci(v, gid, reps=2000, seed=5):
    v = pd.Series(np.asarray(v, float)).reset_index(drop=True)
    gid = pd.Series(np.asarray(gid)).reset_index(drop=True)
    ok = v.notna()
    v, gid = v[ok], gid[ok]
    if len(v) < 20 or gid.nunique() < 5:
        return None
    g = v.groupby(gid.to_numpy()).agg(["sum", "size"])
    idx = np.random.default_rng(seed).integers(0, len(g), (reps, len(g)))
    b = g["sum"].to_numpy()[idx].sum(1) / g["size"].to_numpy()[idx].sum(1)
    return [round(float(np.percentile(b, 2.5)), 4), round(float(np.percentile(b, 97.5)), 4)]


def _r(x, k=4):
    return None if x is None or not np.isfinite(x) else round(float(x), k)


def reliab(p, y, bins=(0, .2, .35, .45, .55, .65, .8, 1.0)):
    c = pd.cut(pd.Series(p), bins, include_lowest=True)
    t = pd.DataFrame({"p": p, "y": y, "c": c}).groupby("c", observed=True).agg(n=("y", "size"), pred=("p", "mean"), obs=("y", "mean"))
    return [{"bin": str(i), "n": int(r.n), "pred": round(float(r.pred), 3), "obs": round(float(r.obs), 3)} for i, r in t.iterrows()]


def ou_block(q, p_col, y_col, book_col=None, line_col=None, pred_col=None, act_col=None, edge=0.03):
    """Over/Under table for a set of (player, line) rows: what the model favours, what happened, how well calibrated."""
    q = q.dropna(subset=[p_col, y_col])
    if len(q) < 10:
        return {"n": int(len(q))}
    p, y = q[p_col].to_numpy(float), q[y_col].to_numpy(float)
    o = {"n": int(len(q)), "games": int(q.game_id.nunique()),
         "pct_model_over": _r(100 * np.mean(p > .5), 1), "pct_model_under": _r(100 * np.mean(p < .5), 1),
         "model_mean_p_over": _r(p.mean()), "real_over_rate": _r(y.mean()), "real_over_ci95": _ci(y, q.game_id),
         "brier": _r(np.mean((p - y) ** 2)), "logloss": _r(_ll(p, y).mean()),
         "side_hit_rate": _r(np.mean((p > .5) == (y == 1))), "reliability": reliab(p, y)}
    if line_col and pred_col:
        dl = q[pred_col] - q[line_col]
        o["proj_minus_line"], o["proj_minus_line_ci95"] = _r(dl.mean(), 3), _ci(dl, q.game_id)
    if pred_col and act_col:
        e = q[pred_col] - q[act_col]
        o["proj_minus_actual"], o["proj_minus_actual_ci95"] = _r(e.mean(), 3), _ci(e, q.game_id)
    if line_col and act_col:
        e = q[line_col] - q[act_col]
        o["line_minus_actual"], o["line_minus_actual_ci95"] = _r(e.mean(), 3), _ci(e, q.game_id)
    if book_col:
        b = q[book_col].to_numpy(float)
        o.update({"book_mean_p_over": _r(b.mean()), "book_brier": _r(np.mean((b - y) ** 2)), "book_logloss": _r(_ll(b, y).mean()),
                  "logloss_minus_book_ci95": _ci(_ll(p, y) - _ll(b, y), q.game_id)})
        for side, m in (("over", p - b >= edge), ("under", b - p >= edge)):
            s = q[m]
            o[f"edge_{side}"] = {"n": int(m.sum()), "pct": _r(100 * m.mean(), 1),
                                 "real_over_rate": _r(s[y_col].mean()) if len(s) else None,
                                 "model_p_over": _r(s[p_col].mean()) if len(s) else None, "book_p_over": _r(s[book_col].mean()) if len(s) else None,
                                 "side_hit_rate": _r((s[y_col] == (1 if side == "over" else 0)).mean()) if len(s) else None}
    return o


def bias_block(P, mk):
    e = P[f"{mk}_pred"] - P[f"{mk}_act"]
    ok = e.notna()
    if ok.sum() < 20:
        return {"n": int(ok.sum())}
    return {"n": int(ok.sum()), "pred": _r(P.loc[ok, f"{mk}_pred"].mean(), 3), "act": _r(P.loc[ok, f"{mk}_act"].mean(), 3),
            "bias": _r(e[ok].mean(), 3), "bias_ci95": _ci(e[ok], P.loc[ok, "game_id"]),
            "ratio_pred_act": _r(P.loc[ok, f"{mk}_pred"].sum() / max(1e-9, P.loc[ok, f"{mk}_act"].sum()), 4),
            "mae": _r(e[ok].abs().mean(), 3)}


def _real(P, mk):
    if f"{mk}_rline" not in P:
        return P.iloc[:0]
    q = P.dropna(subset=[f"{mk}_rline"]).copy()
    q = q[q[f"{mk}_act"] != q[f"{mk}_rline"]]                           # pushes excluded
    q["rp_np"] = q[f"{mk}_rp"] / (1 - q[f"{mk}_rpush"]).clip(lower=1e-9)  # P(over | no push)
    q["ry"] = (q[f"{mk}_act"] > q[f"{mk}_rline"]).astype(float)
    return q


def _pseudo(P, mk):
    if f"{mk}_pline" not in P:
        return P.iloc[:0]
    q = P.dropna(subset=[f"{mk}_pline"]).copy()
    q["py"] = (q[f"{mk}_act"] > q[f"{mk}_pline"]).astype(float)
    return q


def corrections(P):
    """Walk-forward C1 ROLE_SCALE and C2 ROLE_PLATT columns (rows of one variant and one period). Each date uses only
    rows of strictly earlier dates (last 30 dates), 7-date warm-up (no correction before)."""
    P = P.sort_values("date").copy()
    dates = sorted(P.date.unique())
    for mk in LMK:
        P[f"{mk}_c1_pred"] = P[f"{mk}_pred"]
        for c in ("pp", "rp"):
            if f"{mk}_{c}" in P:
                P[f"{mk}_c1_{c}"] = P[f"{mk}_{c}"]
                P[f"{mk}_c2_{c}"] = P[f"{mk}_{c}"]
    P["c1_k_PTS"] = 1.0
    for i, d in enumerate(dates):
        if i < 7:
            continue
        H = P[(P.date < d) & (P.date >= dates[max(0, i - 30)])]
        today = P.date == d
        for cat in P.cat.unique():
            hc, tc = H[H.cat == cat], today & (P.cat == cat)
            if not tc.any():
                continue
            for mk in LMK:
                n = len(hc)
                k = 1.0 if n == 0 else 1 + (hc[f"{mk}_act"].sum() / max(1e-9, hc[f"{mk}_pred"].sum()) - 1) * n / (n + 300)
                if mk == "PTS":
                    P.loc[tc, "c1_k_PTS"] = k
                P.loc[tc, f"{mk}_c1_pred"] = P.loc[tc, f"{mk}_pred"] * k
                dr = np.stack(P.loc[tc, f"{mk}_draws"].to_numpy()).astype(float) * k
                for c, lc in (("pp", f"{mk}_pline"), ("rp", f"{mk}_rline")):
                    if lc in P:
                        ln = P.loc[tc, lc].to_numpy(float)
                        v = np.where(np.isfinite(ln), (dr > ln[:, None]).mean(1), np.nan)
                        P.loc[tc, f"{mk}_c1_{c}"] = np.where(np.isfinite(ln), v, P.loc[tc, f"{mk}_c1_{c}"])
                # C2: Platt on pseudo lines of this category and market
                q = _pseudo(hc, mk)
                if len(q) >= 300 and q["py"].nunique() == 2:
                    x = np.log(np.clip(q[f"{mk}_pp"], 1e-3, 1 - 1e-3) / (1 - np.clip(q[f"{mk}_pp"], 1e-3, 1 - 1e-3)))
                    a_, b_ = _platt(x.to_numpy(), q["py"].to_numpy())
                    for c in ("pp", "rp"):
                        if f"{mk}_{c}" in P:
                            p0 = np.clip(P.loc[tc, f"{mk}_{c}"].to_numpy(float), 1e-3, 1 - 1e-3)
                            z = a_ + b_ * np.log(p0 / (1 - p0))
                            P.loc[tc, f"{mk}_c2_{c}"] = np.where(np.isfinite(p0), 1 / (1 + np.exp(-z)), np.nan)
    return P


def _platt(x, y, it=50):
    a, b = 0.0, 1.0
    for _ in range(it):                       # Newton on logistic log likelihood with a tiny ridge toward (0, 1)
        z = a + b * x
        p = 1 / (1 + np.exp(-z))
        w = p * (1 - p)
        g = np.array([np.sum(p - y) + 1e-2 * a, np.sum((p - y) * x) + 1e-2 * (b - 1)])
        H = np.array([[w.sum() + 1e-2, (w * x).sum()], [(w * x).sum(), (w * x * x).sum() + 1e-2]])
        step = np.linalg.solve(H, g)
        a, b = a - step[0], b - step[1]
        if np.abs(step).max() < 1e-8:
            break
    return float(a), float(b)


def summarize_period(P, T, M, warm_dates):
    out = {"games": int(P.game_id.nunique()), "dates": [str(P.date.min()), str(P.date.max())], "variants": {}}
    for v in VARIANTS:
        pv = P[P.variant == v]
        blk = {"player_games": int(len(pv)), "categories": {}}
        cats = list(CATS) + ["ALL"]
        for cat in cats:
            pc = pv if cat == "ALL" else pv[pv.cat == cat]
            cb = {"player_games": int(len(pc)), "mpg": _r(pc.mpg.mean(), 1), "usg": _r(pc.usg.mean(), 4),
                  "bias": {mk: bias_block(pc, mk) for mk in ("PTS", "PRA", "REB", "AST", "3PM", "FGA", "FTA", "3PA", "TOV", "MIN")},
                  "usage_share": {"pred": _r(pc.share_pred.mean()), "act": _r(pc.share_act.mean()),
                                  "bias_ci95": _ci(pc.share_pred - pc.share_act, pc.game_id)},
                  "real_lines": {}, "pseudo_lines": {}}
            for mk in LMK:
                q = _real(pc, mk)
                if len(q):
                    cb["real_lines"][mk] = ou_block(q, "rp_np", "ry", f"{mk}_book", f"{mk}_rline", f"{mk}_pred", f"{mk}_act")
                q = _pseudo(pc, mk)
                if len(q):
                    cb["pseudo_lines"][mk] = ou_block(q, f"{mk}_pp", "py", None, f"{mk}_pline", f"{mk}_pred", f"{mk}_act")
            # key teammate out
            for ko, lab in ((0, "sin_baja_clave"), (1, "con_baja_clave")):
                s = pc[(pc.key_out > 0) == bool(ko)]
                cb[lab] = {"player_games": int(len(s)),
                           "bias": {mk: bias_block(s, mk) for mk in ("PTS", "FGA", "FTA", "AST", "MIN", "TOV")},
                           "usage_share": {"pred": _r(s.share_pred.mean()), "act": _r(s.share_act.mean()),
                                           "bias_ci95": _ci(s.share_pred - s.share_act, s.game_id)}}
            blk["categories"][cat] = cb
        # bench Overs: do they carry signal? (real lines, PTS and PRA; edge vs book and line size, minutes error)
        bo = {}
        for cat in ("ROL", "SUPLENTE", "ESTRELLA", "TITULAR_SECUNDARIO"):
            for mk in ("PTS", "PRA", "REB", "AST", "3PM"):
                q = _real(pv[pv.cat == cat], mk)
                if not len(q):
                    continue
                q = q.assign(edge=q.rp_np - q[f"{mk}_book"])
                ov = q[q.edge >= 0.03]
                bo[f"{cat}|{mk}"] = {"n_edge_over": int(len(ov)), "real_over_rate": _r(ov.ry.mean()) if len(ov) else None,
                                     "model_p_over": _r(ov.rp_np.mean()) if len(ov) else None, "book_p_over": _r(ov[f"{mk}_book"].mean()) if len(ov) else None,
                                     "min_err": _r((ov.MIN_pred - ov.MIN_act).mean(), 2) if len(ov) else None,
                                     "proj_minus_actual": _r((ov[f"{mk}_pred"] - ov[f"{mk}_act"]).mean(), 2) if len(ov) else None,
                                     "line_mean": _r(ov[f"{mk}_rline"].mean(), 2) if len(ov) else None,
                                     "by_line_size": {lab: {"n": int(len(s)), "real_over_rate": _r(s.ry.mean()) if len(s) else None,
                                                            "model_p_over": _r(s.rp_np.mean()) if len(s) else None}
                                                      for lab, s in (("<=5.5", ov[ov[f"{mk}_rline"] <= 5.5]),
                                                                     ("6-10.5", ov[(ov[f"{mk}_rline"] > 5.5) & (ov[f"{mk}_rline"] <= 10.5)]),
                                                                     (">10.5", ov[ov[f"{mk}_rline"] > 10.5]))}}
        blk["edge_over_detail"] = bo
        # team redistribution (all projected players of the team, incl. the ones who did not play)
        tv = T[T.variant == v]
        red = {}
        for ko in (0, 1):
            s = tv[(tv.key_out > 0) == bool(ko)]
            r = {}
            for cat in CATS:
                c = s[s.cat == cat]
                if len(c):
                    r[cat] = {"team_games": int(len(c)), "pts_pred": _r(c.pts_pred.mean(), 2), "pts_act": _r(c.pts_act.mean(), 2),
                              "share_u_pred": _r((c.u_pred / c.team_u_pred).mean()), "share_u_act": _r((c.u_act / c.team_u_act.replace(0, np.nan)).mean())}
            red["con_baja_clave" if ko else "sin_baja_clave"] = r
        blk["team_redistribution"] = red
        mv = M[M.variant == v]
        blk["minutes_all_available"] = {cat: {"n": int(len(c)), "bias": _r((c.min_pred - c.min_act).mean(), 3),
                                              "bias_ci95": _ci(c.min_pred - c.min_act, c.game_id), "brier_dnp": _r(((c.p_dnp - c.dnp) ** 2).mean())}
                                        for cat in CATS for c in [mv[mv.cat == cat]] if len(c)}
        blk["accounting_ok_rate"] = _r(pv.acc_ok.mean())
        out["variants"][v] = blk
    # paired variant comparisons on the SAME rows
    pair = {}
    key = ["game_id", "player_id"]
    for a_, b_ in (("V18B", "V14"), ("V18B", "CHAMPION"), ("V14", "CHAMPION")):
        A, B = P[P.variant == a_].set_index(key), P[P.variant == b_].set_index(key)
        ix = A.index.intersection(B.index)
        A, B = A.loc[ix], B.loc[ix]
        gid = pd.Series(ix.get_level_values(0))
        r = {}
        for cat in list(CATS) + ["ALL"]:
            m = np.ones(len(ix), bool) if cat == "ALL" else (A.cat.to_numpy() == cat)
            rc = {}
            for mk in ("PTS", "PRA", "FGA", "FTA", "AST", "REB", "3PM"):
                d = (np.abs(A[f"{mk}_pred"] - A[f"{mk}_act"]) - np.abs(B[f"{mk}_pred"] - B[f"{mk}_act"])).to_numpy()[m]
                rc[f"{mk}_mae_diff"] = {"diff": _r(np.mean(d)), "ci95": _ci(d, gid[m])}
            for mk in LMK:
                if f"{mk}_pp" in A:
                    ok = (A[f"{mk}_pp"].notna() & B[f"{mk}_pp"].notna()).to_numpy() & m
                    y = (A[f"{mk}_act"] > A[f"{mk}_pline"]).to_numpy(float)
                    d = _ll(A[f"{mk}_pp"].to_numpy(float), y) - _ll(B[f"{mk}_pp"].to_numpy(float), y)
                    rc[f"{mk}_pseudo_ll_diff"] = {"diff": _r(np.mean(d[ok])) if ok.any() else None, "ci95": _ci(d[ok], gid[ok])}
            r[cat] = rc
        pair[f"{a_}-{b_}"] = r
    out["paired_variants"] = pair
    # corrections, walk-forward
    out["corrections"] = {}
    for v in VARIANTS:
        pv = corrections(P[P.variant == v])
        pv = pv[pv.date >= warm_dates]
        cr = {}
        for cat in list(CATS) + ["ALL"]:
            pc = pv if cat == "ALL" else pv[pv.cat == cat]
            if not len(pc):
                continue
            rc = {"player_games": int(len(pc))}
            for mk in LMK:
                d = (np.abs(pc[f"{mk}_c1_pred"] - pc[f"{mk}_act"]) - np.abs(pc[f"{mk}_pred"] - pc[f"{mk}_act"]))
                rc[f"C1_{mk}_mae_diff"] = {"diff": _r(d.mean()), "ci95": _ci(d, pc.game_id)}
                rc[f"C1_{mk}_bias_after"] = _r((pc[f"{mk}_c1_pred"] - pc[f"{mk}_act"]).mean(), 3)
                q = _pseudo(pc, mk)
                if len(q):
                    base = _ll(q[f"{mk}_pp"], q.py)
                    for cn in ("c1", "c2"):
                        d = _ll(q[f"{mk}_{cn}_pp"], q.py) - base
                        rc[f"{cn.upper()}_{mk}_pseudo_ll_diff"] = {"diff": _r(np.mean(d)), "ci95": _ci(d, q.game_id)}
                q = _real(pc, mk)
                if len(q):
                    pn = lambda col: q[col] / (1 - q[f"{mk}_rpush"]).clip(lower=1e-9)   # noqa: E731
                    base = _ll(q.rp_np, q.ry)
                    for cn in ("c1", "c2"):
                        d = _ll(np.clip(pn(f"{mk}_{cn}_rp"), 1e-4, 1 - 1e-4), q.ry) - base
                        rc[f"{cn.upper()}_{mk}_real_ll_diff"] = {"n": int(len(q)), "diff": _r(np.mean(d)), "ci95": _ci(d, q.game_id)}
                        rc[f"{cn.upper()}_{mk}_real_pct_over"] = _r(100 * np.mean(pn(f"{mk}_{cn}_rp") > .5), 1)
            if cat != "ALL":
                rc["C1_k_PTS_mean"] = _r(pc.c1_k_PTS.mean())
            cr[cat] = rc
        out["corrections"][v] = cr
    return out


def _clean(x):
    if isinstance(x, dict):
        return {str(k): _clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_clean(v) for v in x]
    if isinstance(x, (float, np.floating)):
        return None if math.isnan(float(x)) else float(x)
    if isinstance(x, (np.integer, np.bool_)):
        return x.item()
    return x


def demonstrable(res):
    """Pre-registered: bias CI excludes 0 in EXPLORATORY and same sign with CI excluding 0 in HOLDOUT."""
    ex, ho = res["periods"].get("EXPLORATORY"), res["periods"].get("HOLDOUT")
    out = []
    if not (ex and ho):
        return out
    for v in VARIANTS:
        for cat in CATS:
            for mk in BIAS_MK:
                a = ex["variants"][v]["categories"][cat]["bias"][mk]
                b = ho["variants"][v]["categories"][cat]["bias"][mk]
                ca, cb = a.get("bias_ci95"), b.get("bias_ci95")
                if not (ca and cb):
                    continue
                sa = 1 if ca[0] > 0 else (-1 if ca[1] < 0 else 0)
                sb = 1 if cb[0] > 0 else (-1 if cb[1] < 0 else 0)
                if sa and sa == sb:
                    out.append({"variant": v, "cat": cat, "market": mk, "exploratory": a["bias"], "holdout": b["bias"],
                                "exploratory_ci95": ca, "holdout_ci95": cb})
    return out


def useful(res):
    ho = res["periods"].get("HOLDOUT")
    if not ho:
        return {}
    out = {}
    for v, cr in ho["corrections"].items():
        a = cr.get("ALL", {})
        c1 = all((a.get(f"C1_{mk}_mae_diff", {}).get("ci95") or [0, 1])[1] < 0 for mk in ("PTS", "PRA")) and \
            all((a.get(f"C1_{mk}_pseudo_ll_diff", {}).get("ci95") or [0, 1])[1] < 0 for mk in ("PTS", "PRA")) and \
            all((cr[c].get(f"C1_{mk}_pseudo_ll_diff", {}).get("ci95") or [0, 1])[1] <= 0.002 for c in CATS if c in cr for mk in LMK)
        c2 = all((a.get(f"C2_{mk}_pseudo_ll_diff", {}).get("ci95") or [0, 1])[1] < 0 for mk in ("PTS", "PRA")) and \
            all((cr[c].get(f"C2_{mk}_pseudo_ll_diff", {}).get("ci95") or [0, 1])[1] <= 0.002 for c in CATS if c in cr for mk in LMK)
        out[v] = {"C1_ROLE_SCALE": "USEFUL" if c1 else "NOT_USEFUL", "C2_ROLE_PLATT": "USEFUL" if c2 else "NOT_USEFUL"}
    return out


def summarize(a):
    res = {"generated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "variants": VARIANTS, "periods": {}}
    for per in PERIODS:
        fr = {k: [] for k in ("rows", "teams", "minutes")}
        for pre in a.prefixes:
            b = os.path.basename(pre)
            if not (b.startswith(per) or f"_{per}_" in b):
                continue
            for k in fr:
                if os.path.exists(f"{pre}.{k}.pkl"):
                    fr[k].append(pd.read_pickle(f"{pre}.{k}.pkl"))
        if not fr["rows"]:
            continue
        P, T, M = (pd.concat(fr[k], ignore_index=True) for k in ("rows", "teams", "minutes"))
        dates = sorted(P.date.unique())
        res["periods"][per] = summarize_period(P, T, M, dates[min(7, len(dates) - 1)])
    res["demonstrable_biases"] = demonstrable(res)
    res["corrections_verdict"] = useful(res)
    json.dump(_clean(res), open(a.out, "w"), indent=1, default=str)
    print(json.dumps(_clean({"demonstrable": res["demonstrable_biases"], "corrections": res["corrections_verdict"]}), indent=1))


C2_CATS = ("TITULAR_SECUNDARIO", "ROL", "SUPLENTE")        # V53 follow-up: stars are never recalibrated


def fit_c2(a):
    """Frozen C2 ROLE_PLATT parameters for STACK_V18B_ROLE, non-star categories only, fitted on EVERY V53 walk-forward
    pseudo-line row of V18-B (exploratory 2026-11-01..12-10 + 2025-26 holdout). Used by scripts/eval/v53_c2_compare.py
    (prospective pre-registration, games from 2026-12-12 on - none of them can be in this fit)."""
    P = pd.concat([pd.read_pickle(f"{pre}.rows.pkl") for pre in a.prefixes], ignore_index=True)
    P = P[P.variant == "V18B"]
    out = {"name": "C2_ROLE_PLATT_V18B_NONSTAR", "stack": "STACK_V18B_ROLE", "fitted_through": str(P.date.max()),
           "source": a.source, "rule": "P' = 1 / (1 + exp(-(a + b * logit(clip(P_raw, 0.001, 0.999))))) per (category, market)",
           "params": {}}
    for cat in C2_CATS:
        for mk in LMK:
            q = _pseudo(P[P.cat == cat], mk)
            p = np.clip(q[f"{mk}_pp"].to_numpy(float), 1e-3, 1 - 1e-3)
            a_, b_ = _platt(np.log(p / (1 - p)), q["py"].to_numpy(float))
            out["params"][f"{cat}|{mk}"] = {"a": round(a_, 6), "b": round(b_, 6), "n": int(len(q)), "games": int(q.game_id.nunique())}
    json.dump(out, open(a.out, "w"), indent=1)
    print(json.dumps(out, indent=1))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("out"), r.add_argument("--period", choices=list(PERIODS), required=True)
    r.add_argument("--shard", type=int, default=0), r.add_argument("--shards", type=int, default=1), r.add_argument("--sims", type=int, default=5000)
    r.add_argument("--start"), r.add_argument("--end"), r.add_argument("--every", type=int, default=1)
    s = sub.add_parser("summarize")
    s.add_argument("out"), s.add_argument("prefixes", nargs="+")
    f = sub.add_parser("fit_c2")
    f.add_argument("out"), f.add_argument("prefixes", nargs="+"), f.add_argument("--source", default="")
    a = ap.parse_args()
    {"run": run, "summarize": summarize, "fit_c2": fit_c2}[a.cmd](a)


if __name__ == "__main__":
    main()
