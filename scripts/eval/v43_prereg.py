"""V43 PRE-REGISTERED experiments D2 and A1 (registered 2026-12-05, before any of their results were computed).
Read-only post-processing of the Champion's FROZEN pregame snapshots. Nothing changes the Champion, a shadow, a snapshot
or what the page publishes; a PASS only makes the change a candidate for a prospective shadow, never a promotion.

  python scripts/eval/v43_prereg.py OUT.json

COMMON RULES
  * Primary evaluation sample: NBA games with game date >= REG_DATE (2026-12-06), i.e. games played after registration.
    Verdict needs >= 30 such NBA games; fewer -> PENDING.
  * Parameters are fitted walk-forward: a game dated d only uses games dated before d (earlier dates, any period).
  * CIs: 95% bootstrap over NBA games (2000 resamples, seed fixed in three_way._boot).
  * Games dated before REG_DATE are also reported, labelled EXPLORATORY (those data were already seen in V43); they
    never decide the verdict.

D2  MARGIN mean and dispersion together
  Transformation of the published margin distribution X (mean mu): Z = s*mu + k*(X - mu).
  s in {0.70, 0.75, ..., 1.10} (shrinks the expected margin toward 0), k in {0.70, 0.75, ..., 1.20} (dispersion).
  (s, k) = the grid pair with the lowest mean margin CRPS on earlier dates (needs >= 40 earlier games, else s = k = 1).
  PASS iff, on the primary sample: margin CRPS difference (D2 - Champion) has CI upper < 0 AND the difference in Brier of
  P(home win) (P = P(Z > 0) + 0.5 P(Z = 0)) has CI upper <= 0. Reported too: coverage 50/95% and blowout rate.

A1  Efficiency vs volume for points
  For each projected player-game: projected volume v = projected FGA + 0.44 * projected FTA; pregame volume u = mean of
  (FGA + 0.44 FTA) over the player's last 15 played games before the date (needs >= 5 games and u >= 3);
  dev = clip(v / u - 1, -0.5, 0.5). Adjusted points = projected PTS * (1 + beta * dev), volume unchanged.
  beta = least-squares slope (no intercept) of (actual PTS - projected PTS) on (projected PTS * dev) over earlier dates,
  shrunk by n / (n + 500); player-games without dev keep the Champion's projection.
  Groups: T1 = u >= 15 (high-volume scorers), ALL = every projected player-game.
  PASS iff, on the primary sample: T1 points MAE difference (A1 - Champion) has CI upper < 0 AND ALL points MAE difference
  has CI upper <= +0.01 AND |ALL points bias| does not grow by more than 0.05."""
from __future__ import annotations

import json
import os
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime, timezone

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from nba_platform.results.three_way import Model, _boot  # noqa: E402

D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")
REG_DATE = "2026-12-06"
MIN_GAMES = 30
S_GRID = np.round(np.arange(0.70, 1.1001, 0.05), 2)
K_GRID = np.round(np.arange(0.70, 1.2001, 0.05), 2)
NOW = datetime.now(timezone.utc)


def _r(x, k=4):
    return None if x is None or not np.isfinite(x) else round(float(x), k)


def crps_discrete(z, p, y):
    o = np.argsort(z)
    z, p = z[o], p[o]
    F = np.cumsum(p)
    edges = np.concatenate([[min(z[0], y) - 1], z, [max(z[-1], y) + 1]])
    Fs = np.concatenate([[0.0], F])
    a, b = edges[:-1], edges[1:]
    w = np.clip(b - a, 0, None)
    below = np.clip(np.minimum(b, y) - a, 0, None)            # part of each segment left of y
    above = w - below
    return float(np.sum(Fs ** 2 * below + (Fs - 1) ** 2 * above))


def games_of(P):
    return [dict(zip(("gid", "date", "tip", "home", "away", "hs", "as_"), r)) for r in P.execute(
        "SELECT game_id, game_date_et, tip_utc, home_team_id, away_team_id, home_score, away_score FROM games "
        "WHERE tip_utc < ? AND home_score IS NOT NULL ORDER BY tip_utc", (NOW.isoformat(),))]


