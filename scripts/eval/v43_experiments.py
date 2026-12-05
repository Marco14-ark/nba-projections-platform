"""V43 experiments and evidence checks (read-only; research-audit 'v43_exp'). Nothing touches the Champion, a shadow,
a snapshot or the page. Written, with its criteria, BEFORE any of these results were seen.

D  MARGIN_SCALE (calibration of the margin distribution)
   The published margin distribution is rescaled around its own mean by a factor k (x' = mu + k (x - mu)); k is chosen
   walk-forward on EARLIER dates only (grid 0.70..1.20, minimum CRPS), first 7 dates are training only.
   Pre-registered success, test games >= 30: mean CRPS of the margin lower than the Champion with a game-bootstrap 95% CI
   entirely below 0, AND Brier of P(home win) not worse (difference <= +0.002). Otherwise FAIL / INSUFFICIENT.
B  TOTALS evidence (descriptive, no new model): the existing shadows STACK_V13_TOTALS and STACK_V5_PACE against the
   Champion on the SAME games, each with its own last snapshot before tip: total MAE, bias and over rate at the model's
   own fair total. Reported only; their own pre-registered criteria are not changed here.
C  DEPENDENCE check (coherence of joint props): empirical correlation of residuals (actual - projected mean) between the
   two top projected scorers of a team-game, and between the top scorer and his team's points, against the correlation
   implied by the simulator (V43 Monte Carlo audit: about -0.09 and +0.29). Flag MISSPECIFIED if the empirical value is
   outside [model - 0.10, model + 0.10] with its bootstrap CI also outside; otherwise CONSISTENT.
A  (opportunities) is not run here: V41/V42 showed the per-minute rate error dominates and that scaling points with
   volume over-states efficiency; the volume-efficiency relation must be measured first (see the V43 report)."""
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
NOW = datetime.now(timezone.utc)
GRID = np.round(np.arange(0.70, 1.2001, 0.05), 2)
MODEL_CORR = {"teammates_top2": -0.09, "top_scorer_vs_team": 0.29}
rng = np.random.default_rng(431)


def _r(x, k=4):
    return None if x is None or not np.isfinite(x) else round(float(x), k)


def crps_scaled(xs, p, mu, k, y):
    """CRPS of the distribution of mu + k (X - mu) at y (X discrete with support xs, probabilities p)"""
    z = mu + k * (xs - mu)
    order = np.argsort(z)
    z, pp = z[order], p[order]
    F = np.cumsum(pp)
    # integrate (F(t) - 1{t >= y})^2 over t, F piecewise constant between support points
    edges = np.concatenate([[min(z[0], y) - 1], z, [max(z[-1], y) + 1]])
    Fs = np.concatenate([[0.0], F])
    tot = 0.0
    for i in range(len(edges) - 1):
        a, b = edges[i], edges[i + 1]
        if b <= a:
            continue
        f = Fs[i]
        if y <= a:
            tot += (f - 1) ** 2 * (b - a)
        elif y >= b:
            tot += f ** 2 * (b - a)
        else:
            tot += f ** 2 * (y - a) + (f - 1) ** 2 * (b - y)
    return tot


def p_home(xs, p, mu, k):
    z = mu + k * (xs - mu)
    return float(p[z > 0].sum() + 0.5 * p[z == 0].sum())


def load_games(P):
    return [dict(zip(("gid", "date", "tip", "home", "away", "hs", "as_"), r)) for r in P.execute(
        "SELECT game_id, game_date_et, tip_utc, home_team_id, away_team_id, home_score, away_score FROM games "
        "WHERE tip_utc < ? AND home_score IS NOT NULL ORDER BY tip_utc", (NOW.isoformat(),))]


