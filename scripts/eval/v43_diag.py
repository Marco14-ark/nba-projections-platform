"""V43 independent diagnostic of the pre-registered experiments D2 and A1 (read-only; published as v43_diag.json).

It NEVER decides anything: the verdicts come only from scripts/eval/v43_prereg.py, whose criteria are not changed and
whose output is copied here unchanged. This file recomputes the same walk-forward fits (same grids, same rules, checked
against v43_prereg) to describe, separately:
  * PROJECTION  (means): MAE and bias.
  * PROBABILITY (distributions): CRPS, PIT, coverage, Brier / log loss and calibration bands.
An improvement of one is not an improvement of the other.

D2  margin CRPS / PIT / coverage / blowout rate; moneyline Brier, log loss, bands. D2 does not move the total, so the
    total is reported for the Champion only. Team totals: D2 implies home = (T + Z) / 2, away = (T - Z) / 2; the stored
    distributions are marginals, so only the implied MEANS can be evaluated (the team-total distribution under D2 would
    need the joint (T, M) draws) - stated in the output.
A1  PTS MAE / bias, PTS CRPS (the stored PTS distribution with its values scaled by 1 + beta*dev), Over/Under at the
    Champion's own fair line (x.5, no pushes): Brier, log loss, bands. Book lines are not used here (licensed; the page
    evaluates them with its own aggregates). A1 changes PTS only: PRA, PR, PA and team points would no longer add up,
    which is why A1 can never be published as a post-processing; only a shadow inside the simulator could.
Both: primary sample (games from 2026-12-06) and exploratory sample (earlier, already seen) shown separately, NBA games,
game-bootstrap CIs, differences vs the Champion, and data-quality counts (what was skipped and why).
OPERATIONS: for games from 2026-12-06, lead of the Champion's and the priority shadows' last pregame snapshot and of the
last pregame evaluation (job_runs) - checks that the T-10 fast path freezes before tip."""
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
import v43_prereg as PR  # noqa: E402
from nba_platform.results.three_way import Model, _boot  # noqa: E402

D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")
NOW = datetime.now(timezone.utc)
rng = np.random.default_rng(4343)
FIRST = "0000"
PRIORITY = ("STACK_V16_A2_STARTERS", "STACK_V11_STARTERS", "STACK_V14_USAGE", "STACK_V15_EST_RATES")


def _r(x, k=4):
    return None if x is None or not np.isfinite(x) else round(float(x), k)


def bl(ps, ys):
    p = np.clip(np.asarray(ps, float), 1e-4, 1 - 1e-4)
    y = np.asarray(ys, float)
    return {"brier": _r(np.mean((p - y) ** 2)), "logloss": _r(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p))),
            "mean_p": _r(p.mean(), 3), "observed": _r(y.mean(), 3)}


def bands(ps, ys, edges=(0, .2, .35, .5, .65, .8, 1.0001)):
    ps, ys = np.asarray(ps, float), np.asarray(ys, float)
    return [{"band": f"{a:.2f}-{min(b, 1):.2f}", "n": int(m.sum()), "mean_p": _r(ps[m].mean(), 3), "observed": _r(ys[m].mean(), 3)}
            for a, b in zip(edges, edges[1:]) for m in [(ps >= a) & (ps < b)] if m.any()]


def pit_of(z, p, y):
    o = np.argsort(z); z, p = z[o], p[o]
    below = p[z < y].sum(); at = p[z == y].sum()
    return float(below + rng.random() * at)


def qcover(z, p, y, lo, hi):
    o = np.argsort(z); z, p = z[o], p[o]
    F = np.cumsum(p)
    q = lambda a: z[min(np.searchsorted(F, a), len(z) - 1)]  # noqa: E731
    return q(lo) <= y <= q(hi)


def paired(per_game):
    v = [x for xs in per_game.values() for x in xs]
    return {"diff": _r(np.mean(v)) if v else None, "ci95": _boot(per_game)}


