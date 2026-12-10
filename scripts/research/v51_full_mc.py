"""V51 FULL MONTE CARLO walk-forward: V14 vs V18 (V14 + role prior) vs V18-B (V18 with the LEAGUE prior kept for the
3-point share of FGA). Research only: nothing is written to the live state, no snapshot is touched.

  python scripts/research/v51_full_mc.py run OUT_PREFIX --period EXPLORATORY|HOLDOUT [--shard i --shards k] [--sims N]
  python scripts/research/v51_full_mc.py summarize OUT.json PREFIX...

WHAT IS SIMULATED (only information available before the game)
  For every test date d, the minutes engine, the opportunity rates and the team ratings are fitted on games strictly
  before d (leakage guards in MinutesEngine / OpportunityRates). Availability = the game's active list (the official
  inactive list is published before tip); starters = EXPECTED by the minutes model (no lineup leakage); minutes,
  possessions, usage and every opportunity are the SIMULATED ones (production joint simulator, production rating
  anchor 0.295 x point-differential + 0.845 x lineup rating). Nothing from the game's box score enters the forecast.
  The three variants share the same fitted minutes engine, the same rating anchor, the same games and the same random
  seed per date (common random numbers): differences come only from the rates.

PERIODS (fixed before any result was seen - V51 rule against reusing selection games as validation)
  EXPLORATORY  2026-11-01 .. 2026-12-09, every date. These are the games V50 already used to design the role prior and
               to notice the 3PA regression, so they are SELECTION data: V18-B is accepted or rejected here.
  HOLDOUT      2026-01-05 .. 2026-03-31 (season 2025-26), every 3rd date. Never used to design V18 or V18-B; scored only
               after the selection rule below was frozen. Reported as an independent CONFIRMATION, never as selection.
  PROSPECTIVE  frozen pregame snapshots (scripts/eval/v18_compare.py, v18b_compare.py) - the only promotion evidence.

V18-B SELECTION RULE (pre-registered here; EXPLORATORY period, game-clustered bootstrap, MAE per player-game):
  POTENTIAL if all hold for V18-B - V14:  PTS and PRA point estimate < 0;  FGA, FTA, 3PA, REB, AST, MIN CI upper <= +0.02;
  game total MAE CI upper <= +0.25;  and V18-B - V18 on 3PA point estimate < 0.
  POTENTIAL -> V18-B is registered as an independent shadow with its own prospective pre-registration (same criteria as
  V18 vs V14, counting only games after registration). Not POTENTIAL -> it is not registered.

METRICS per variant: PTS, PRA, REB, AST, 3PM, FGA, 3PA, FTA, MIN (bias, MAE, CRPS, P10-P90 coverage, PIT sd); O/U on
pseudo-lines (floor of the last-10 average + 0.5, pre-game only) and on REAL main lines where the odds archive has them
(pregame quotes only; lines are used for SCORING ONLY): Brier, log loss, reliability; game total (bias, MAE, CRPS,
cov80, real total line Brier/log loss), margin, P(home) Brier/log loss; minutes of every available player (MAE incl.
DNP, P(DNP) Brier). COHERENCE per simulated game: accounting (team points = sum of players, points from events,
rebounds <= misses, assists <= teammates' makes, makes <= attempts, minutes = 240 + 25 x OT), inactive players never get
minutes, dependence (team score vs top scorer, two top scorers, PTS vs AST, total vs FGA)."""
from __future__ import annotations

import argparse
import json
import math
import os
import sqlite3
import sys
import time

import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)

D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")
V14 = {"k_use": 50.0, "hl_use_games": 20.0}
VARIANTS = {"V14": V14, "V18": {**V14, "role_prior": True}, "V18B": {**V14, "role_prior": True, "role_prior_league": "p3"}}
PERIODS = {"EXPLORATORY": ("2026-11-01", "2026-12-09", 1), "HOLDOUT": ("2026-01-05", "2026-03-31", 3)}
MK = {"PTS": ["pts"], "REB": ["reb"], "AST": ["ast"], "3PM": ["fg3m"], "PRA": ["pts", "reb", "ast"],
      "FGA": ["fga"], "3PA": ["fg3a"], "FTA": ["fta"], "MIN": ["minutes"]}