def exp_D(P, M, games):
    rows = []
    for g in games:
        sid = M.snapshot_before(g["gid"], g["tip"])
        if not sid:
            continue
        lab = M.label(sid)
        r = P.execute("SELECT lo, counts FROM game_distributions WHERE snapshot_id=? AND scenario=? AND market='MARGIN'", (sid, lab)).fetchone()
        if not r:
            continue
        c = np.asarray(json.loads(r[1]), float)
        xs, p = r[0] + np.arange(len(c)), c / c.sum()
        mu = float((xs * p).sum())
        y = float(g["hs"] - g["as_"])
        rows.append({"gid": g["gid"], "date": g["date"], "xs": xs, "p": p, "mu": mu, "y": y, "won": float(y > 0),
                     "crps": {float(k): crps_scaled(xs, p, mu, k, y) for k in GRID}})
    dates = sorted({r["date"] for r in rows})
    test = []
    ks = {}
    for d in dates[7:]:
        tr = [r for r in rows if r["date"] < d]
        k = min(GRID, key=lambda kk: np.mean([r["crps"][float(kk)] for r in tr]))
        ks[d] = float(k)
        for r in rows:
            if r["date"] == d:
                test.append((r, float(k)))
    if not test:
        return {"status": "INSUFFICIENT", "test_games": 0}
    dc = {r["gid"]: [r["crps"][k] - r["crps"][1.0]] for r, k in test}
    db = {}
    for r, k in test:
        p0, p1 = p_home(r["xs"], r["p"], r["mu"], 1.0), p_home(r["xs"], r["p"], r["mu"], k)
        db[r["gid"]] = [(p1 - r["won"]) ** 2 - (p0 - r["won"]) ** 2]
    ci = _boot(dc)
    bdiff = float(np.mean([v[0] for v in db.values()]))
    n = len(test)
    ok = n >= 30 and ci is not None and ci[1] < 0 and bdiff <= 0.002
    cov = {}
    for lab_, kfun in (("champion", lambda r, k: 1.0), ("experiment", lambda r, k: k)):
        inside = []
        for r, k in test:
            kk = kfun(r, k)
            z = r["mu"] + kk * (r["xs"] - r["mu"])
            o = np.argsort(z)
            F = np.cumsum(r["p"][o])
            lo, hi = z[o][np.searchsorted(F, 0.25)], z[o][np.searchsorted(F, 0.75)]
            lo9, hi9 = z[o][np.searchsorted(F, 0.025)], z[o][np.searchsorted(F, 0.975)]
            inside.append((lo <= r["y"] <= hi, lo9 <= r["y"] <= hi9))
        cov[lab_] = {"cover50": _r(np.mean([a for a, _ in inside]), 3), "cover95": _r(np.mean([b for _, b in inside]), 3)}
    return {"test_games": n, "k_by_date_last": ks[dates[-1]] if ks else None, "k_values_used": sorted(set(ks.values())),
            "crps_champion": _r(np.mean([r["crps"][1.0] for r, _ in test])), "crps_experiment": _r(np.mean([r["crps"][k] for r, k in test])),
            "crps_diff": _r(np.mean([v[0] for v in dc.values()])), "crps_diff_ci95": ci, "win_brier_diff": _r(bdiff, 5),
            "coverage": cov, "verdict": "INSUFFICIENT" if n < 30 else ("PASS" if ok else "FAIL")}


def exp_B(P, M, games):
    out = {}
    for name in ("STACK_V13_TOTALS", "STACK_V5_PACE"):
        p = os.path.join(D, "live", f"shadow_{name}.db")
        if not os.path.exists(p):
            out[name] = {"status": "NO_DB"}
            continue
        S = Model(sqlite3.connect(f"file:{p}?mode=ro", uri=True))
        rows = []
        for g in games:
            sc, ss = M.snapshot_before(g["gid"], g["tip"]), S.snapshot_before(g["gid"], g["tip"])
            if not (sc and ss):
                continue
            vals = []
            for m_, sid in ((M, sc), (S, ss)):
                pl = json.loads((m_.c.execute("SELECT payload FROM game_market_forecasts WHERE snapshot_id=?", (sid,)).fetchone() or ["{}"])[0])
                lab = m_.label(sid)
                blk = (pl.get(lab) or pl.get("MIX") or (next(iter(pl.values())) if pl else {})).get("markets") or {}
                vals.append(((blk.get("total") or {}).get("mean"), blk.get("model_fair_total")))
            if any(v[0] is None for v in vals):
                continue
            y = float(g["hs"] + g["as_"])
            rows.append({"gid": g["gid"], "y": y, "c": vals[0], "s": vals[1]})
        if not rows:
            out[name] = {"games": 0}
            continue
        dd = {r["gid"]: [abs(r["s"][0] - r["y"]) - abs(r["c"][0] - r["y"])] for r in rows}
        out[name] = {"games": len(rows), "champion_mae": _r(np.mean([abs(r["c"][0] - r["y"]) for r in rows]), 2),
                     "shadow_mae": _r(np.mean([abs(r["s"][0] - r["y"]) for r in rows]), 2),
                     "mae_diff_ci95": _boot(dd),
                     "champion_bias": _r(np.mean([r["c"][0] - r["y"] for r in rows]), 2), "shadow_bias": _r(np.mean([r["s"][0] - r["y"] for r in rows]), 2),
                     "champion_over_rate_at_own_fair": _r(np.mean([r["y"] > r["c"][1] for r in rows if r["c"][1] is not None]), 3),
                     "shadow_over_rate_at_own_fair": _r(np.mean([r["y"] > r["s"][1] for r in rows if r["s"][1] is not None]), 3)}
    return out