# ------------------------------------------------------------------------------------------------ D2
def d2(P, M, games, dq):
    rows = []
    for g in games:
        sid = M.snapshot_before(g["gid"], g["tip"])
        if not sid:
            if g["date"] >= FIRST:
                dq["D2:no_pregame_snapshot"] += 1
            continue
        lab = M.label(sid)
        gd = {m: (lo, json.loads(c)) for m, lo, c in P.execute(
            "SELECT market, lo, counts FROM game_distributions WHERE snapshot_id=? AND scenario=?", (sid, lab))}
        if "MARGIN" not in gd:
            dq["D2:no_margin_distribution"] += 1
            continue
        pub = P.execute("SELECT publication FROM forecast_publications WHERE snapshot_id=? AND component='PROPS' LIMIT 1", (sid,)).fetchone()
        if pub and pub[0] == "CONDITIONAL":
            dq["D2:conditional_publication_(label_may_not_match_reality)"] += 1
        lo, c = gd["MARGIN"]
        c = np.asarray(c, float)
        xs, p = lo + np.arange(len(c), dtype=float), c / c.sum()
        mu = float((xs * p).sum())
        hs, as_ = float(g["hs"]), float(g["as_"])
        y = hs - as_
        tot = None
        if "TOTAL" in gd:
            lt, ct = gd["TOTAL"]
            ct = np.asarray(ct, float)
            xt, pt = lt + np.arange(len(ct), dtype=float), ct / ct.sum()
            tot = {"mean": float((xt * pt).sum()), "crps": PR.crps_discrete(xt, pt, hs + as_), "pit": pit_of(xt, pt, hs + as_),
                   "c80": qcover(xt, pt, hs + as_, .1, .9)}
        else:
            dq["D2:no_total_distribution"] += 1
        tt = {}
        for m, yy in (("HOME_PTS", hs), ("AWAY_PTS", as_)):
            if m in gd:
                l_, c_ = gd[m]
                c_ = np.asarray(c_, float)
                x_, p_ = l_ + np.arange(len(c_), dtype=float), c_ / c_.sum()
                tt[m] = {"mean": float((x_ * p_).sum()), "crps": PR.crps_discrete(x_, p_, yy), "c80": qcover(x_, p_, yy, .1, .9), "y": yy}
        grid = {(s, k): PR.crps_discrete(s * mu + k * (xs - mu), p, y) for s in PR.S_GRID for k in PR.K_GRID}
        rows.append({"gid": g["gid"], "date": g["date"], "xs": xs, "p": p, "mu": mu, "y": y, "won": float(y > 0), "grid": grid,
                     "tot": tot, "tt": tt, "T": hs + as_})

    def evaluate(sample):
        if not sample:
            return {"nba_games": 0}
        acc = defaultdict(list)
        dcrps, dbr, dll, dtt = defaultdict(list), defaultdict(list), defaultdict(list), defaultdict(list)
        for r in sample:
            tr = [x for x in rows if x["date"] < r["date"]]
            if len(tr) >= 40:
                s, k = min(((s, k) for s in PR.S_GRID for k in PR.K_GRID), key=lambda sk: np.mean([x["grid"][sk] for x in tr]))
            else:
                s, k = 1.0, 1.0
            acc["params"].append((float(s), float(k)))
            for tag, ss, kk in (("c", 1.0, 1.0), ("e", s, k)):
                z = ss * r["mu"] + kk * (r["xs"] - r["mu"])
                ph = float(r["p"][z > 0].sum() + 0.5 * r["p"][z == 0].sum())
                acc[f"{tag}_p"].append(ph); acc[f"{tag}_crps"].append(r["grid"][(ss, kk)])
                acc[f"{tag}_pit"].append(pit_of(z, r["p"], r["y"]))
                acc[f"{tag}_c50"].append(qcover(z, r["p"], r["y"], .25, .75)); acc[f"{tag}_c80"].append(qcover(z, r["p"], r["y"], .1, .9))
                acc[f"{tag}_c95"].append(qcover(z, r["p"], r["y"], .025, .975)); acc[f"{tag}_big"].append(float(r["p"][np.abs(z) >= 20].sum()))
                acc[f"{tag}_mean"].append(ss * r["mu"])
            acc["won"].append(r["won"]); acc["y"].append(r["y"])
            dcrps[r["gid"]].append(r["grid"][(s, k)] - r["grid"][(1.0, 1.0)])
            pc, pe = np.clip([acc["c_p"][-1], acc["e_p"][-1]], 1e-4, 1 - 1e-4)
            dbr[r["gid"]].append((pe - r["won"]) ** 2 - (pc - r["won"]) ** 2)
            dll[r["gid"]].append(-(r["won"] * np.log(pe) + (1 - r["won"]) * np.log(1 - pe)) + (r["won"] * np.log(pc) + (1 - r["won"]) * np.log(1 - pc)))
            if r["tt"].get("HOME_PTS") and r["tot"]:
                for m, sg in (("HOME_PTS", 1), ("AWAY_PTS", -1)):
                    c_mean = r["tt"][m]["mean"]
                    e_mean = (r["tot"]["mean"] + sg * s * r["mu"]) / 2
                    yy = r["tt"][m]["y"]
                    acc[f"tt_c_err"].append(c_mean - yy); acc[f"tt_e_err"].append(e_mean - yy)
                    dtt[r["gid"]].append(abs(e_mean - yy) - abs(c_mean - yy))
        n = len(sample)
        pit = lambda v: [_r(x, 3) for x in np.histogram(v, bins=5, range=(0, 1))[0] / len(v)]  # noqa: E731
        margin = {"projection_mean": {"champion": {"mae": _r(np.mean(np.abs(np.array(acc["c_mean"]) - acc["y"])), 2),
                                                   "bias": _r(np.mean(np.array(acc["c_mean"]) - acc["y"]), 2)},
                                      "d2": {"mae": _r(np.mean(np.abs(np.array(acc["e_mean"]) - acc["y"])), 2),
                                             "bias": _r(np.mean(np.array(acc["e_mean"]) - acc["y"]), 2)}},
                  "probability": {"crps": {"champion": _r(np.mean(acc["c_crps"]), 3), "d2": _r(np.mean(acc["e_crps"]), 3), **paired(dcrps)},
                                  "pit_quintiles": {"champion": pit(acc["c_pit"]), "d2": pit(acc["e_pit"])},
                                  "coverage_50_80_95": {"champion": [_r(np.mean(acc[f"c_c{x}"]), 3) for x in (50, 80, 95)],
                                                        "d2": [_r(np.mean(acc[f"e_c{x}"]), 3) for x in (50, 80, 95)]},
                                  "p_abs_margin_ge_20": {"champion": _r(np.mean(acc["c_big"]), 3), "d2": _r(np.mean(acc["e_big"]), 3),
                                                         "observed": _r(np.mean(np.abs(acc["y"]) >= 20), 3)}}}
        ml = {"champion": {**bl(acc["c_p"], acc["won"]), "bands": bands(acc["c_p"], acc["won"])},
              "d2": {**bl(acc["e_p"], acc["won"]), "bands": bands(acc["e_p"], acc["won"])},
              "brier_diff": paired(dbr), "logloss_diff": paired(dll)}
        tots = [r["tot"] for r in sample if r["tot"]]
        total = {"note": "D2 no modifica el total: mismas cifras para Champion y D2", "n": len(tots),
                 "mae": _r(np.mean([abs(t["mean"] - r["T"]) for r, t in ((r, r["tot"]) for r in sample if r["tot"])]), 2),
                 "bias": _r(np.mean([t["mean"] - r["T"] for r, t in ((r, r["tot"]) for r in sample if r["tot"])]), 2),
                 "crps": _r(np.mean([t["crps"] for t in tots]), 3), "cover80": _r(np.mean([t["c80"] for t in tots]), 3),
                 "pit_quintiles": pit([t["pit"] for t in tots]) if tots else None}
        team_totals = {"note": "con D2 solo se pueden evaluar las MEDIAS implícitas (home = (T + Z)/2); la distribución exigiría las simulaciones conjuntas",
                       "n_team_games": len(acc["tt_c_err"]),
                       "champion": {"mae": _r(np.mean(np.abs(acc["tt_c_err"])), 2), "bias": _r(np.mean(acc["tt_c_err"]), 2),
                                    "crps": _r(np.mean([r["tt"][m]["crps"] for r in sample for m in r["tt"]]), 3),
                                    "cover80": _r(np.mean([r["tt"][m]["c80"] for r in sample for m in r["tt"]]), 3)},
                       "d2_implied_means": {"mae": _r(np.mean(np.abs(acc["tt_e_err"])), 2), "bias": _r(np.mean(acc["tt_e_err"]), 2), **paired(dtt)}}
        return {"nba_games": n, "params_last": acc["params"][-1], "params_used": sorted(set(acc["params"])), "margin": margin,
                "moneyline": ml, "total": total, "team_totals": team_totals}
    return {"primary": evaluate([r for r in rows if r["date"] >= PR.REG_DATE]),
            "exploratory_seen_data": evaluate([r for r in rows if r["date"] < PR.REG_DATE])}


