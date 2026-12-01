"""V29 Over/Under bias audit (read-only). Real pre-tip quotes the page evaluated, against the frozen snapshots and box scores.

  python scripts/eval/over_under_audit.py OUT.json            (env NBA_DATA_DIR)

Unit = one PROP INSTANCE: (game, book, player, market, line) with both sides priced, taken at its LAST pre-tip evaluation
(the state the page showed at tip; captured and snapshotted before tip). Window changes use every pre-tip evaluation.
Only aggregates are written (no raw prices / lines of the licensed feed).

Sections
  favour        share of instances where the model favours Over / Under, mean (projection - line), mean P(over),
                mean book no-vig P(over); all lines vs the line the page shows (most balanced prices per player)
  realised      settled instances: real Over frequency (pushes excluded) vs model P(over) vs book no-vig; Brier/logloss
  offset        how far the median of the model distribution sits below its mean, and P(over) at line == projection
  windows       P(over) of the same instance across 6H / 90M / 30M
  books         favour share and realised Over frequency per book
  tiers         players ranked by PRE-GAME offensive volume ((FGA + 0.44 FTA) per game and minutes, season to date, only
                games before the game date): T1 top 30, T2 31-100, T3 rest; projection vs line vs actual for PTS, FGA,
                3PA, FTA, minutes, efficiency; error decomposition minutes x volume x efficiency (exact, ratio of sums)
  team_share    within each team-game: projected share of team points / shots by tier vs actual share
  top_players   T1 players with >= 3 settled games: mean errors with standard errors
  integrity     quotes captured after tip (must be 0), player not in snapshot, sides inverted check"""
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
from nba_platform.core.timeutil import iso_duration_minutes  # noqa: E402

D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")
MKTS = ("PTS", "REB", "AST", "3PM", "PRA", "PR", "PA", "RA")
STAT = {"PTS": ("pts",), "REB": ("reb",), "AST": ("ast",), "3PM": ("fg3m",), "PRA": ("pts", "reb", "ast"),
        "PR": ("pts", "reb"), "PA": ("pts", "ast"), "RA": ("reb", "ast")}
VOL_MKTS = ("PTS", "FGA", "3PA", "FTA")
rng = np.random.default_rng(29)


def implied(a):
    return 100 / (a + 100) if a > 0 else -a / (-a + 100)


def novig(p_o, p_u):
    a, b = implied(p_o), implied(p_u)
    return a / (a + b)


def boot_mean(per_game: dict, n=1000):
    gs = [g for g in per_game if len(per_game[g])]
    if len(gs) < 5:
        return [None, None]
    arr = [np.asarray(per_game[g], float) for g in gs]
    vals = []
    for _ in range(n):
        pick = rng.integers(0, len(gs), len(gs))
        x = np.concatenate([arr[i] for i in pick])
        vals.append(x.mean())
    return [round(float(np.percentile(vals, 2.5)), 4), round(float(np.percentile(vals, 97.5)), 4)]


def r(x, k=3):
    return None if x is None or (isinstance(x, float) and not math.isfinite(x)) else round(float(x), k)


# ------------------------------------------------------------------------------------------------ data
def boxes():
    from nba_platform.results.finals import final_boxes
    out = {}
    for gid, g in final_boxes(D).items():
        rows, team_pts = {}, {}
        for side in ("homeTeam", "awayTeam"):
            team_pts[int(g[side]["teamId"])] = int(g[side]["score"])
            for p in g[side]["players"]:
                st = p.get("statistics") or {}
                v = lambda k: float(st.get(k) or 0)          # noqa: E731
                rows[f"P{p['personId']}"] = {"played": str(p.get("played", "0")) == "1", "team": int(g[side]["teamId"]),
                                            "min": iso_duration_minutes(st.get("minutes")) or 0.0, "pts": v("points"),
                                            "reb": v("reboundsTotal"), "ast": v("assists"), "fg3m": v("threePointersMade"),
                                            "fga": v("fieldGoalsAttempted"), "fg3a": v("threePointersAttempted"),
                                            "fta": (float(st["freeThrowsAttempted"]) if st.get("freeThrowsAttempted") is not None else None),
                                            "source": g.get("_source") or "NBA_OFFICIAL"}
        out[gid] = {"rows": rows, "team_pts": team_pts, "source": g.get("_source") or "NBA_OFFICIAL"}
    return out