# ------------------------------------------------------------------------------------------------ D2
def d2(P, M, games):
    rows = []
    for g in games:
        sid = M.snapshot_before(g["gid"], g["tip"])
        if not sid:
            continue
        r = P.execute("SELECT lo, counts FROM game_distributions WHERE snapshot_id=? AND scenario=? AND market='MARGIN'",
                      (sid, M.label(sid))).fetchone()
        if not r:
            continue
        c = np.asarray(json.loads(r[1]), float)
        xs, p = r[0] + np.arange(len(c), dtype=float), c / c.sum()
        mu = float((xs * p).sum())
        y = float(g["hs"] - g["as_"])
        grid = {(s, k): crps_discrete(s * mu + k * (xs - mu), p, y) for s in S_GRID for k in K_GRID}
        rows.append({"gid": g["gid"], "date": g["date"], "xs": xs, "p": p, "mu": mu, "y": y, "won": float(y > 0), "grid": grid})

    def evaluate(sample):
        dc, db, cov, big = {}, {}, {"c50": [], "c95": [], "e50": [], "e95": []}, {"c": [], "e": []}
        used = []
        for r in sample:
            tr = [x for x in rows if x["date"] < r["date"]]
            if len(tr) >= 40:
                s, k = min(((s, k) for s in S_GRID for k in K_GRID), key=lambda sk: np.mean([x["grid"][sk] for x in tr]))
            else:
                s, k = 1.0, 1.0
            used.append((float(s), float(k)))
            dc[r["gid"]] = [r["grid"][(s, k)] - r["grid"][(1.0, 1.0)]]
            res = []
            for ss, kk in ((1.0, 1.0), (s, k)):
                z = ss * r["mu"] + kk * (r["xs"] - r["mu"])
                ph = float(r["p"][z > 0].sum() + 0.5 * r["p"][z == 0].sum())
                o = np.argsort(z); F = np.cumsum(r["p"][o]); zz = z[o]
                q = lambda a: zz[min(np.searchsorted(F, a), len(zz) - 1)]  # noqa: E731
                res.append((ph, q(.25) <= r["y"] <= q(.75), q(.025) <= r["y"] <= q(.975), float(r["p"][np.abs(z) >= 20].sum())))
            db[r["gid"]] = [(res[1][0] - r["won"]) ** 2 - (res[0][0] - r["won"]) ** 2]
            cov["c50"].append(res[0][1]); cov["c95"].append(res[0][2]); cov["e50"].append(res[1][1]); cov["e95"].append(res[1][2])
            big["c"].append(res[0][3]); big["e"].append(res[1][3])
        n = len(sample)
        if not n:
            return {"nba_games": 0}
        ci_c, ci_b = _boot(dc), _boot(db)
        return {"nba_games": n, "params_last": used[-1], "crps_diff": _r(np.mean([v[0] for v in dc.values()])), "crps_diff_ci95": ci_c,
                "win_brier_diff": _r(np.mean([v[0] for v in db.values()]), 5), "win_brier_diff_ci95": ci_b,
                "cover50": {"champion": _r(np.mean(cov["c50"]), 3), "d2": _r(np.mean(cov["e50"]), 3)},
                "cover95": {"champion": _r(np.mean(cov["c95"]), 3), "d2": _r(np.mean(cov["e95"]), 3)},
                "blowout_model": {"champion": _r(np.mean(big["c"]), 3), "d2": _r(np.mean(big["e"]), 3)},
                "blowout_observed": _r(np.mean([abs(r["y"]) >= 20 for r in sample]), 3),
                "_pass": n >= MIN_GAMES and ci_c is not None and ci_c[1] < 0 and ci_b is not None and ci_b[1] <= 0}
    prim = evaluate([r for r in rows if r["date"] >= REG_DATE])
    expl = evaluate([r for r in rows if r["date"] < REG_DATE])
    expl.pop("_pass", None)
    ok = prim.pop("_pass", False)
    return {"primary": prim, "exploratory_seen_data": expl,
            "verdict": "PENDING" if prim.get("nba_games", 0) < MIN_GAMES else ("PASS" if ok else "FAIL"),
            "games_needed": max(0, MIN_GAMES - prim.get("nba_games", 0))}


