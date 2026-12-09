"""V49 research (read-only; research option 'v49'). Nothing is published, promoted or written to any model database.

A. OVER/UNDER CALIBRATION CHALLENGERS. Unit = the prop instance the page showed (three_way._lines, unchanged chain:
   frozen pregame snapshot, quote captured before tip, last pre-tip evaluation, most balanced line per player). Each
   challenger is fitted ONLY on instances of games dated strictly before the game being scored (walk-forward), never on
   the book's price, and never changes a projection (means are untouched):
     CURRENT   the page's probability (exact counts -> BETA_MKT on half lines)
     RAW       exact counts, no BETA_MKT
     PLATT     logit p' = a + b logit p (grid least log loss on earlier instances, >= 300)
     PLATT_MK  the same per market (>= 150 earlier instances of that market, else PLATT)
     WIDEN     the player's own simulated distribution widened around its mean, X' = mean + w (X - mean), w in
               [1.0, 1.8] least log loss on earlier instances (>= 300): a wider distribution, same projection
   Scored against CURRENT and against the book's no-vig probability (benchmark only): log loss and Brier, paired by
   game, game-clustered bootstrap 95% CI.
   PRE-REGISTERED 2026-12-09 (before any game of the primary sample): PLATT and WIDEN on the CHAMPION and on V14.
     primary sample: games dated >= 2026-12-10 with settled shown lines; >= 30 games, else PENDING.
     PASS iff log loss difference (challenger - CURRENT) CI upper < 0 AND Brier difference CI upper <= 0.
     Earlier games are EXPLORATORY (already seen). A PASS only makes a challenger a candidate; nothing is promoted
     without the owner's approval.

B. TOTALS BIAS: free throws and points per minute. Per played player: projected vs actual FTA, FTM (= PTS - 2 FGM - 3PM,
   exact identity of the simulated box), FGA, FGM, 3PM, PTS per minute; by week, by volume tier, by competition; team FT
   points vs actual; share of the team-points bias carried by free throws.

C. NBA CUP: group, knockout and neutral-site games separately, against regular-season games of the same dates
   (difference with game-clustered CI). Measured only; no correction is fitted on them.

D. ROLE CHANGES: every played (or projected-to-play) player whose minutes error is >= 10, assigned to ONE first cause:
     OWN_DNP           projected to play, did not play (participation)
     TEAMMATE_OUT_LATE a projected rotation teammate (>= 15 min) did not play and was not OUT in the snapshot
     TEAMMATE_OUT_KNOWN the same, but the teammate was already OUT / DOUBTFUL in the snapshot (model redistribution)
     STARTER_CHANGE    started and was not a projected starter, or the reverse
     BLOWOUT           final margin >= 20
     OVERTIME          the team played > 245 minutes
     EARLY_EXIT        started, played < 50% of projection (injury / fouls), none of the above
     OTHER             coach decision / unexplained
   with the share of the absolute minutes error and whether the information existed before tip.

  python scripts/eval/v49_research.py OUT.json"""
from __future__ import annotations

import json
import math
import os
import sqlite3
import sys
from collections import defaultdict

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts", "eval"))
import v47_accuracy as V  # noqa: E402
from nba_platform.results import three_way as TW  # noqa: E402
from nba_platform.results.finals import final_boxes  # noqa: E402
from nba_platform.results.three_way import Model, _boot, _implied  # noqa: E402
from nba_platform.sources.cup import classify, competition_key  # noqa: E402

D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")
STACKS = {"CHAMPION": "prospective.db", "V14": "shadow_STACK_V14_USAGE.db", "V17": "shadow_STACK_V17_BOX_VOLUME.db"}
PRIMARY_FROM, MIN_GAMES = "2026-12-10", 30
PREREG = ("PLATT", "WIDEN")
_r = V._r
EPS = 1e-4


def paired(per_game):
    d = {g: v for g, v in per_game.items() if v}
    if not d:
        return None
    return {"diff": _r(np.mean([x for v in d.values() for x in v]), 4), "ci95": _boot(d), "games": len(d), "n": sum(len(v) for v in d.values())}


def lg(p):
    p = min(max(p, EPS), 1 - EPS)
    return math.log(p / (1 - p))


def sig(z):
    return 1 / (1 + math.exp(-z))