def label_for(c, sid):
    for q in ("SELECT settled_label FROM settlements WHERE snapshot_id=? AND component='PROPS' LIMIT 1",
              "SELECT published_label FROM forecast_publications WHERE snapshot_id=? AND component='PROPS'"):
        try:
            x = c.execute(q, (sid,)).fetchone()
        except sqlite3.Error:
            x = None
        if x and x[0]:
            return x[0]
    return "BASE"


def projections(c, sid, cache={}):
    if sid in cache:
        return cache[sid]
    lab = label_for(c, sid)
    out = defaultdict(dict)
    for pid, tid, mk, mean, median, mins in c.execute(
            "SELECT player_id, team_id, market, mean, median, minutes_mean FROM prop_forecasts WHERE snapshot_id=? AND scenario=?", (sid, lab)):
        out[pid][mk] = (mean, median)
        out[pid]["_min"], out[pid]["_team"] = mins, tid
    if not out:                                           # published label missing: any scenario of that snapshot
        for pid, tid, mk, mean, median, mins in c.execute(
                "SELECT player_id, team_id, market, mean, median, minutes_mean FROM prop_forecasts WHERE snapshot_id=? AND scenario='BASE'", (sid,)):
            out[pid][mk] = (mean, median)
            out[pid]["_min"], out[pid]["_team"] = mins, tid
    cache[sid] = dict(out)
    return cache[sid]


def volume_ranks(c):
    """Per game date: rank of every player by season-to-date (FGA + 0.44 FTA) per game, games strictly BEFORE that date
    (>= 5 games played). Pre-game information only."""
    rows = c.execute("""SELECT player_id, game_date_et, fga, fta, minutes FROM player_game_logs
                        WHERE played=1 AND game_date_et >= '2026-10-01' AND fga IS NOT NULL ORDER BY game_date_et""").fetchall()
    dates = sorted({d for _, d, *_ in rows})
    acc = defaultdict(lambda: [0.0, 0.0, 0])
    ranks, i = {}, 0
    for d in dates + ["9999-99-99"]:
        while i < len(rows) and rows[i][1] < d:
            pid, _, fga, fta, mins = rows[i]
            a = acc[pid]
            a[0] += (fga or 0) + 0.44 * (fta or 0)
            a[1] += mins or 0
            a[2] += 1
            i += 1
        vol = sorted(((v[0] / v[2], p) for p, v in acc.items() if v[2] >= 5), reverse=True)
        ranks[d] = {p: (k + 1, v) for k, (v, p) in enumerate(vol)}
    return ranks


def tier_of(rank):
    if rank is None:
        return "T3"
    return "T1" if rank <= 30 else ("T2" if rank <= 100 else "T3")


def instances(E, P):
    """Last pre-tip evaluation per (game, book, player, market, line), both sides priced."""
    games = {}
    for gid, tip in P.execute("SELECT game_id, tip_utc FROM games"):
        games[gid] = tip
    rows = E.execute("""SELECT game_id, tip_utc, book, player_id, market, side, line, price, price_other, captured_at, snapshot_id,
                               snapshot_created_at, p_model, p_model_other, p_push FROM evals WHERE kind='PLAYER' ORDER BY captured_at""").fetchall()
    last, hist, late = {}, defaultdict(list), 0
    for (gid, tip, book, pid, mk, side, line, pr, pro, cap, sid, screated, pm, pmo, pp) in rows:
        if mk not in MKTS or side not in ("over", "under") or pr is None or pro is None or pm is None or pmo is None:
            continue
        if cap >= tip or (screated or "") >= tip:
            late += 1
            continue
        p_over, p_under = (pm, pmo) if side == "over" else (pmo, pm)
        po_price, pu_price = (pr, pro) if side == "over" else (pro, pr)
        k = (gid, book, pid, mk, line)
        rec = {"game_id": gid, "tip": tip, "book": book, "player_id": pid, "market": mk, "line": line, "p_over": p_over,
               "p_under": p_under, "p_push": pp or 0.0, "nv_over": novig(po_price, pu_price), "sid": sid, "cap": cap,
               "imp_gap": abs(implied(po_price) - implied(pu_price))}
        last[k] = rec
        hist[k].append(rec)
    return list(last.values()), hist, late


