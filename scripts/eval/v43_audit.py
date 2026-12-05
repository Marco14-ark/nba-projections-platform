"""V43 accuracy, calibration and coherence audit of the Champion (read-only; research-audit 'v43').

Evidence: ONLY the Champion's frozen pregame snapshots (last snapshot created before tip, published scenario label) of
games that have finished. No backtest rows are mixed in. Truth: player_game_logs and the games table (final score,
periods). A player who did not play counts as 0 (the published distributions include the no-play mass). Only aggregates
are written; no sportsbook prices or lines (model-vs-book evidence is the page's own aggregate, reported separately).

  PROPS   PTS REB AST 3PM PRA PR PA RA FGA FGM 3PA FTA: MAE, bias, 80% interval coverage, randomized PIT (10 bins),
          CRPS, tail frequency (below the 1st / above the 99th percentile of the distribution), calibration of
          P(over the model's own fair line) by band, split by starter/bench and by team-games with a regular OUT;
          worst teams and players for PTS.
  GAMES   home/away points, margin, total: MAE, bias, PIT, 50/80/95% coverage, CRPS; win probability Brier, log loss,
          bands; cover frequency at the model's fair spread / total; extreme margins (|m| >= 20) and overtime frequency
          vs the model's probability; total error split into possessions and points per possession (pace_eff
          diagnostics stored with the snapshot vs box-score possessions FGA + 0.44 FTA - OREB + TOV).
  COHERENCE (projections of the same snapshot): team points mean vs sum of player PTS means; total vs team totals;
          projected rebounds / projected misses vs the real ratio; projected AST / FGM vs the real ratio; projected
          FGA per possession vs the real one; P(home win) vs P(margin > 0) of the stored margin distribution."""
from __future__ import annotations

import json
import os
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts", "eval"))
from a2_followup import main_five  # noqa: E402
from nba_platform.results.three_way import Model, _boot  # noqa: E402

D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")
NOW = datetime.now(timezone.utc)
COLS = {"PTS": ("pts",), "REB": ("reb",), "AST": ("ast",), "3PM": ("fg3m",), "PRA": ("pts", "reb", "ast"), "PR": ("pts", "reb"),
        "PA": ("pts", "ast"), "RA": ("reb", "ast"), "FGA": ("fga",), "FGM": ("fgm",), "3PA": ("fg3a",), "FTA": ("fta",)}
rng = np.random.default_rng(43)


def _r(x, k=3):
    return None if x is None or (isinstance(x, float) and not np.isfinite(x)) else round(float(x), k)


def dist(counts, lo):
    c = np.asarray(counts, float)
    p = c / c.sum()
    return lo, p, np.cumsum(p)


def pit(lo, p, F, y):
    i = int(round(y)) - lo
    below = F[i - 1] if 0 < i <= len(F) else (0.0 if i <= 0 else 1.0)
    at = p[i] if 0 <= i < len(p) else 0.0
    return below + rng.random() * at


def crps(lo, F, y):
    xs = lo + np.arange(len(F))
    ind = (xs >= y).astype(float)
    return float(np.sum((F - ind) ** 2))


def quant(lo, F, q):
    return lo + int(np.searchsorted(F, q))


def summarize(rows, key="err"):
    if not rows:
        return {"n": 0}
    e = np.array([r["err"] for r in rows])
    pits = np.array([r["pit"] for r in rows if r.get("pit") is not None])
    out = {"n": len(rows), "mae": _r(np.abs(e).mean()), "bias": _r(e.mean()),
           "cover80": _r(np.mean([r["in80"] for r in rows if r["in80"] is not None])),
           "crps": _r(np.mean([r["crps"] for r in rows if r.get("crps") is not None])) if any(r.get("crps") is not None for r in rows) else None}
    if len(pits):
        h = np.histogram(pits, bins=10, range=(0, 1))[0] / len(pits)
        out["pit_deciles"] = [_r(x, 3) for x in h]
        out["pit_mean"] = _r(pits.mean())
        out["tail_below_p1"] = _r(np.mean([r["lo1"] for r in rows if r.get("lo1") is not None]))
        out["tail_above_p99"] = _r(np.mean([r["hi99"] for r in rows if r.get("hi99") is not None]))
    return out