def ll(p, y):
    p = min(max(p, EPS), 1 - EPS)
    return -(y * math.log(p) + (1 - y) * math.log(1 - p))


def widen_p(dist, line, w):
    lo, c = dist
    c = np.asarray(c, float)
    v = lo + np.arange(len(c))
    mu = float((v * c).sum() / c.sum())
    v2 = mu + w * (v - mu)
    o, u = c[v2 > line].sum(), c[v2 < line].sum()
    return float(o / max(1e-12, o + u))


def fit_platt(X, Y):
    X, Y = np.array([lg(x) for x in X]), np.asarray(Y, float)
    best = None
    for a in np.arange(-1.0, 1.001, 0.05):
        for b in np.arange(0.3, 1.501, 0.05):
            p = np.clip(1 / (1 + np.exp(-(a + b * X))), EPS, 1 - EPS)
            l_ = -np.mean(Y * np.log(p) + (1 - Y) * np.log(1 - p))
            if best is None or l_ < best[0]:
                best = (l_, round(float(a), 2), round(float(b), 2))
    return best[1], best[2]


# ------------------------------------------------------------------------------------------ A. calibration
def calibration(M, games, boxes):
    cal_p = os.path.join(ROOT, "models", "calibration_beta_mkt.json")
    cal = json.load(open(cal_p)) if os.path.exists(cal_p) else None
    TW.OOS_FROM = "2026-10-01"                     # research window: every evaluated quote (runtime only)
    dates = {g["game_id"]: g["game_date_et"] for g in games}
    out = {}
    for name in ("CHAMPION", "V14"):
        Ms = {"CHAMPION": M["CHAMPION"]} if name == "CHAMPION" else {"CHAMPION": M["CHAMPION"], name: M[name]}
        raw = []
        TW._lines(D, Ms, games, boxes, {}, cal, lambda *a: None, {}, {}, rows_out=raw)
        R = []
        for r in raw:
            if r["actual"] is None or r["actual"] == r["line"] or name not in r["p"]:
                continue
            p = r["p"][name]
            q = p["over"] / max(1e-9, p["over"] + p["under"])
            d0 = p.get("_dist")
            if d0 is None:
                continue
            rawq = TW.dist_probs(d0[0], d0[1], r["line"]) if hasattr(TW, "dist_probs") else None
            rq = rawq["over"] / max(1e-9, rawq["over"] + rawq["under"]) if rawq else q
            nv = _implied(r["po"]) / (_implied(r["po"]) + _implied(r["pu"]))
            R.append({"gid": r["gid"], "date": dates.get(r["gid"], r["tip"][:10]), "mk": r["mk"], "line": r["line"], "y": float(r["actual"] > r["line"]),
                      "q": q, "raw": rq, "nv": nv, "dist": d0})
        R.sort(key=lambda x: (x["date"], x["gid"]))
        ds = sorted({x["date"] for x in R})
        prob = {k: [] for k in ("CURRENT", "RAW", "PLATT", "PLATT_MK", "WIDEN", "BOOK_NOVIG")}
        params = {}
        for d in ds:
            prior = [x for x in R if x["date"] < d]          # strictly earlier games only
            today = [x for x in R if x["date"] == d]
            pl = fit_platt([x["q"] for x in prior], [x["y"] for x in prior]) if len(prior) >= 300 else None
            plm = {}
            for mk in {x["mk"] for x in today}:
                pm = [x for x in prior if x["mk"] == mk]
                plm[mk] = fit_platt([x["q"] for x in pm], [x["y"] for x in pm]) if len(pm) >= 150 else pl
            w = 1.0
            if len(prior) >= 300:
                w = min(np.round(np.arange(1.0, 1.81, 0.05), 2), key=lambda w_: sum(ll(widen_p(x["dist"], x["line"], w_), x["y"]) for x in prior))
            params[d] = {"platt": pl, "widen": float(w), "n_prior": len(prior)}
            for x in today:
                x["p"] = {"CURRENT": x["q"], "RAW": x["raw"], "PLATT": sig(pl[0] + pl[1] * lg(x["q"])) if pl else x["q"],
                          "PLATT_MK": sig(plm[x["mk"]][0] + plm[x["mk"]][1] * lg(x["q"])) if plm.get(x["mk"]) else x["q"],
                          "WIDEN": widen_p(x["dist"], x["line"], w) if w != 1.0 else x["q"], "BOOK_NOVIG": x["nv"]}
        blk = {"instances": len(R), "games": len({x["gid"] for x in R}), "dates": [ds[0], ds[-1]] if ds else None,
               "params_last": params[ds[-1]] if ds else None, "fitted_from_date": next((d for d in ds if params[d]["platt"]), None), "scores": {}}
        for k in prob:
            if not R:
                break
            P_ = np.array([x["p"][k] for x in R]); Y = np.array([x["y"] for x in R])
            blk["scores"][k] = {"logloss": _r(np.mean([ll(p, y) for p, y in zip(P_, Y)]), 4), "brier": _r(np.mean((P_ - Y) ** 2), 4),
                                "mean_p_over": _r(P_.mean()), "real_over": _r(Y.mean())}
        bands = []
        for lo, hi in ((0, .3), (.3, .4), (.4, .5), (.5, .6), (.6, .7), (.7, 1.01)):
            S = [x for x in R if lo <= x["q"] < hi]
            if S:
                bands.append({"band": f"{lo:.1f}-{min(hi, 1):.1f}", "n": len(S), "p_over": _r(np.mean([x["q"] for x in S])), "real_over": _r(np.mean([x["y"] for x in S])),
                              "book_novig": _r(np.mean([x["nv"] for x in S]))})
        blk["current_reliability"] = bands
        blk["by_market"] = {mk: {"n": len(S), "current_logloss": _r(np.mean([ll(x["q"], x["y"]) for x in S]), 4),
                                 "book_logloss": _r(np.mean([ll(x["nv"], x["y"]) for x in S]), 4), "real_over": _r(np.mean([x["y"] for x in S])),
                                 "mean_p_over": _r(np.mean([x["q"] for x in S]))}
                            for mk in sorted({x["mk"] for x in R}) for S in [[x for x in R if x["mk"] == mk]]}

        def diffs(k, sample):
            S = [x for x in R if sample(x)]
            L, B = defaultdict(list), defaultdict(list)
            for x in S:
                L[x["gid"]].append(ll(x["p"][k], x["y"]) - ll(x["p"]["CURRENT"], x["y"]))
                B[x["gid"]].append((x["p"][k] - x["y"]) ** 2 - (x["p"]["CURRENT"] - x["y"]) ** 2)
            return {"logloss": paired(L), "brier": paired(B)}
        blk["vs_current_exploratory"] = {k: diffs(k, lambda x: x["date"] < PRIMARY_FROM) for k in prob if k != "CURRENT"}
        prim = {k: diffs(k, lambda x: x["date"] >= PRIMARY_FROM) for k in PREREG}
        ng = len({x["gid"] for x in R if x["date"] >= PRIMARY_FROM})
        verdict = {}
        for k in PREREG:
            l_, b_ = prim[k]["logloss"], prim[k]["brier"]
            ok = bool(l_ and b_ and l_["ci95"] and b_["ci95"] and l_["ci95"][1] < 0 and b_["ci95"][1] <= 0)
            verdict[k] = "PENDING" if ng < MIN_GAMES else ("PASS" if ok else "NOT_PASS")
        blk["PREREG"] = {"primary_from": PRIMARY_FROM, "games": ng, "min_games": MIN_GAMES, "verdict": verdict, "primary": prim}
        out[name] = blk
    return out