REAL_MK = ("PTS", "REB", "AST", "3PM", "PRA")
SEL_GUARD = ("FGA", "FTA", "3PA", "REB", "AST", "MIN")


def _implied(a):
    return 100 / (a + 100) if a > 0 else -a / (-a + 100)


def real_lines(dates):
    """Main pregame line per (game, player, market) and per game total: the last quote captured before tip, the most
    balanced line (smallest over/under implied gap) among books. Scoring only."""
    p = os.path.join(D, "odds", "pregame_evals.db")
    if not os.path.exists(p):
        return {}, {}
    E = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
    last = {}
    for gid, tip, book, kind, mk, pid, side, line, pr, pro, cap in E.execute(
            """SELECT game_id, tip_utc, book, kind, market, player_id, side, line, price, price_other, captured_at FROM evals
               WHERE ((kind='PLAYER') OR (kind='GAME' AND market='TOTAL')) AND side IN ('over','under') AND line IS NOT NULL
                 AND price IS NOT NULL AND price_other IS NOT NULL AND tip_utc >= ? ORDER BY captured_at""", (min(dates),)):
        if cap >= tip:
            continue
        po, pu = (pr, pro) if side == "over" else (pro, pr)
        last[(gid, kind, mk, pid, book, line)] = (po, pu)
    E.close()
    P, T = {}, {}
    for (gid, kind, mk, pid, book, line), (po, pu) in last.items():
        io, iu = _implied(po), _implied(pu)
        gap, fair = abs(io - iu), io / (io + iu)
        if kind == "GAME":
            if gid not in T or gap < T[gid][2]:
                T[gid] = (line, fair, gap)
        elif mk in REAL_MK:
            k = (gid, pid, mk)
            if k not in P or gap < P[k][2]:
                P[k] = (line, fair, gap)
    return P, T


def _corr(a, b):
    a, b = np.asarray(a, float), np.asarray(b, float)
    return float(np.corrcoef(a, b)[0, 1]) if a.std() > 0 and b.std() > 0 else float("nan")