def exp_C(P, M, games):
    pairs, team = [], []
    for g in games:
        sid = M.snapshot_before(g["gid"], g["tip"])
        if not sid:
            continue
        lab = M.label(sid)
        proj = defaultdict(list)
        for pid, tid, mean in P.execute("SELECT player_id, team_id, mean FROM prop_forecasts WHERE snapshot_id=? AND scenario=? AND market='PTS'", (sid, lab)):
            proj[tid].append((mean or 0.0, pid))
        act = {pid: (pl, pts) for pid, pl, pts in P.execute("SELECT player_id, played, pts FROM player_game_logs WHERE game_id=?", (g["gid"],))}
        pl_ = json.loads((P.execute("SELECT payload FROM game_market_forecasts WHERE snapshot_id=?", (sid,)).fetchone() or ["{}"])[0])
        blk = (pl_.get(lab) or (next(iter(pl_.values())) if pl_ else {})).get("markets") or {}
        for tid, real_team, proj_team in ((g["home"], g["hs"], blk.get("projected_home")), (g["away"], g["as_"], blk.get("projected_away"))):
            top = sorted(proj[tid], reverse=True)[:2]
            if len(top) < 2 or any(p not in act or not act[p][0] or act[p][1] is None for _, p in top):
                continue
            r1, r2 = act[top[0][1]][1] - top[0][0], act[top[1][1]][1] - top[1][0]
            pairs.append((g["gid"], r1, r2))
            if proj_team is not None:
                team.append((g["gid"], r1, real_team - proj_team))

    def corr_ci(rows):
        a = np.array([[x, y] for _, x, y in rows], float)
        if len(a) < 30:
            return None, None
        c = float(np.corrcoef(a[:, 0], a[:, 1])[0, 1])
        bs = []
        for _ in range(2000):
            i = rng.integers(0, len(a), len(a))
            bs.append(np.corrcoef(a[i, 0], a[i, 1])[0, 1])
        return c, [float(np.percentile(bs, 2.5)), float(np.percentile(bs, 97.5))]
    out = {}
    for key, rows in (("teammates_top2", pairs), ("top_scorer_vs_team", team)):
        c, ci = corr_ci(rows)
        m = MODEL_CORR[key]
        verdict = None if c is None else ("MISSPECIFIED" if (abs(c - m) > 0.10 and ci and (ci[1] < m - 0.10 or ci[0] > m + 0.10)) else "CONSISTENT")
        out[key] = {"n": len(rows), "empirical": _r(c, 3), "ci95": [_r(x, 3) for x in ci] if ci else None, "model": m, "verdict": verdict}
    return out


def main(path):
    P = sqlite3.connect(f"file:{os.path.join(D, 'live', 'prospective.db')}?mode=ro", uri=True)
    M = Model(P)
    games = load_games(P)
    res = {"generated_at": NOW.isoformat(timespec="seconds"), "rule": __doc__,
           "D_margin_scale": exp_D(P, M, games), "B_totals_shadows": exp_B(P, M, games), "C_dependence": exp_C(P, M, games)}
    json.dump(res, open(path, "w"), indent=1, default=str)
    print(json.dumps({k: v for k, v in res.items() if k != "rule"}, indent=1, default=str)[:5000])


if __name__ == "__main__":
    os.makedirs(os.path.dirname(os.path.abspath(sys.argv[1])), exist_ok=True)
    main(sys.argv[1])