# ------------------------------------------------------------------------------------------ B. totals / free throws
def ft_bias(P, G):
    rows = [r for r in P if r["played"] and all(k in r["m"] for k in ("PTS", "FGM", "3PM", "FTA", "MIN"))]
    for r in rows:
        m = r["m"]
        r["_ftm"] = (m["PTS"]["pred"] - 2 * m["FGM"]["pred"] - m["3PM"]["pred"], m["PTS"]["act"] - 2 * m["FGM"]["act"] - m["3PM"]["act"])
    def agg(S):
        if not S:
            return None
        o = {"n": len(S), "games": len({r["gid"] for r in S})}
        for k in ("PTS", "FGA", "FGM", "3PM", "FTA", "MIN"):
            pr = sum(r["m"][k]["pred"] for r in S if k in r["m"]); ac = sum(r["m"][k]["act"] for r in S if k in r["m"])
            o[k] = {"pred_per_game": _r(pr / len(S), 3), "act_per_game": _r(ac / len(S), 3), "ratio": _r(pr / ac if ac else None, 4)}
        fp, fa = sum(r["_ftm"][0] for r in S), sum(r["_ftm"][1] for r in S)
        o["FTM"] = {"pred_per_game": _r(fp / len(S), 3), "act_per_game": _r(fa / len(S), 3), "ratio": _r(fp / fa if fa else None, 4)}
        fta_p, fta_a = sum(r["m"]["FTA"]["pred"] for r in S), sum(r["m"]["FTA"]["act"] for r in S)
        o["FT_PCT"] = {"pred": _r(fp / fta_p if fta_p else None, 4), "act": _r(fa / fta_a if fta_a else None, 4)}
        mp, ma = sum(r["m"]["MIN"]["pred"] for r in S), sum(r["m"]["MIN"]["act"] for r in S)
        pp, pa = sum(r["m"]["PTS"]["pred"] for r in S), sum(r["m"]["PTS"]["act"] for r in S)
        o["PTS_per_36"] = {"pred": _r(36 * pp / mp, 3), "act": _r(36 * pa / ma, 3), "ratio": _r((pp / mp) / (pa / ma), 4)}
        o["FTA_per_36"] = {"pred": _r(36 * fta_p / mp, 3), "act": _r(36 * fta_a / ma, 3), "ratio": _r((fta_p / mp) / (fta_a / ma), 4)}
        # where the points bias sits: 2-pt makes, 3-pt makes, free throws (per player-game)
        f2 = sum(2 * (r["m"]["FGM"]["pred"] - r["m"]["3PM"]["pred"]) - 2 * (r["m"]["FGM"]["act"] - r["m"]["3PM"]["act"]) for r in S) / len(S)
        f3 = sum(3 * (r["m"]["3PM"]["pred"] - r["m"]["3PM"]["act"]) for r in S) / len(S)
        ft = (fp - fa) / len(S)
        tot = f2 + f3 + ft
        o["pts_bias_split"] = {"two_pt": _r(f2, 3), "three_pt": _r(f3, 3), "free_throws": _r(ft, 3), "total": _r(tot, 3),
                               "ft_share": _r(ft / tot if tot else None, 3)}
        return o
    wk = defaultdict(list)
    for r in rows:
        wk[r["date"][:8] + ("01" if r["date"][8:] < "08" else "08" if r["date"][8:] < "15" else "15" if r["date"][8:] < "22" else "22")].append(r)
    tiers = defaultdict(list)
    for r in rows:
        mp = r["m"]["MIN"]["pred"]
        tiers["proj_min_" + ("00-15" if mp < 15 else "15-25" if mp < 25 else "25-32" if mp < 32 else "32+")].append(r)
    hi_ft = defaultdict(list)
    for r in rows:
        f36 = 36 * r["m"]["FTA"]["pred"] / max(1.0, r["m"]["MIN"]["pred"])
        hi_ft["proj_FTA36_" + ("<3" if f36 < 3 else "3-6" if f36 < 6 else "6+")].append(r)
    comp = defaultdict(list)
    for r in rows:
        comp[competition_key(r["gid"])].append(r)
    return {"all": agg(rows), "by_period": {k: agg(v) for k, v in sorted(wk.items())}, "by_projected_minutes": {k: agg(v) for k, v in sorted(tiers.items())},
            "by_projected_fta_rate": {k: agg(v) for k, v in sorted(hi_ft.items())}, "by_competition": {k: agg(v) for k, v in sorted(comp.items())}}