# ------------------------------------------------------------------------------------------------ A1
def a1(P, M, games, dq):
    hist = defaultdict(list)
    for pid, d, fga, fta, pl in P.execute("SELECT player_id, game_date_et, fga, fta, played FROM player_game_logs "
                                          "WHERE game_date_et >= '2026-09-01' ORDER BY game_date_et"):
        if pl and fga is not None and fta is not None:
            hist[pid].append((d, fga + 0.44 * fta))
    rows = []
    for g in games:
        sid = M.snapshot_before(g["gid"], g["tip"])
        if not sid:
            if g["date"] >= FIRST:
                dq["A1:no_pregame_snapshot"] += 1
            continue
        lab = M.label(sid)
        pr = defaultdict(dict)
        for pid, mk, mean, fair in P.execute("SELECT player_id, market, mean, model_fair_line FROM prop_forecasts WHERE snapshot_id=? AND scenario=? "
                                             "AND market IN ('PTS','FGA','FTA')", (sid, lab)):
            pr[pid][mk] = mean
            if mk == "PTS":
                pr[pid]["fair"] = fair
        dist = {pid: (lo, json.loads(c)) for pid, lo, c in P.execute(
            "SELECT player_id, lo, counts FROM prop_distributions WHERE snapshot_id=? AND scenario=? AND market='PTS'", (sid, lab))}
        act = {pid: (pl, pts) for pid, pl, pts in P.execute("SELECT player_id, played, pts FROM player_game_logs WHERE game_id=?", (g["gid"],))}
        if not act:
            dq["A1:game_without_player_logs"] += 1
            continue
        for pid, v in pr.items():
            if "PTS" not in v:
                continue
            if pid not in act:
                dq["A1:projected_player_not_in_box"] += 1
                continue
            pl, pts = act[pid]
            if pl and pts is None:
                dq["A1:played_but_points_missing"] += 1
                continue
            y = float(pts) if pl else 0.0
            h = [x for d, x in hist.get(pid, []) if d < g["date"]][-15:]
            u = float(np.mean(h)) if len(h) >= 5 else None
            dev = None
            if u is None:
                dq["A1:fewer_than_5_prior_games_(kept_as_champion)"] += 1
            elif u < 3:
                dq["A1:prior_volume_below_3_(kept_as_champion)"] += 1
            elif "FGA" not in v or "FTA" not in v:
                dq["A1:no_projected_FGA_or_FTA_(kept_as_champion)"] += 1
            else:
                dev = float(np.clip((v["FGA"] + 0.44 * v["FTA"]) / u - 1, -0.5, 0.5))
            if pid not in dist:
                dq["A1:no_PTS_distribution_(no_CRPS)"] += 1
            rows.append({"gid": g["gid"], "date": g["date"], "proj": v["PTS"] or 0.0, "y": y, "dev": dev, "t1": u is not None and u >= 15,
                         "fair": v.get("fair"), "dist": dist.get(pid)})

    cache = {}

    def beta_before(d):
        if d not in cache:
            tr = [r for r in rows if r["date"] < d and r["dev"] is not None]
            if not tr:
                cache[d] = 0.0
            else:
                x = np.array([r["proj"] * r["dev"] for r in tr]); e = np.array([r["y"] - r["proj"] for r in tr])
                b = float((x * e).sum() / max((x * x).sum(), 1e-9))
                cache[d] = b * len(tr) / (len(tr) + 500)
        return cache[d]

    def evaluate(sample):
        if not sample:
            return {"nba_games": 0}
        out = {"nba_games": len({r["gid"] for r in sample}), "beta_last": _r(beta_before(sample[-1]["date"]))}
        for grp, sel in (("T1", lambda r: r["t1"]), ("ALL", lambda r: True)):
            rr = [r for r in sample if sel(r)]
            if not rr:
                out[grp] = {"player_games": 0}
                continue
            e0, e1, dm = [], [], defaultdict(list)
            c0, c1, dc = [], [], defaultdict(list)
            p0, p1, yo, db = [], [], [], defaultdict(list)
            for r in rr:
                f = 1 + beta_before(r["date"]) * r["dev"] if r["dev"] is not None else 1.0
                adj = r["proj"] * f
                e0.append(r["proj"] - r["y"]); e1.append(adj - r["y"])
                dm[r["gid"]].append(abs(adj - r["y"]) - abs(r["proj"] - r["y"]))
                if r["dist"]:
                    lo, cnt = r["dist"]
                    cnt = np.asarray(cnt, float)
                    xs, p = lo + np.arange(len(cnt), dtype=float), cnt / cnt.sum()
                    a, b = PR.crps_discrete(xs, p, r["y"]), PR.crps_discrete(xs * f, p, r["y"])
                    c0.append(a); c1.append(b); dc[r["gid"]].append(b - a)
                    if r["fair"] is not None:
                        q0, q1 = float(p[xs > r["fair"]].sum()), float(p[xs * f > r["fair"]].sum())
                        o = float(r["y"] > r["fair"])
                        p0.append(q0); p1.append(q1); yo.append(o)
                        cl = lambda q: np.clip(q, 1e-4, 1 - 1e-4)  # noqa: E731
                        db[r["gid"]].append((cl(q1) - o) ** 2 - (cl(q0) - o) ** 2)
            out[grp] = {"player_games": len(rr),
                        "projection_mean": {"champion": {"mae": _r(np.mean(np.abs(e0)), 3), "bias": _r(np.mean(e0), 3)},
                                            "a1": {"mae": _r(np.mean(np.abs(e1)), 3), "bias": _r(np.mean(e1), 3)}, "mae_diff": paired(dm)},
                        "probability": {"crps": {"n": len(c0), "champion": _r(np.mean(c0), 3) if c0 else None, "a1": _r(np.mean(c1), 3) if c1 else None, **paired(dc)},
                                        "over_at_champion_fair_line": {"n": len(yo), "champion": {**bl(p0, yo), "bands": bands(p0, yo, (0, .1, .2, .3, .4, .5, .6, 1.0001))} if yo else None,
                                                                       "a1": {**bl(p1, yo), "bands": bands(p1, yo, (0, .1, .2, .3, .4, .5, .6, 1.0001))} if yo else None,
                                                                       "brier_diff": paired(db)}}}
        return out
    return {"primary": evaluate([r for r in rows if r["date"] >= PR.REG_DATE]),
            "exploratory_seen_data": evaluate([r for r in rows if r["date"] < PR.REG_DATE]),
            "coherence_note": "A1 cambia solo PTS: PRA, PR, PA y los puntos del equipo dejarían de sumar. No se publica como ajuste posterior."}