def run(a):
    from nba_platform.lineups.resolve import expected_starters
    from nba_platform.minutes.engine import MinutesEngine
    from nba_platform.minutes.validate import crps_samples
    from nba_platform.pipeline.autopilot import is_neutral
    from nba_platform.rating.team_rating import LineupRating, PointDiffRating, RatingConfig, rest_days
    from nba_platform.sim.game_sim import GameSimulator, TeamInput, accounting_check
    from nba_platform.sim.rates import OpportunityRates, RatesConfig

    logs = pd.read_pickle(f"{D}/real_logs_v3.pkl")
    games = pd.read_pickle(f"{D}/real_games_v3.pkl")
    if "source" in logs:
        logs = logs[logs["source"].isna()]
    if "status" in games:
        games = games[games["status"] == 3]
    segf = [f"{D}/cdnnba_{s}_segments.pkl" for s in ("2024", "2025", "2026") if os.path.exists(f"{D}/cdnnba_{s}_segments.pkl")]
    seg = pd.concat([pd.read_pickle(f) for f in segf]) if segf else None      # None (tests only): bottom-up anchor
    bad = set(games.loc[games["flags"].fillna("") != "", "game_id"]) if "flags" in games else set()
    start, end, every = PERIODS[a.period]
    if a.start:                                       # tests only
        start, end, every = a.start, a.end, a.every
    dates = sorted(d for d in games["game_date_et"].unique() if start <= d <= end)[::every]
    dates = dates[a.shard::a.shards]
    PL, TL = real_lines(dates) if a.period == "EXPLORATORY" else ({}, {})
    rd = rest_days(games).set_index(["game_id", "team_id"])["rest"]
    reason = logs["not_playing_reason"].fillna("").astype(str)
    inactive = reason.str.startswith("INACTIVE")
    played_all = logs[logs["played"] == 1].sort_values("game_date_et")
    prow, mrow, grow = [], [], []
    t0 = time.time()
    for di, d in enumerate(dates):
        hist, ghist = logs[logs["game_date_et"] < d], games[games["game_date_et"] < d]
        eng = MinutesEngine(hist, ghist, d, None)
        R = {k: OpportunityRates(hist, ghist, d, RatesConfig(**v)) for k, v in VARIANTS.items()}
        lr, pdr = (LineupRating(seg, games, d, RatingConfig(ridge=1500.0)), PointDiffRating(games, d)) if seg is not None else (None, None)
        av_h = hist[~hist["not_playing_reason"].fillna("").astype(str).str.startswith("INACTIVE")]
        mproxy = av_h.sort_values("game_date_et").groupby("player_id").tail(10).groupby("player_id")["minutes"].mean()
        last = {p: g.tail(10) for p, g in played_all[played_all["game_date_et"] < d].groupby("player_id")}
        for g in games[games["game_date_et"] == d].itertuples():
            if g.game_id in bad:
                continue
            day = logs[logs["game_id"] == g.game_id].sort_values("played", ascending=False)
            dup = int(day.duplicated(["player_id"]).sum())
            day = day[~day.duplicated(["player_id"])]          # duplicate box rows: keep the played one
            day_av = day[~inactive.reindex(day.index).fillna(False)]
            inact = set(day.loc[inactive.reindex(day.index).fillna(False), "player_id"])
            ti = []
            for tid in (g.home_team_id, g.away_team_id):
                av = list(day_av.loc[day_av["team_id"] == tid, "player_id"])
                ti.append(TeamInput(int(tid), av, expected_starters(av, eng.start_scores(int(tid), av))))
            if min(len(t.available) for t in ti) < 8:
                continue
            neu = is_neutral({"game_id": g.game_id})
            act_tot, act_mar = g.home_score + g.away_score, g.home_score - g.away_score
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
                acc = accounting_check(s)
                m, tot = s.margin.astype(float), s.total.astype(float)
                tl = TL.get(g.game_id)
                gr = {"variant": vk, "date": d, "game_id": g.game_id, "actual_total": act_tot, "actual_margin": act_mar,
                      "total": float(tot.mean()), "margin": float(m.mean()), "total_sd": float(tot.std()),
                      "p_home": float(np.mean(m > 0) + 0.5 * np.mean(m == 0)),
                      "crps_total": crps_samples(tot[::2], act_tot), "crps_margin": crps_samples(m[::2], act_mar),
                      "cov80_total": float(np.percentile(tot, 10) <= act_tot <= np.percentile(tot, 90)),
                      "pit_total": float(np.mean(tot < act_tot) + 0.5 * np.mean(tot == act_tot)),
                      "accounting_ok": all(acc.values()), "accounting_fail": [k for k, v in acc.items() if not v],
                      "inactive_with_minutes": 0, "neutral": neu, "dup_rows": dup}
                if tl and tl[0] != act_tot:
                    gr.update({"total_line": tl[0], "total_over": float(act_tot > tl[0]), "total_p_over": float(np.mean(tot > tl[0])),
                               "total_book_over": tl[1]})
                dep = {}
                for side, T in (("home", s.home), ("away", s.away)):
                    pts = T.stats["pts"]
                    order = np.argsort(-pts.mean(0))
                    dep[f"{side}_score_top"] = _corr(T.score, pts[:, order[0]])
                    dep[f"{side}_top2"] = _corr(pts[:, order[0]], pts[:, order[1]])
                    dep[f"{side}_pts_ast_top"] = _corr(pts[:, order[0]], T.stats["ast"][:, order[0]])
                    gr["inactive_with_minutes"] += int(sum(float(T.stats["minutes"][:, k].max()) > 0
                                                           for k, p in enumerate(T.players) if p in inact))
                    gr[f"{side}_score"] = float(T.score.mean())
                    gr[f"{side}_sum_player_pts"] = float(pts.sum(1).mean())
                dep["total_fga"] = _corr(tot, s.home.stats["fga"].sum(1) + s.away.stats["fga"].sum(1))
                gr.update({f"dep_{k}": v for k, v in dep.items()})
                grow.append(gr)
                for T in (s.home, s.away):
                    act = day[(day["team_id"] == T.team_id)].set_index("player_id")
                    for k, pid in enumerate(T.players):
                        mins_k = T.stats["minutes"][:, k]
                        played = pid in act.index and int(act.loc[pid, "played"]) == 1
                        am_ = float(act.loc[pid, "minutes"]) if played else 0.0
                        mrow.append({"variant": vk, "game_id": g.game_id, "player_id": pid, "min_pred": float(mins_k.mean()),
                                     "min_act": am_, "p_dnp": float(np.mean(mins_k <= 0)), "dnp": float(not played)})
                        keep = mins_k > 0
                        if not played or keep.sum() < 50:
                            continue
                        L = last.get(pid)
                        for mk, cols in MK.items():
                            x = sum(T.stats[c][:, k] for c in cols).astype(float)[keep]
                            y = float(sum(act.loc[pid, c] for c in cols))
                            r = {"variant": vk, "date": d, "game_id": g.game_id, "player_id": pid, "market": mk, "actual": y,
                                 "mean": float(x.mean()), "crps": crps_samples(x[::2], y),
                                 "cov80": float(np.percentile(x, 10) <= y <= np.percentile(x, 90)),
                                 "pit": float(np.mean(x < y) + 0.5 * np.mean(x == y)), "mpg10": float(L["minutes"].mean()) if L is not None else 0.0}
                            if L is not None and len(L) >= 5 and mk != "MIN":
                                line = float(np.floor(sum(L[c].to_numpy(float) for c in cols).mean()) + 0.5)
                                r.update({"pline": line, "p_over": float(np.mean(x > line)), "over": float(y > line)})
                            rl = PL.get((g.game_id, pid, mk))
                            if rl and rl[0] != y:
                                r.update({"rline": rl[0], "rp_over": float(np.mean(x > rl[0])), "rover": float(y > rl[0]),
                                          "rbook": rl[1]})
                            prow.append(r)
        print(json.dumps({"date": d, "games": len(grow) // len(VARIANTS), "s": round(time.time() - t0)}), flush=True)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
    pd.DataFrame(prow).to_pickle(f"{a.out}.props.pkl")
    pd.DataFrame(mrow).to_pickle(f"{a.out}.minutes.pkl")
    pd.DataFrame(grow).to_pickle(f"{a.out}.games.pkl")


# ---------------------------------------------------------------- summary
def _ll(p, y):
    p = np.clip(np.asarray(p, float), 1e-4, 1 - 1e-4)
    return -(y * np.log(p) + (1 - y) * np.log(1 - p))


def boot(diff: pd.Series, gid: pd.Series, reps=2000, seed=5):
    g = diff.groupby(gid.to_numpy()).agg(["sum", "size"])
    idx = np.random.default_rng(seed).integers(0, len(g), (reps, len(g)))
    b = g["sum"].to_numpy()[idx].sum(1) / g["size"].to_numpy()[idx].sum(1)
    return [round(float(np.percentile(b, 2.5)), 4), round(float(np.percentile(b, 97.5)), 4)]


def paired(df, key, metric, a, b):
    A = df[df.variant == a].set_index(key)[metric]
    B = df[df.variant == b].set_index(key)[metric]
    ix = A.index.intersection(B.index)
    d = (A.loc[ix] - B.loc[ix]).astype(float)
    gid = pd.Series(ix.get_level_values(0) if isinstance(ix, pd.MultiIndex) else ix, index=ix)
    return {"diff": round(float(d.mean()), 4), "ci95": boot(d, gid), "n": int(len(d)), "games": int(gid.nunique())}


def reliab(p, y, bins=(0, .2, .35, .45, .55, .65, .8, 1.0)):
    c = pd.cut(p, bins, include_lowest=True)
    t = pd.DataFrame({"p": p, "y": y, "c": c}).groupby("c", observed=True).agg(n=("y", "size"), pred=("p", "mean"), obs=("y", "mean"))
    return [{"bin": str(i), "n": int(r.n), "pred": round(float(r.pred), 3), "obs": round(float(r.obs), 3)} for i, r in t.iterrows()]


def summarize_period(P, M, G):
    out = {"games": int(G.game_id.nunique()), "player_games": int(P[P.market == "PTS"].groupby("variant").size().max()),
           "dates": [str(G.date.min()), str(G.date.max())], "variants": {}, "paired": {}}
    P = P.assign(ae=(P["mean"] - P["actual"]).abs(), err=P["mean"] - P["actual"])
    for v in VARIANTS:
        pv, gv, mv = P[P.variant == v], G[G.variant == v], M[M.variant == v]
        blk = {"markets": {}}
        for mk, d in pv.groupby("market"):
            r = {"bias": round(float(d.err.mean()), 4), "mae": round(float(d.ae.mean()), 4), "crps": round(float(d.crps.mean()), 4),
                 "cov80": round(float(d.cov80.mean()), 4), "pit_sd": round(float(d.pit.std()), 4)}
            if "p_over" in d:
                q = d.dropna(subset=["p_over"])
                if len(q):
                    r["pseudo"] = {"n": len(q), "brier": round(float(((q.p_over - q.over) ** 2).mean()), 4),
                                   "logloss": round(float(_ll(q.p_over, q.over).mean()), 4)}
            if "rp_over" in d:
                q = d.dropna(subset=["rp_over"])
                if len(q):
                    r["real"] = {"n": len(q), "games": int(q.game_id.nunique()), "brier": round(float(((q.rp_over - q.rover) ** 2).mean()), 4),
                                 "logloss": round(float(_ll(q.rp_over, q.rover).mean()), 4),
                                 "book_logloss": round(float(_ll(q.rbook, q.rover).mean()), 4),
                                 "side_right": round(float(((q.rp_over > .5) == (q.rover == 1)).mean()), 4)}
            for lo, hi in ((0, 15), (15, 25), (25, 32), (32, 60)):
                b = d[(d.mpg10 >= lo) & (d.mpg10 < hi)]
                if len(b):
                    r.setdefault("bands", {})[f"{lo}-{hi}"] = {"n": len(b), "bias": round(float(b.err.mean()), 4),
                                                              "pred_over_act": round(float(b["mean"].sum() / max(1e-9, b.actual.sum())), 4)}
            blk["markets"][mk] = r
        allp = pv.dropna(subset=["p_over"]) if "p_over" in pv else pv.iloc[:0]
        if len(allp):
            blk["reliability_pseudo"] = reliab(allp.p_over, allp.over)
        if "rp_over" in pv and pv.rp_over.notna().any():
            q = pv.dropna(subset=["rp_over"])
            blk["reliability_real"] = reliab(q.rp_over, q.rover)
        blk["total"] = {"bias": round(float((gv.total - gv.actual_total).mean()), 3), "mae": round(float((gv.total - gv.actual_total).abs().mean()), 3),
                        "crps": round(float(gv.crps_total.mean()), 3), "cov80": round(float(gv.cov80_total.mean()), 3),
                        "pit_sd": round(float(gv.pit_total.std()), 3), "sd": round(float(gv.total_sd.mean()), 2)}
        if "total_p_over" in gv and gv.total_p_over.notna().any():
            q = gv.dropna(subset=["total_p_over"])
            blk["total"]["real_line"] = {"n": len(q), "brier": round(float(((q.total_p_over - q.total_over) ** 2).mean()), 4),
                                         "logloss": round(float(_ll(q.total_p_over, q.total_over).mean()), 4),
                                         "book_logloss": round(float(_ll(q.total_book_over, q.total_over).mean()), 4)}
        hw = (gv.actual_margin > 0).astype(float)
        blk["margin"] = {"mae": round(float((gv.margin - gv.actual_margin).abs().mean()), 3), "crps": round(float(gv.crps_margin.mean()), 3),
                         "brier_home": round(float(((gv.p_home - hw) ** 2).mean()), 4), "logloss_home": round(float(_ll(gv.p_home, hw).mean()), 4)}
        blk["minutes_all_available"] = {"n": len(mv), "mae": round(float((mv.min_pred - mv.min_act).abs().mean()), 3),
                                        "bias": round(float((mv.min_pred - mv.min_act).mean()), 3),
                                        "brier_dnp": round(float(((mv.p_dnp - mv.dnp) ** 2).mean()), 4)}
        blk["coherence"] = {"accounting_ok_rate": round(float(gv.accounting_ok.mean()), 4),
                            "accounting_failures": sorted({f for l in gv.accounting_fail for f in l}),
                            "inactive_with_minutes": int(gv.inactive_with_minutes.sum()),
                            "duplicate_box_rows_dropped": int(gv.dup_rows.sum()) if "dup_rows" in gv else 0,
                            "team_vs_player_points_max_gap": round(float(max((gv.home_score - gv.home_sum_player_pts).abs().max(),
                                                                             (gv.away_score - gv.away_sum_player_pts).abs().max())), 6),
                            "dependence_mean": {c[4:]: round(float(gv[c].mean()), 3) for c in gv.columns if c.startswith("dep_")}}
        out["variants"][v] = blk
    for a_, b_ in (("V18", "V14"), ("V18B", "V14"), ("V18B", "V18")):
        pd_ = {}
        for mk in MK:
            d = P[P.market == mk]
            r = {"mae": paired(d, ["game_id", "player_id"], "ae", a_, b_), "crps": paired(d, ["game_id", "player_id"], "crps", a_, b_)}
            if "p_over" in d:
                q = d.dropna(subset=["p_over"]).assign(ll=lambda x: _ll(x.p_over, x.over))
                if len(q):
                    r["pseudo_logloss"] = paired(q, ["game_id", "player_id"], "ll", a_, b_)
            if "rp_over" in d:
                q = d.dropna(subset=["rp_over"]).assign(ll=lambda x: _ll(x.rp_over, x.rover))
                if len(q):
                    r["real_logloss"] = paired(q, ["game_id", "player_id"], "ll", a_, b_)
            pd_[mk] = r
        Ga = G.assign(tae=(G.total - G.actual_total).abs())
        pd_["TOTAL"] = {"mae": paired(Ga, "game_id", "tae", a_, b_), "crps": paired(Ga, "game_id", "crps_total", a_, b_)}
        Mm = M.assign(ae=(M.min_pred - M.min_act).abs())
        pd_["MIN_ALL"] = {"mae": paired(Mm, ["game_id", "player_id"], "ae", a_, b_)}
        out["paired"][f"{a_}-{b_}"] = pd_
    return out


def selection(ex):
    p, q = ex["paired"]["V18B-V14"], ex["paired"]["V18B-V18"]
    checks = {"PTS_point_lt_0": p["PTS"]["mae"]["diff"] < 0, "PRA_point_lt_0": p["PRA"]["mae"]["diff"] < 0,
              **{f"{m}_ci_hi_le_0.02": p[m]["mae"]["ci95"][1] <= 0.02 for m in SEL_GUARD},
              "TOTAL_ci_hi_le_0.25": p["TOTAL"]["mae"]["ci95"][1] <= 0.25,
              "3PA_vs_V18_point_lt_0": q["3PA"]["mae"]["diff"] < 0}
    return {"rule": "pre-registered in scripts/research/v51_full_mc.py (EXPLORATORY only)", "checks": checks,
            "verdict": "POTENTIAL" if all(checks.values()) else "NO_POTENTIAL"}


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


def summarize(a):
    res = {"generated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "variants": VARIANTS, "periods": {}}
    for per in PERIODS:
        fr = {k: [] for k in ("props", "minutes", "games")}
        for pre in a.prefixes:
            if f"_{per}_" not in os.path.basename(pre) and not os.path.basename(pre).startswith(per):
                continue
            for k in fr:
                if os.path.exists(f"{pre}.{k}.pkl"):
                    fr[k].append(pd.read_pickle(f"{pre}.{k}.pkl"))
        if not fr["games"]:
            continue
        P, M, G = (pd.concat(fr[k], ignore_index=True) for k in ("props", "minutes", "games"))
        res["periods"][per] = {"role": {"EXPLORATORY": "selection (games already seen in V50)",
                                        "HOLDOUT": "independent confirmation (season 2025-26, never used to design)"}[per],
                               **summarize_period(P, M, G)}
    if "EXPLORATORY" in res["periods"]:
        res["v18b_selection"] = selection(res["periods"]["EXPLORATORY"])
    json.dump(_clean(res), open(a.out, "w"), indent=1, default=str)
    print(json.dumps(res.get("v18b_selection"), indent=1))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("out"), r.add_argument("--period", choices=list(PERIODS), required=True)
    r.add_argument("--shard", type=int, default=0), r.add_argument("--shards", type=int, default=1), r.add_argument("--sims", type=int, default=5000)
    r.add_argument("--start"), r.add_argument("--end"), r.add_argument("--every", type=int, default=1)
    s = sub.add_parser("summarize")
    s.add_argument("out"), s.add_argument("prefixes", nargs="+")
    a = ap.parse_args()
    run(a) if a.cmd == "run" else summarize(a)


if __name__ == "__main__":
    main()