# ------------------------------------------------------------------------------------------ C. NBA Cup
def cup_eval(P, G):
    def key(gid):
        c = classify(gid)
        if not c:
            return "REGULAR" if str(gid).startswith("002") else "OTHER"
        return "CUP_NEUTRAL" if c.get("neutral") else ("CUP_KNOCKOUT" if c["knockout"] else "CUP_GROUP")
    out = {}
    cup_dates = {g["date"] for g in G if key(g["gid"]).startswith("CUP")}
    for k in ("REGULAR", "REGULAR_SAME_DATES", "CUP_GROUP", "CUP_KNOCKOUT", "CUP_NEUTRAL"):
        if k == "REGULAR_SAME_DATES":
            gk = [g for g in G if key(g["gid"]) == "REGULAR" and g["date"] in cup_dates]
        else:
            gk = [g for g in G if key(g["gid"]) == k]
        ids = {g["gid"] for g in gk}
        pk = [r for r in P if r["gid"] in ids and r["played"]]
        blk = {"games": len(gk)}
        for mk in ("TOTAL", "MARGIN", "HOME_PTS", "AWAY_PTS"):
            s = V.summarize([g["m"][mk] for g in gk if mk in g["m"]])
            blk[mk] = {x: s.get(x) for x in ("n", "mae", "bias", "crps", "cov80")}
        w = [g for g in gk if g["p_home_win"] is not None]
        blk["p_home_win"] = {"n": len(w), "brier": _r(np.mean([(g["p_home_win"] - g["home_win"]) ** 2 for g in w]), 4) if w else None,
                             "mean_p": _r(np.mean([g["p_home_win"] for g in w])) if w else None, "home_win_rate": _r(np.mean([g["home_win"] for g in w])) if w else None}
        for mk in ("MIN", "PTS", "FTA"):
            s = V.summarize([dict(r["m"][mk], gid=r["gid"]) for r in pk if mk in r["m"]])
            blk[mk] = {x: s.get(x) for x in ("n", "mae", "bias")}
        s = V.summarize([dict(r["m"]["MIN"], gid=r["gid"]) for r in pk if "MIN" in r["m"] and r["started"]])
        blk["MIN_starters"] = {x: s.get(x) for x in ("n", "mae", "bias")}
        pace = [(g["pace"] or {}).get("poss_mean") for g in gk]
        po = [(p, g["poss"]) for p, g in zip(pace, gk) if p and g["poss"]]
        blk["poss_bias"] = _r(np.mean([a - b for a, b in po]), 2) if po else None
        out[k] = blk
    # Cup group total error minus regular games' mean error, game-clustered CI (difference of means)
    reg = [g["m"]["TOTAL"]["pred"] - g["m"]["TOTAL"]["act"] for g in G if key(g["gid"]) == "REGULAR" and "TOTAL" in g["m"]]
    rng = np.random.default_rng(7)
    for k in ("CUP_GROUP", "CUP_KNOCKOUT"):
        cg = [g["m"]["TOTAL"]["pred"] - g["m"]["TOTAL"]["act"] for g in G if key(g["gid"]) == k and "TOTAL" in g["m"]]
        if len(cg) >= 3 and len(reg) >= 10:
            bs = [rng.choice(cg, len(cg)).mean() - rng.choice(reg, len(reg)).mean() for _ in range(4000)]
            out[k]["total_bias_minus_regular"] = {"diff": _r(np.mean(cg) - np.mean(reg), 2), "ci95": [_r(np.percentile(bs, 2.5), 2), _r(np.percentile(bs, 97.5), 2)],
                                                  "n_cup": len(cg), "n_regular": len(reg)}
    out["_rule"] = "Measured only. No Cup-specific correction is fitted (knockout n is small); the neutral site is handled structurally (no home edge)."
    return out