# ------------------------------------------------------------------------------------------------ operations
def operations(P, M, games):
    shadows = {n: Model(sqlite3.connect(f"file:{p}?mode=ro", uri=True)) for n in PRIORITY
               for p in [os.path.join(D, "live", f"shadow_{n}.db")] if os.path.exists(p)}
    out = []
    for g in [x for x in P.execute("SELECT game_id, tip_utc FROM games WHERE game_date_et >= ? AND tip_utc < ? ORDER BY tip_utc",
                                   (PR.REG_DATE, NOW.isoformat()))]:
        gid, tip = g
        tipd = datetime.fromisoformat(tip.replace("Z", "+00:00"))
        lead = lambda t: _r((tipd - datetime.fromisoformat(t.replace("Z", "+00:00"))).total_seconds() / 60, 1) if t else None  # noqa: E731

        def last_created(m):
            s = m.snaps.get(gid) or []
            b = [ca for ca, _, _ in s if ca < tip]
            return b[-1] if b else None
        chk = P.execute("SELECT MAX(started_at) FROM job_runs WHERE job=? AND started_at < ? AND status IN ('OK','SKIPPED')", (f"refresh:{gid}", tip)).fetchone()[0]
        wins = sorted({r[0].split(":")[1] for r in P.execute("SELECT job_id FROM job_runs WHERE job=? AND started_at < ?", (f"refresh:{gid}", tip))})
        out.append({"game_id": gid, "tip_utc": tip, "champion_last_snapshot_lead_min": lead(last_created(M)),
                    "last_evaluation_lead_min": lead(chk), "windows": wins,
                    **{f"{n}_last_snapshot_lead_min": lead(last_created(m)) for n, m in shadows.items()}})
    return {"games": len(out), "rows": out[-40:],
            "games_with_15M_window": sum(1 for r in out if "15M" in r["windows"]),
            "games_last_evaluation_within_15_min": sum(1 for r in out if (r["last_evaluation_lead_min"] or 999) <= 15)}