# ------------------------------------------------------------------------------------------------ main
def main(out):
    P = sqlite3.connect(f"file:{os.path.join(D, 'live', 'prospective.db')}?mode=ro", uri=True)
    E = sqlite3.connect(f"file:{os.path.join(D, 'odds', 'pregame_evals.db')}?mode=ro", uri=True)
    B = boxes()
    ranks = volume_ranks(P)
    rank_dates = sorted(ranks)
    gdate = dict(P.execute("SELECT game_id, game_date_et FROM games"))
    win_of = dict(P.execute("SELECT snapshot_id, refresh_window FROM forecast_snapshots"))
    inst, hist, late = instances(E, P)

    def rank_for(pid, gid):
        d = gdate.get(gid)
        if not d:
            return None, None
        import bisect
        k = bisect.bisect_right(rank_dates, d) - 1         # last ranking computed from games strictly before d
        while k >= 0 and rank_dates[k] > d:
            k -= 1
        rk = ranks.get(d) or (ranks[rank_dates[k]] if k >= 0 else {})
        return rk.get(pid, (None, None))

    # enrich
    not_in_snap = 0
    for x in inst:
        pr = projections(P, x["sid"]).get(x["player_id"])
        if not pr or x["market"] not in pr:
            x["proj"] = None
            not_in_snap += 1
            continue
        x["proj"], x["median"] = pr[x["market"]]
        x["proj_min"] = pr.get("_min")
        x["team"] = pr.get("_team")
        for vm in VOL_MKTS:
            x["proj_" + vm] = (pr.get(vm) or (None, None))[0]
        rk, vol = rank_for(x["player_id"], x["game_id"])
        x["rank"], x["tier"] = rk, tier_of(rk)
        b = B.get(x["game_id"])
        row = b["rows"].get(x["player_id"]) if b else None
        if row is not None and row["played"]:
            x["actual"] = sum(row[s] for s in STAT[x["market"]])
            x["act_row"] = row
    inst = [x for x in inst if x.get("proj") is not None]

    # page selection: per (game, player, market) the line with the most balanced prices (web/index.html bindPropsTab)
    shown = {}
    for x in inst:
        k = (x["game_id"], x["player_id"], x["market"])
        if k not in shown or x["imp_gap"] < shown[k]["imp_gap"]:
            shown[k] = x
    shown_ids = {id(v) for v in shown.values()}

    res = {"n_instances": len(inst), "n_games": len({x["game_id"] for x in inst}),
           "integrity": {"evaluations_after_tip_excluded": late, "player_not_in_snapshot": not_in_snap}}

    # ---------------- favour
    def favour(lst):
        if not lst:
            return {"n": 0}
        po = np.array([x["p_over"] for x in lst]); pu = np.array([x["p_under"] for x in lst])
        d = np.array([x["proj"] - x["line"] for x in lst]); nv = np.array([x["nv_over"] for x in lst])
        pg = defaultdict(list)
        for x, v in zip(lst, (po > pu).astype(float)):
            pg[x["game_id"]].append(v)
        return {"n": len(lst), "games": len(pg), "pct_over_favoured": r(100 * np.mean(po > pu), 1), "pct_under_favoured": r(100 * np.mean(pu > po), 1),
                "pct_over_favoured_ci95": [r(100 * v, 1) if v is not None else None for v in boot_mean(pg)],
                "mean_proj_minus_line": r(d.mean(), 3), "median_proj_minus_line": r(np.median(d), 3),
                "pct_proj_above_line": r(100 * np.mean(d > 0), 1), "mean_p_over": r(po.mean(), 4), "mean_book_novig_over": r(nv.mean(), 4),
                "pct_over_ge_55": r(100 * np.mean(po >= .55), 1), "pct_under_ge_55": r(100 * np.mean(pu >= .55), 1)}

    res["favour"] = {mk: {"all_lines": favour([x for x in inst if x["market"] == mk]),
                          "page_line": favour([x for x in inst if x["market"] == mk and id(x) in shown_ids])} for mk in MKTS}

    # ---------------- realised
    def realised(lst):
        s = [x for x in lst if "actual" in x and x["actual"] != x["line"]]
        if len(s) < 20:
            return {"n": len(s), "status": "INSUFFICIENT DATA"}
        y = np.array([float(x["actual"] > x["line"]) for x in s])
        q = np.array([x["p_over"] / max(1e-9, x["p_over"] + x["p_under"]) for x in s])   # conditional on no push
        nv = np.array([x["nv_over"] for x in s])
        err = np.array([x["proj"] - x["actual"] for x in s])
        pg = defaultdict(list); pe = defaultdict(list)
        for x, v, e in zip(s, y, err):
            pg[x["game_id"]].append(v); pe[x["game_id"]].append(e)
        cl = lambda p: np.clip(p, 1e-4, 1 - 1e-4)                    # noqa: E731
        return {"n": len(s), "games": len(pg), "real_over_rate": r(y.mean(), 4), "real_over_rate_ci95": boot_mean(pg),
                "model_mean_p_over": r(q.mean(), 4), "book_mean_novig_over": r(nv.mean(), 4),
                "brier_model": r(np.mean((q - y) ** 2), 4), "brier_book": r(np.mean((nv - y) ** 2), 4),
                "logloss_model": r(-np.mean(y * np.log(cl(q)) + (1 - y) * np.log(1 - cl(q))), 4),
                "logloss_book": r(-np.mean(y * np.log(cl(nv)) + (1 - y) * np.log(1 - cl(nv))), 4),
                "proj_minus_actual": r(err.mean(), 3), "proj_minus_actual_ci95": boot_mean(pe),
                "line_minus_actual": r(np.mean([x["line"] - x["actual"] for x in s]), 3),
                "hit_rate_model_side": r(np.mean([(x["p_over"] > x["p_under"]) == (x["actual"] > x["line"]) for x in s]), 4)}

    res["realised"] = {mk: realised([x for x in inst if x["market"] == mk and id(x) in shown_ids]) for mk in MKTS}

    # ---------------- offset: distribution shape
    off = {}
    for mk in MKTS:
        s = [x for x in inst if x["market"] == mk and id(x) in shown_ids and x.get("median") is not None]
        if len(s) < 20:
            continue
        mm = np.array([x["proj"] - x["median"] for x in s])
        d = np.array([x["proj"] - x["line"] for x in s]); po = np.array([x["p_over"] for x in s])
        near = np.abs(d) <= 0.5
        A = np.vstack([np.ones_like(d), d]).T
        coef, *_ = np.linalg.lstsq(A, po, rcond=None)
        off[mk] = {"n": len(s), "mean_minus_median": r(mm.mean(), 3), "p_over_when_proj_within_0.5_of_line": r(po[near].mean(), 4) if near.sum() else None,
                   "n_near": int(near.sum()), "p_over_at_proj_eq_line_fit": r(coef[0], 4), "p_over_per_unit_proj_minus_line": r(coef[1], 4),
                   "proj_minus_line_where_p_over_is_0.5": r((0.5 - coef[0]) / coef[1], 3) if coef[1] else None}
        sr = [x for x in s if "actual" in x and x["actual"] != x["line"]]
        nr = [x for x in sr if abs(x["proj"] - x["line"]) <= 0.5]
        if len(nr) >= 20:
            off[mk]["real_over_rate_when_proj_within_0.5_of_line"] = r(np.mean([x["actual"] > x["line"] for x in nr]), 4)
            off[mk]["n_near_settled"] = len(nr)
    res["offset"] = off

    # ---------------- windows
    wres = defaultdict(lambda: defaultdict(list))
    for k, lst in hist.items():
        mk = k[3]
        for x in lst:
            w = win_of.get(x["sid"])
            if w:
                wres[mk][w].append(x["p_over"] - x["p_under"])
    res["windows"] = {mk: {w: {"n": len(v), "mean_p_over_minus_p_under": r(np.mean(v), 4), "pct_over_favoured": r(100 * np.mean(np.array(v) > 0), 1)}
                           for w, v in sorted(ws.items())} for mk, ws in wres.items()}

    # ---------------- books
    bk = defaultdict(list)
    for x in inst:
        bk[(x["book"], x["market"])].append(x)
    res["books"] = {f"{b}|{mk}": {**{k: v for k, v in favour(l).items() if k in ("n", "pct_over_favoured", "mean_proj_minus_line", "mean_book_novig_over")},
                                  "real_over_rate": realised(l).get("real_over_rate")}
                    for (b, mk), l in sorted(bk.items()) if len(l) >= 30}

    # ---------------- tiers (PTS page line, settled, played)
    tiers = {}
    pts_rows = [x for x in inst if x["market"] == "PTS" and id(x) in shown_ids]
    for t in ("T1", "T2", "T3"):
        s = [x for x in pts_rows if x["tier"] == t]
        st = [x for x in s if "act_row" in x and x.get("proj_FGA") is not None and x.get("proj_min") and x["act_row"]["fta"] is not None]
        o = {"favour": favour(s), "realised": realised(s)}
        if len(st) >= 20:
            a = lambda f: float(sum(f(x) for x in st))           # noqa: E731
            M_h, M_a = a(lambda x: x["proj_min"]), a(lambda x: x["act_row"]["min"])
            S_h = a(lambda x: x["proj_FGA"] + 0.44 * (x["proj_FTA"] or 0)); S_a = a(lambda x: x["act_row"]["fga"] + 0.44 * x["act_row"]["fta"])
            P_h, P_a = a(lambda x: x["proj"]), a(lambda x: x["act_row"]["pts"])
            V_h, V_a, E_h, E_a = S_h / M_h, S_a / M_a, P_h / S_h, P_a / S_a
            n = len(st)
            o["volume"] = {"n": n, "proj_pts": r(P_h / n, 2), "actual_pts": r(P_a / n, 2), "line": r(np.mean([x["line"] for x in st]), 2),
                           "proj_min": r(M_h / n, 2), "actual_min": r(M_a / n, 2),
                           "proj_fga": r(a(lambda x: x["proj_FGA"]) / n, 2), "actual_fga": r(a(lambda x: x["act_row"]["fga"]) / n, 2),
                           "proj_3pa": r(a(lambda x: x["proj_3PA"] or 0) / n, 2), "actual_3pa": r(a(lambda x: x["act_row"]["fg3a"]) / n, 2),
                           "proj_fta": r(a(lambda x: x["proj_FTA"] or 0) / n, 2), "actual_fta": r(a(lambda x: x["act_row"]["fta"]) / n, 2),
                           "proj_shots_per_min": r(V_h, 4), "actual_shots_per_min": r(V_a, 4),
                           "proj_pts_per_shot": r(E_h, 4), "actual_pts_per_shot": r(E_a, 4),
                           # exact: log(P_a/P_h) = log(M_a/M_h) + log(V_a/V_h) + log(E_a/E_h)
                           "decomp_log_pct": {"total": r(100 * math.log(P_a / P_h), 2), "minutes": r(100 * math.log(M_a / M_h), 2),
                                              "volume": r(100 * math.log(V_a / V_h), 2), "efficiency": r(100 * math.log(E_a / E_h), 2)}}
        tiers[t] = o
    res["tiers"] = tiers

    # ---------------- team share (all players of the snapshot, not only those with lines)
    share = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0, 0.0, 0.0]))   # tier -> [proj_pts, act_pts, proj_shots, act_shots]
    tot = defaultdict(lambda: [0.0, 0.0, 0])
    seen = set()
    for x in pts_rows:
        gid = x["game_id"]
        if gid in seen or gid not in B:
            continue
        seen.add(gid)
        pr = projections(P, x["sid"])
        b = B[gid]
        teams = defaultdict(list)
        for pid, v in pr.items():
            if "PTS" in v:
                teams[v["_team"]].append(pid)
        for tid, pids in teams.items():
            tp, ta = 0.0, 0.0
            for pid in pids:
                v = pr[pid]; row = b["rows"].get(pid)
                rk, _ = rank_for(pid, gid)
                t = tier_of(rk)
                pp = v["PTS"][0]; ps = (v.get("FGA") or (0, 0))[0] + 0.44 * ((v.get("FTA") or (0, 0))[0] or 0)
                ap = row["pts"] if row and row["played"] else 0.0
                as_ = (row["fga"] + 0.44 * (row["fta"] or 0)) if row and row["played"] else 0.0
                c = share[t][(gid, tid)]
                c[0] += pp; c[1] += ap; c[2] += ps; c[3] += as_
                tp += pp; ta += ap
            tot[(gid, tid)] = [tp, ta, b["team_pts"].get(int(tid))]
    ts = {}
    for t, d in share.items():
        ks = [k for k in d if tot[k][0] > 0 and tot[k][1] > 0]
        if not ks:
            continue
        ps = np.array([d[k][0] / tot[k][0] for k in ks]); as_ = np.array([d[k][1] / tot[k][1] for k in ks])
        ts[t] = {"team_games": len(ks), "proj_share_pts": r(ps.mean(), 4), "actual_share_pts": r(as_.mean(), 4),
                 "proj_pts": r(np.mean([d[k][0] for k in ks]), 2), "actual_pts": r(np.mean([d[k][1] for k in ks]), 2),
                 "proj_shots": r(np.mean([d[k][2] for k in ks]), 2), "actual_shots": r(np.mean([d[k][3] for k in ks]), 2)}
    tg = [v for v in tot.values() if v[2] is not None]
    res["team_share"] = {"by_tier": ts, "team_games": len(tg),
                         "sum_player_proj_minus_actual_team_pts": r(np.mean([v[0] - v[2] for v in tg]), 2) if tg else None,
                         "box_player_sum_equals_team_score": r(np.mean([abs(v[1] - v[2]) < 0.5 for v in tg]), 4) if tg else None}

    # ---------------- top players
    tp = defaultdict(list)
    for x in pts_rows:
        if x["tier"] == "T1" and "act_row" in x:
            tp[x["player_id"]].append(x)
    names = {}
    try:
        names = dict(P.execute("SELECT player_id, full_name FROM players"))
    except sqlite3.Error:
        pass
    top = []
    for pid, l in tp.items():
        if len(l) < 3:
            continue
        e_l = np.array([x["proj"] - x["line"] for x in l]); e_a = np.array([x["proj"] - x["actual"] for x in l])
        m_e = np.array([(x["proj_min"] or 0) - x["act_row"]["min"] for x in l])
        f_e = np.array([(x["proj_FGA"] or 0) - x["act_row"]["fga"] for x in l])
        se = lambda v: r(v.std(ddof=1) / math.sqrt(len(v)), 2)    # noqa: E731
        top.append({"player": names.get(pid, pid), "n": len(l), "proj_minus_line": r(e_l.mean(), 2), "se_line": se(e_l),
                    "proj_minus_actual": r(e_a.mean(), 2), "se_actual": se(e_a), "min_err": r(m_e.mean(), 2), "fga_err": r(f_e.mean(), 2),
                    "pct_over_favoured": r(100 * np.mean([x["p_over"] > x["p_under"] for x in l]), 0),
                    "real_over_rate": r(np.mean([x["actual"] > x["line"] for x in l if x["actual"] != x["line"]]), 2)})
    top.sort(key=lambda z: z["proj_minus_line"])
    res["top_players"] = top
    srcs = defaultdict(lambda: [0, 0, 0.0])
    for b in B.values():
        for row in b["rows"].values():
            if row["played"]:
                c = srcs[row["source"]]
                c[0] += 1; c[1] += row["fta"] is None; c[2] += row["fta"] or 0
    res["box_fta_check"] = {k: {"player_games": v[0], "fta_missing": v[1], "fta_per_player_game": r(v[2] / max(1, v[0] - v[1]), 3)} for k, v in srcs.items()}
    res["top_players_summary"] = {"n_players": len(top), "below_line": sum(1 for z in top if z["proj_minus_line"] < 0),
                                  "below_line_by_more_than_2se": sum(1 for z in top if z["proj_minus_line"] < -2 * (z["se_line"] or 0)),
                                  "below_actual": sum(1 for z in top if z["proj_minus_actual"] < 0),
                                  "below_actual_by_more_than_2se": sum(1 for z in top if z["proj_minus_actual"] < -2 * (z["se_actual"] or 0))}
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    json.dump(res, open(out, "w"), indent=1)
    print(json.dumps({k: v for k, v in res.items() if k != "top_players"}, indent=1))


if __name__ == "__main__":
    main(sys.argv[1])