# ------------------------------------------------------------------------------------------ D. role changes
def role_changes(name, m, games, boxes, P):
    byg = defaultdict(list)
    for r in P:
        if "MIN" in r["m"]:
            byg[r["gid"]].append(r)
    tips = {g: t for g, d, t, *_ in games}
    rows = []
    for gid, R in byg.items():
        b = boxes.get(gid)
        sid = m.snapshot_before(gid, tips[gid])
        if not (b and sid):
            continue
        ctx = json.loads(m.c.execute("SELECT context FROM forecast_snapshots WHERE snapshot_id=?", (sid,)).fetchone()[0] or "{}")
        st_all = {**((ctx.get("statuses") or {}).get("home") or {}), **((ctx.get("statuses") or {}).get("away") or {})}
        proj_st = set()
        for side in ("home", "away"):
            sc = (ctx.get("scenarios") or {}).get(side) or []
            if sc:
                proj_st |= set(sc[0].get("starters") or [])
        team_of, tmin, margin = {}, defaultdict(float), None
        for side in ("homeTeam", "awayTeam"):
            for pl in b[side]["players"]:
                team_of[f"P{pl['personId']}"] = side
                tmin[side] += V.actual(pl.get("statistics") or {}, "MIN") or 0.0
        hs, as_ = b["homeTeam"].get("score"), b["awayTeam"].get("score")
        margin = abs(float(hs) - float(as_)) if hs is not None and as_ is not None else 0.0
        missing = defaultdict(list)                    # projected rotation players who did not play, by team
        for r in R:
            if not r["played"] and r["m"]["MIN"]["pred"] >= 15:
                missing[team_of.get(r["pid"])].append(st_all.get(r["pid"]))
        for r in R:
            e = r["m"]["MIN"]["pred"] - r["m"]["MIN"]["act"]
            if abs(e) < 10:
                continue
            side = team_of.get(r["pid"])
            if not r["played"]:
                cause = "OWN_DNP"
                known = r["status"] in ("OUT", "DOUBTFUL", "QUESTIONABLE")
            elif e < 0 and missing.get(side):
                late = any(s not in ("OUT", "DOUBTFUL", "NOT_WITH_TEAM", "SUSPENDED") for s in missing[side])
                cause = "TEAMMATE_OUT_LATE" if late else "TEAMMATE_OUT_KNOWN"
                known = not late
            elif r["started"] != (r["pid"] in proj_st) and proj_st:
                cause, known = "STARTER_CHANGE", False
            elif margin >= 20:
                cause, known = "BLOWOUT", False
            elif tmin[side] > 245:
                cause, known = "OVERTIME", False
            elif r["started"] and r["m"]["MIN"]["act"] < 0.5 * r["m"]["MIN"]["pred"]:
                cause, known = "EARLY_EXIT", False
            else:
                cause, known = "OTHER", False
            rows.append({"gid": gid, "cause": cause, "abs_err": abs(e), "signed": -e, "known_pretip": known, "status": r["status"]})
    allerr = sum(abs(r["m"]["MIN"]["pred"] - r["m"]["MIN"]["act"]) for r in P if "MIN" in r["m"])
    out = {"model": name, "rows": len(rows), "share_of_all_min_abs_error": _r(sum(x["abs_err"] for x in rows) / max(1e-9, allerr)), "causes": {}}
    for c in sorted({x["cause"] for x in rows}):
        S = [x for x in rows if x["cause"] == c]
        out["causes"][c] = {"n": len(S), "share_of_role_change_error": _r(sum(x["abs_err"] for x in S) / max(1e-9, sum(x["abs_err"] for x in rows))),
                            "mean_actual_minus_proj": _r(np.mean([x["signed"] for x in S]), 2), "status_known_pretip": _r(np.mean([x["known_pretip"] for x in S]))}
    return out