# ------------------------------------------------------------------------------------------------ A1
def a1(P, M, games):
    hist = defaultdict(list)
    for pid, d, fga, fta, pl in P.execute("SELECT player_id, game_date_et, fga, fta, played FROM player_game_logs "
                                          "WHERE game_date_et >= '2026-09-01' ORDER BY game_date_et"):
        if pl and fga is not None and fta is not None:
            hist[pid].append((d, fga + 0.44 * fta))
    rows = []
    for g in games:
        sid = M.snapshot_before(g["gid"], g["tip"])
        if not sid:
            continue
        pr = defaultdict(dict)
        for pid, mk, mean in P.execute("SELECT player_id, market, mean FROM prop_forecasts WHERE snapshot_id=? AND scenario=? "
                                       "AND market IN ('PTS','FGA','FTA')", (sid, M.label(sid))):
            pr[pid][mk] = mean
        act = {pid: (pl, pts) for pid, pl, pts in P.execute("SELECT player_id, played, pts FROM player_game_logs WHERE game_id=?", (g["gid"],))}
        for pid, v in pr.items():
            if "PTS" not in v or pid not in act:
                continue
            pl, pts = act[pid]
            if pl and pts is None:
                continue
            y = float(pts) if pl else 0.0
            h = [x for d, x in hist.get(pid, []) if d < g["date"]][-15:]
            u = float(np.mean(h)) if len(h) >= 5 else None
            dev = None
            if u is not None and u >= 3 and "FGA" in v and "FTA" in v:
                dev = float(np.clip((v["FGA"] + 0.44 * v["FTA"]) / u - 1, -0.5, 0.5))
            rows.append({"gid": g["gid"], "date": g["date"], "proj": v["PTS"] or 0.0, "y": y, "dev": dev, "t1": u is not None and u >= 15})

    def beta_before(d):
        tr = [r for r in rows if r["date"] < d and r["dev"] is not None]
        if not tr:
            return 0.0
        x = np.array([r["proj"] * r["dev"] for r in tr]); e = np.array([r["y"] - r["proj"] for r in tr])
        b = float((x * e).sum() / max((x * x).sum(), 1e-9))
        return b * len(tr) / (len(tr) + 500)

    cache = {}

    def evaluate(sample):
        if not sample:
            return {"nba_games": 0}
        out, ok = {}, True
        for grp, sel in (("T1", lambda r: r["t1"]), ("ALL", lambda r: True)):
            dd, e0, e1 = defaultdict(list), [], []
            for r in sample:
                if not sel(r):
                    continue
                b = cache.setdefault(r["date"], beta_before(r["date"]))
                adj = r["proj"] * (1 + b * r["dev"]) if r["dev"] is not None else r["proj"]
                dd[r["gid"]].append(abs(adj - r["y"]) - abs(r["proj"] - r["y"]))
                e0.append(r["proj"] - r["y"]); e1.append(adj - r["y"])
            ci = _boot(dd)
            out[grp] = {"player_games": len(e0), "mae_champion": _r(np.mean(np.abs(e0)), 3), "mae_a1": _r(np.mean(np.abs(e1)), 3),
                        "mae_diff": _r(np.mean(np.abs(e1)) - np.mean(np.abs(e0))), "mae_diff_ci95": ci,
                        "bias_champion": _r(np.mean(e0), 3), "bias_a1": _r(np.mean(e1), 3)}
            if grp == "T1":
                ok = ok and ci is not None and ci[1] < 0
            else:
                ok = ok and ci is not None and ci[1] <= 0.01 and abs(np.mean(e1)) <= abs(np.mean(e0)) + 0.05
        out["nba_games"] = len({r["gid"] for r in sample})
        out["beta_last"] = _r(cache.get(sample[-1]["date"], 0.0), 4)
        out["_pass"] = out["nba_games"] >= MIN_GAMES and ok
        return out
    prim = evaluate([r for r in rows if r["date"] >= REG_DATE])
    expl = evaluate([r for r in rows if r["date"] < REG_DATE])
    expl.pop("_pass", None)
    ok = prim.pop("_pass", False)
    return {"primary": prim, "exploratory_seen_data": expl,
            "verdict": "PENDING" if prim.get("nba_games", 0) < MIN_GAMES else ("PASS" if ok else "FAIL"),
            "games_needed": max(0, MIN_GAMES - prim.get("nba_games", 0))}


def main(path):
    P = sqlite3.connect(f"file:{os.path.join(D, 'live', 'prospective.db')}?mode=ro", uri=True)
    M = Model(P)
    games = games_of(P)
    res = {"generated_at": NOW.isoformat(timespec="seconds"), "registered": "2026-12-05", "primary_from": REG_DATE,
           "min_games": MIN_GAMES, "rule": __doc__, "D2_margin": d2(P, M, games), "A1_points_efficiency": a1(P, M, games),
           "note": "Nada se promueve automáticamente; un PASS solo habilita proponer un shadow prospectivo."}
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    json.dump(res, open(path, "w"), indent=1, default=str)
    print(json.dumps({k: (v.get("verdict"), v.get("games_needed")) if isinstance(v, dict) and "verdict" in v else None
                      for k, v in res.items() if k in ("D2_margin", "A1_points_efficiency")}))


if __name__ == "__main__":
    main(sys.argv[1])