def main(path):
    P = sqlite3.connect(f"file:{os.path.join(D, 'live', 'prospective.db')}?mode=ro", uri=True)
    M = Model(P)
    global FIRST
    FIRST = min((s[0][0] for s in M.snaps.values() if s), default="9")[:10]
    games = PR.games_of(P)                       # exactly the games v43_prereg uses
    dq = Counter()
    res = {"generated_at": NOW.isoformat(timespec="seconds"), "primary_from": PR.REG_DATE, "min_games": PR.MIN_GAMES,
           "note": ("Diagnóstico descriptivo: no decide nada. Los veredictos son los de v43_prereg (copiados abajo sin cambios). "
                    "Proyección (medias) y probabilidades (distribuciones) se informan por separado."),
           "D2": d2(P, M, games, dq), "A1": a1(P, M, games, dq), "data_quality": dict(dq), "operations": operations(P, M, games)}
    # verdicts: read v43_prereg.json when it was just produced in the same step (argv[2]); otherwise compute them
    if len(sys.argv) > 2 and os.path.exists(sys.argv[2]):
        _j = json.load(open(sys.argv[2]))
        pre = _j["D2_margin"], _j["A1_points_efficiency"]
    else:
        pre = PR.d2(P, M, games), PR.a1(P, M, games)
    res["verdicts_from_prereg"] = {"D2": {k: pre[0][k] for k in ("verdict", "games_needed")}, "A1": {k: pre[1][k] for k in ("verdict", "games_needed")}}
    # consistency: the diagnostic's own fits must reproduce v43_prereg's headline numbers
    c = []
    for smp in ("primary", "exploratory_seen_data"):
        a = (pre[0][smp] or {}).get("crps_diff")
        b = ((res["D2"][smp].get("margin") or {}).get("probability") or {}).get("crps", {}).get("diff")
        c.append(a is None and b is None or (a is not None and b is not None and abs(a - b) < 1e-3))
        a = ((pre[1][smp] or {}).get("T1") or {}).get("mae_diff")
        b = (((res["A1"][smp].get("T1") or {}).get("projection_mean") or {}).get("mae_diff") or {}).get("diff")
        c.append(a is None and b is None or (a is not None and b is not None and abs(a - b) < 1e-3))
    res["consistent_with_prereg"] = all(c)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    json.dump(res, open(path, "w"), indent=1, default=str)
    print(json.dumps({"consistent_with_prereg": res["consistent_with_prereg"], "verdicts": res["verdicts_from_prereg"],
                      "primary_games": [res["D2"]["primary"].get("nba_games"), res["A1"]["primary"].get("nba_games")],
                      "data_quality": res["data_quality"], "ops_games": res["operations"]["games"]}))


if __name__ == "__main__":
    main(sys.argv[1])