def main(path):
    boxes = final_boxes(D)
    M = {k: Model(sqlite3.connect(f"file:{os.path.join(D, 'live', f)}?mode=ro", uri=True)) for k, f in STACKS.items()
         if os.path.exists(os.path.join(D, "live", f))}
    C = M["CHAMPION"].c
    games = C.execute("SELECT game_id, game_date_et, tip_utc, home_poss, away_poss FROM games WHERE tip_utc < ? ORDER BY tip_utc", (V.NOW,)).fetchall()
    gl = [{"game_id": g, "tip_utc": t, "game_date_et": d} for g, d, t, *_ in games]
    res = {"generated_at": V.NOW[:19] + "Z", "rule": __doc__.split("\n\n")[0].strip()}
    try:
        res["A_over_under_calibration"] = calibration(M, gl, boxes)
    except Exception as e:  # noqa: BLE001  research block must not hide the others
        res["A_over_under_calibration"] = {"error": repr(e)[:500]}
    res["B_totals_free_throws"], res["C_nba_cup"], res["D_role_changes"] = {}, {}, {}
    for k, m in M.items():
        P, G, _ = V.collect(k, m, games, boxes)
        res["B_totals_free_throws"][k] = ft_bias(P, G)
        res["C_nba_cup"][k] = cup_eval(P, G)
        res["D_role_changes"][k] = role_changes(k, m, games, boxes, P)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    json.dump(res, open(path, "w"), indent=1, default=str)
    a = res["A_over_under_calibration"]
    print(json.dumps({k: (v.get("scores"), v.get("PREREG", {}).get("verdict")) if isinstance(v, dict) and "scores" in v else v for k, v in a.items()}, default=str)[:2500])


if __name__ == "__main__":
    main(sys.argv[1])