def bands(ps, ys, edges=(0, .1, .2, .3, .4, .5, .6, .7, .8, .9, 1.0001)):
    ps, ys = np.asarray(ps, float), np.asarray(ys, float)
    out = []
    for lo, hi in zip(edges, edges[1:]):
        m = (ps >= lo) & (ps < hi)
        if m.any():
            out.append({"band": f"{lo:.1f}-{min(hi, 1):.1f}", "n": int(m.sum()), "mean_p": _r(ps[m].mean()), "observed": _r(ys[m].mean())})
    return out


def brier_ll(ps, ys):
    p = np.clip(np.asarray(ps, float), 1e-4, 1 - 1e-4)
    y = np.asarray(ys, float)
    return {"n": len(y), "brier": _r(np.mean((p - y) ** 2), 4), "logloss": _r(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)), 4),
            "mean_p": _r(p.mean()), "observed": _r(y.mean())}


def main(path):
    P = sqlite3.connect(f"file:{os.path.join(D, 'live', 'prospective.db')}?mode=ro", uri=True)
    M = Model(P)
    games = [dict(zip(("gid", "date", "tip", "home", "away", "hs", "as_", "periods", "status"), r)) for r in P.execute(
        "SELECT game_id, game_date_et, tip_utc, home_team_id, away_team_id, home_score, away_score, periods, status FROM games "
        "WHERE tip_utc < ? AND home_score IS NOT NULL AND away_score IS NOT NULL ORDER BY tip_utc", (NOW.isoformat(),))]
    logs = defaultdict(dict)
    hist = defaultdict(list)
    for r in P.execute("SELECT game_id, player_id, team_id, game_date_et, started, played, minutes, pts, reb, ast, fg3m, fg3a, fga, fgm, fta, oreb, tov "
                       "FROM player_game_logs WHERE game_date_et >= '2026-09-01'"):
        d = dict(zip(("gid", "pid", "tid", "date", "started", "played", "min", "pts", "reb", "ast", "fg3m", "fg3a", "fga", "fgm", "fta", "oreb", "tov"), r))
        logs[d["gid"]][d["pid"]] = d
        if d["played"]:
            hist[d["pid"]].append((d["date"], d["min"] or 0.0))
    names = dict(P.execute("SELECT player_id, full_name FROM players"))
    tri = dict(P.execute("SELECT team_id, tricode FROM teams"))
    props, gm_rows, coh, versions, kinds = defaultdict(list), [], [], Counter(), Counter()
    for g in games:
        gid = g["gid"]
        if gid not in logs:
            continue
        sid = M.snapshot_before(gid, g["tip"])
        if not sid:
            continue
        lab = M.label(sid)
        ver, ctx = P.execute("SELECT model_name || ' ' || model_version, context FROM forecast_snapshots WHERE snapshot_id=?", (sid,)).fetchone()
        versions[ver] += 1
        k_ = P.execute("SELECT publication FROM forecast_publications WHERE snapshot_id=? AND component='PROPS' LIMIT 1", (sid,)).fetchone()
        kinds[k_[0] if k_ else "NONE"] += 1
        ctx = json.loads(ctx)
        # pregame injury flag per team: a player OUT who averaged >= 20 min in his last 10 played games before the date
        inj = {}
        for side, tid in (("home", g["home"]), ("away", g["away"])):
            outs = ((ctx.get(side) or {}).get("out")) or [p for p, s in (((ctx.get("statuses") or {}).get(side)) or {}).items() if s == "OUT"]
            def regular(p):        # played within the 21 days before the game and averaged >= 20 min in those last 10 games
                h_ = [(d, m) for d, m in hist.get(p, []) if d < g["date"]][-10:]
                recent = h_ and (datetime.fromisoformat(g["date"]) - datetime.fromisoformat(h_[-1][0])).days <= 21
                return bool(recent) and np.mean([m for _, m in h_]) >= 20
            inj[tid] = any(regular(p) for p in outs)
        fives = {g["home"]: main_five(ctx, "home") or set(), g["away"]: main_five(ctx, "away") or set()}
        rows = P.execute("SELECT player_id, team_id, market, mean, p10, p90, model_fair_line, p_over_fair FROM prop_forecasts "
                         "WHERE snapshot_id=? AND scenario=?", (sid, lab)).fetchall()
        dists = {(pid, mk): (lo, json.loads(c)) for pid, mk, lo, c in P.execute(
            "SELECT player_id, market, lo, counts FROM prop_distributions WHERE snapshot_id=? AND scenario=?", (sid, lab))}
        team_sum = defaultdict(lambda: defaultdict(float))
        for pid, tid, mk, mean, p10, p90, fair, pov in rows:
            if mk not in COLS:
                continue
            team_sum[tid][mk] += mean or 0.0
            lg = logs[gid].get(pid)
            if lg is None:
                continue
            if lg["played"]:
                vals = [lg[c] for c in COLS[mk]]
                if any(v is None for v in vals):
                    continue
                y = float(sum(vals))
            else:
                y = 0.0
            rec = {"gid": gid, "pid": pid, "tid": tid, "err": (mean or 0) - y, "in80": (p10 <= y <= p90) if p10 is not None and p90 is not None else None,
                   "starter": pid in fives.get(tid, set()), "inj": inj.get(tid, False),
                   "over_fair": (y > fair) if fair is not None else None, "p_over_fair": pov}
            if (pid, mk) in dists:
                lo, c = dists[(pid, mk)]
                lo, p, F = dist(c, lo)
                rec.update({"pit": pit(lo, p, F, y), "crps": crps(lo, F, y), "lo1": y < quant(lo, F, 0.01), "hi99": y > quant(lo, F, 0.99)})
            props[mk].append(rec)
        # ---- game markets
        pl = json.loads((P.execute("SELECT payload FROM game_market_forecasts WHERE snapshot_id=?", (sid,)).fetchone() or ["{}"])[0])
        blk = pl.get(lab) or pl.get("MIX") or (next(iter(pl.values())) if pl else {})
        mk_ = (blk or {}).get("markets") or {}
        if not mk_:
            continue
        gd = {m: (lo, json.loads(c)) for m, lo, c in P.execute("SELECT market, lo, counts FROM game_distributions WHERE snapshot_id=? AND scenario=?", (sid, lab))}
        hs, as_ = float(g["hs"]), float(g["as_"])
        ot = max(0, (g["periods"] or 4) - 4)
        act = {"HOME_PTS": hs, "AWAY_PTS": as_, "MARGIN": hs - as_, "TOTAL": hs + as_}
        proj = {"HOME_PTS": mk_.get("projected_home"), "AWAY_PTS": mk_.get("projected_away"),
                "MARGIN": (mk_.get("margin") or {}).get("mean"), "TOTAL": (mk_.get("total") or {}).get("mean")}
        gr = {"gid": gid, "date": g["date"], "inj": inj.get(g["home"], False) or inj.get(g["away"], False), "ot": ot,
              "p_home": mk_.get("p_home_win"), "home_won": float(hs > as_), "p_ot": mk_.get("p_overtime"),
              "fair_spread": mk_.get("model_fair_spread_home"), "fair_total": mk_.get("model_fair_total")}
        for m, y in act.items():
            r = {"err": (proj[m] or 0) - y}
            if m in gd:
                lo, c = gd[m]
                lo, p, F = dist(c, lo)
                r.update({"pit": pit(lo, p, F, y), "crps": crps(lo, F, y),
                          "in50": quant(lo, F, .25) <= y <= quant(lo, F, .75), "in80": quant(lo, F, .10) <= y <= quant(lo, F, .90),
                          "in95": quant(lo, F, .025) <= y <= quant(lo, F, .975), "lo1": y < quant(lo, F, .01), "hi99": y > quant(lo, F, .99)})
                if m == "MARGIN":
                    xs = lo + np.arange(len(p))
                    gr["p_big_margin"] = float(p[np.abs(xs) >= 20].sum())
                    gr["p_home_from_dist"] = float(p[xs > 0].sum() + 0.5 * p[xs == 0].sum())
            else:
                r["in80"] = None
            gr[m] = r
        gr["big_margin"] = abs(hs - as_) >= 20
        gr["real_margin"], gr["real_total"] = hs - as_, hs + as_
        # pace / efficiency split of the total error
        pe = ((blk or {}).get("sim_meta") or {}).get("pace_eff") or {}
        tm = defaultdict(lambda: Counter())
        for x in logs[gid].values():
            if x["played"]:
                for c in ("fga", "fta", "oreb", "tov", "pts", "fgm", "ast", "reb"):
                    tm[x["tid"]][c] += x[c] or 0
        if len(tm) == 2 and pe.get("poss_mean"):
            poss = np.mean([v["fga"] + 0.44 * v["fta"] - v["oreb"] + v["tov"] for v in tm.values()])
            gr["poss_proj"], gr["poss_real"] = pe["poss_mean"], float(poss)
            gr["ppp_proj"] = (pe["ppp_home_mean"] + pe["ppp_away_mean"]) / 2
            gr["ppp_real"] = (hs + as_) / 2 / poss
        gm_rows.append(gr)
        # ---- coherence of the projections of this snapshot
        if len(team_sum) == 2 and len(tm) == 2:
            th, ta = team_sum[g["home"]], team_sum[g["away"]]
            fga_p = th["FGA"] + ta["FGA"]
            coh.append({"pts_sum_minus_team_home": th["PTS"] - (mk_.get("projected_home") or 0),
                        "pts_sum_minus_team_away": ta["PTS"] - (mk_.get("projected_away") or 0),
                        "total_minus_team_totals": ((mk_.get("total") or {}).get("mean") or 0) - (mk_.get("projected_home") or 0) - (mk_.get("projected_away") or 0),
                        "reb_per_miss_proj": (th["REB"] + ta["REB"]) / (fga_p - th["FGM"] - ta["FGM"]) if th["FGM"] + ta["FGM"] > 1 else None,
                        "reb_per_miss_real": sum(v["reb"] for v in tm.values()) / max(1, sum(v["fga"] - v["fgm"] for v in tm.values())),
                        "ast_per_fgm_proj": (th["AST"] + ta["AST"]) / (th["FGM"] + ta["FGM"]) if th["FGM"] + ta["FGM"] > 1 else None,
                        "ast_per_fgm_real": sum(v["ast"] for v in tm.values()) / max(1, sum(v["fgm"] for v in tm.values())),
                        "fga_per_poss_proj": fga_p / 2 / pe["poss_mean"] if pe.get("poss_mean") else None,
                        "fga_per_poss_real": sum(v["fga"] for v in tm.values()) / 2 / gr["poss_real"] if gr.get("poss_real") else None,
                        "p_home_minus_dist": (mk_.get("p_home_win") or 0) - gr.get("p_home_from_dist", mk_.get("p_home_win") or 0)})
    # ------------------------------------------------------------------ assemble
    out = {"generated_at": NOW.isoformat(timespec="seconds"), "evidence": "PROSPECTIVE frozen pregame snapshots of the Champion only",
           "nba_games": len(gm_rows), "period": [gm_rows[0]["date"], gm_rows[-1]["date"]] if gm_rows else None,
           "model_versions": dict(versions), "publication_kinds": dict(kinds), "props": {}, "games": {}, "coherence": {}}
    for mk, rr in props.items():
        o = {"all": summarize(rr), "starters": summarize([r for r in rr if r["starter"]]), "bench": summarize([r for r in rr if not r["starter"]]),
             "teams_with_regular_out": summarize([r for r in rr if r["inj"]]), "teams_without": summarize([r for r in rr if not r["inj"]])}
        pv = [(r["p_over_fair"], r["over_fair"]) for r in rr if r["p_over_fair"] is not None and r["over_fair"] is not None]
        if pv:
            o["fair_line_over"] = {**brier_ll([a for a, _ in pv], [b for _, b in pv]), "bands": bands([a for a, _ in pv], [b for _, b in pv])}
        dd = defaultdict(list)
        for r in rr:
            dd[r["gid"]].append(r["err"])
        o["bias_ci95_by_game"] = _boot(dd)
        if mk == "PTS":
            bt = defaultdict(list)
            for r in rr:
                bt[r["tid"]].append(abs(r["err"]))
            o["worst_teams_mae"] = sorted([{"team": tri.get(t, t), "n": len(v), "mae": _r(np.mean(v))} for t, v in bt.items() if len(v) >= 30], key=lambda x: -x["mae"])[:6]
            bp = defaultdict(list)
            for r in rr:
                bp[r["pid"]].append(r["err"])
            o["worst_players"] = sorted([{"player": names.get(p, p), "n": len(v), "mae": _r(np.mean(np.abs(v))), "bias": _r(np.mean(v))}
                                         for p, v in bp.items() if len(v) >= 5], key=lambda x: -x["mae"])[:10]
        out["props"][mk] = o
    for m in ("HOME_PTS", "AWAY_PTS", "MARGIN", "TOTAL"):
        rr = [g[m] for g in gm_rows]
        o = summarize(rr)
        for c in ("in50", "in95"):
            v = [r[c] for r in rr if c in r]
            o[c.replace("in", "cover")] = _r(np.mean(v)) if v else None
        dd = {g["gid"]: [g[m]["err"]] for g in gm_rows}
        o["bias_ci95"] = _boot(dd)
        o["with_regular_out"] = summarize([g[m] for g in gm_rows if g["inj"]])
        o["without"] = summarize([g[m] for g in gm_rows if not g["inj"]])
        out["games"][m] = o
    wp = [(g["p_home"], g["home_won"]) for g in gm_rows if g["p_home"] is not None]
    out["games"]["WIN_PROB"] = {**brier_ll([a for a, _ in wp], [b for _, b in wp]), "bands": bands([a for a, _ in wp], [b for _, b in wp], (0, .2, .35, .5, .65, .8, 1.0001)),
                                "base_rate_brier_0.5": 0.25}
    cs = [g for g in gm_rows if g.get("fair_spread") is not None]
    ct = [g for g in gm_rows if g.get("fair_total") is not None and g["real_total"] != g["fair_total"]]
    cs = [g for g in cs if g["real_margin"] + g["fair_spread"] != 0]
    out["games"]["COVER_AT_FAIR_LINES"] = {"note": "a well-centred median gives about 0.5",
                                           "spread_n": len(cs), "home_cover_rate": _r(np.mean([g["real_margin"] + g["fair_spread"] > 0 for g in cs])) if cs else None,
                                           "total_n": len(ct), "over_rate": _r(np.mean([g["real_total"] > g["fair_total"] for g in ct])) if ct else None}
    out["games"]["EXTREMES"] = {"n": len(gm_rows), "big_margin_observed": _r(np.mean([g["big_margin"] for g in gm_rows])),
                                "big_margin_model": _r(np.mean([g.get("p_big_margin", np.nan) for g in gm_rows if "p_big_margin" in g])),
                                "overtime_observed": _r(np.mean([g["ot"] > 0 for g in gm_rows])),
                                "overtime_model": _r(np.mean([g["p_ot"] for g in gm_rows if g["p_ot"] is not None]))}
    pe = [g for g in gm_rows if g.get("poss_real")]
    if pe:
        out["games"]["TOTAL_SPLIT"] = {"n": len(pe), "poss_proj": _r(np.mean([g["poss_proj"] for g in pe])), "poss_real": _r(np.mean([g["poss_real"] for g in pe])),
                                       "ppp_proj": _r(np.mean([g["ppp_proj"] for g in pe]), 4), "ppp_real": _r(np.mean([g["ppp_real"] for g in pe]), 4),
                                       "total_bias_from_pace": _r(np.mean([(g["poss_proj"] - g["poss_real"]) * g["ppp_proj"] * 2 for g in pe])),
                                       "total_bias_from_efficiency": _r(np.mean([(g["ppp_proj"] - g["ppp_real"]) * g["poss_real"] * 2 for g in pe]))}
    if coh:
        out["coherence"] = {k: {"mean": _r(np.mean([c[k] for c in coh if c[k] is not None]), 4),
                                "max_abs": _r(np.max(np.abs([c[k] for c in coh if c[k] is not None])), 4)} for k in coh[0]}
        out["coherence"]["n_games"] = len(coh)
    json.dump(out, open(path, "w"), indent=1, default=str)
    print(json.dumps({k: out[k] for k in ("nba_games", "period", "model_versions", "publication_kinds")}, default=str))


if __name__ == "__main__":
    os.makedirs(os.path.dirname(os.path.abspath(sys.argv[1])), exist_ok=True)
    main(sys.argv[1])
