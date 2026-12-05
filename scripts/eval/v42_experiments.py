"""V42 isolated minutes experiments (read-only; research-audit 'v42_exp'). Nothing here touches the Champion, a shadow, a
snapshot or a publication: each experiment is a post-processing of the Champion's FROZEN last pregame snapshot.

Validation: walk-forward by date. A test date d is predicted with corrections fitted ONLY on rows whose game date is
before d (their realized minutes are past data at d); the first 7 dates are training only. Inputs of the prediction
are pregame: the frozen snapshot (mean minutes, P(DNP), role), the pregame team flags and the player's own logs strictly
before d. Projected FGA, 3PA, FTA, PTS, REB and AST are rescaled by new_minutes / old_minutes (per-minute rates held
constant: an approximation, stated with the results).

Experiments (written before running them):
  E1 DNP_RECAL       bench players: logistic recalibration of P(no juega): logit p' = a + b*logit(p) + c*deep_bench,
                     fitted on earlier dates; mean minutes = (minutes given played) * (1 - p')
  E2 STARTER_OUT     team-games where a regular starter is OUT (pregame): the earlier mean residual of starters and of
                     rotation bench players in such team-games (shrunk n/(n+200)) is added; team total kept
  E3 BAND_DEBIAS     minutes given played corrected by the earlier mean residual of its projected band (shrunk
                     n/(n+100)); team total kept
  E4 COMBINED        E1, then E3, then E2

Pre-registered success criteria (each experiment against the Champion, same test rows, CI 95% bootstrap by NBA game):
  * >= 30 test NBA games;
  * MIN mean |error| difference with CI upper bound < 0;
  * PTS, REB and AST mean |error| difference with CI upper bound <= +0.02;
  * E1 and E4: Brier of P(no juega) for bench players (event: did not play) not worse (difference <= 0).
  PASS = all of the above. A PASS only makes the change a candidate for a pre-registered prospective shadow; nothing is
  promoted or published."""
from __future__ import annotations

import json
import os
import sys
from collections import defaultdict
from datetime import datetime, timezone

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts", "eval"))
from v42_minutes_audit import build  # noqa: E402
from nba_platform.results.three_way import _boot  # noqa: E402

MIN_TRAIN_DATES, MIN_TEST_GAMES = 7, 30
BANDS = ((0, 5), (5, 10), (10, 15), (15, 20), (20, 25), (25, 30), (30, 34), (34, 60))
MKTS = ("MIN", "FGA", "3PA", "FTA", "PTS", "REB", "AST")


def _r(x, k=4):
    return None if x is None else round(float(x), k)


def logit(p):
    p = np.clip(p, 0.01, 0.99)
    return np.log(p / (1 - p))


def fit_logistic(X, y, l2=1.0, it=50):
    w = np.zeros(X.shape[1])
    for _ in range(it):
        z = X @ w
        p = 1 / (1 + np.exp(-z))
        g = X.T @ (p - y) + l2 * np.r_[0, w[1:]]
        H = (X * (p * (1 - p))[:, None]).T @ X + l2 * np.diag(np.r_[0, np.ones(len(w) - 1)])
        w -= np.linalg.solve(H, g)
    return w


def cond(r):
    return r["mean"] / max(1e-6, 1 - r["pdnp"])


def band_of(x):
    for lo, hi in BANDS:
        if lo <= x < hi:
            return f"{lo}-{hi}"
    return "34-60"


def keep_total(team_rows, new):
    """rescale the team's new means so their sum equals the Champion's original team sum"""
    old = sum(r["mean"] for r in team_rows)
    s = sum(new[id(r)] for r in team_rows)
    if s > 0:
        for r in team_rows:
            new[id(r)] *= old / s


class Fit:
    def __init__(self, train):
        bench = [r for r in train if r["type"] != "STARTER"]
        X = np.c_[np.ones(len(bench)), logit(np.array([r["pdnp"] for r in bench])), [float(r["avg10"] < 5) for r in bench]]
        y = np.array([float(r["outcome"] != "PLAYED") for r in bench])
        self.w = fit_logistic(X, y) if len(bench) > 50 else None
        self.band = {}
        for lo, hi in BANDS:
            x = [r["real"] - cond(r) for r in train if r["outcome"] == "PLAYED" and lo <= cond(r) < hi]
            self.band[f"{lo}-{hi}"] = (np.mean(x) * len(x) / (len(x) + 100)) if x else 0.0
        so = [r for r in train if "STARTER_OUT" in r["team_flags"]]
        st = [r["real"] - r["mean"] for r in so if r["type"] == "STARTER"]
        bn = [r["real"] - r["mean"] for r in so if r["type"] != "STARTER" and r["mean"] >= 5]
        self.so_st = np.mean(st) * len(st) / (len(st) + 200) if st else 0.0
        self.so_bn = np.mean(bn) * len(bn) / (len(bn) + 200) if bn else 0.0

    def p_new(self, r):
        if r["type"] == "STARTER" or self.w is None:
            return r["pdnp"]
        return float(1 / (1 + np.exp(-(self.w @ np.array([1.0, logit(r["pdnp"]), float(r["avg10"] < 5)])))))


def apply(exp, F, team_rows):
    new, pn = {}, {}
    for r in team_rows:
        p = F.p_new(r) if exp in ("E1", "E4") else r["pdnp"]
        pn[id(r)] = p
        c = cond(r)
        if exp in ("E3", "E4"):
            c = max(0.0, c + F.band[band_of(c)])
        new[id(r)] = c * (1 - p)
    if exp in ("E3", "E4"):
        keep_total(team_rows, new)
    if exp in ("E2", "E4") and "STARTER_OUT" in team_rows[0]["team_flags"]:
        for r in team_rows:
            if r["type"] == "STARTER":
                new[id(r)] = max(0.0, new[id(r)] + F.so_st)
            elif r["mean"] >= 5:
                new[id(r)] = max(0.0, new[id(r)] + F.so_bn)
        keep_total(team_rows, new)
    return new, pn


def main(path):
    rows, teams = build()
    dates = sorted({r["date"] for r in rows})
    test_dates = dates[MIN_TRAIN_DATES:]
    by_team = defaultdict(list)
    for r in rows:
        by_team[(r["gid"], r["tid"])].append(r)
    res_rows = {e: [] for e in ("E1", "E2", "E3", "E4")}
    fits = {}
    for d in test_dates:
        train = [r for r in rows if r["date"] < d]
        F = Fit(train)
        fits[d] = {"dnp_logit": None if F.w is None else [_r(x, 3) for x in F.w], "starter_out_starters": _r(F.so_st, 3),
                   "starter_out_bench": _r(F.so_bn, 3), "band_adj": {k: _r(v, 3) for k, v in F.band.items()}}
        for key, tr in by_team.items():
            if tr[0]["date"] != d:
                continue
            for e in res_rows:
                new, pn = apply(e, F, tr)
                for r in tr:
                    res_rows[e].append((r, new[id(r)], pn[id(r)]))
    out = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "rule": __doc__.split("\n\n")[-1].strip(),
           "train_only_dates": dates[:MIN_TRAIN_DATES], "test_dates": [test_dates[0], test_dates[-1]] if test_dates else None,
           "fits_last_date": fits.get(test_dates[-1]) if test_dates else None, "experiments": {}}
    for e, rr in res_rows.items():
        ng = len({r["gid"] for r, _, _ in rr})
        o = {"test_nba_games": ng, "test_player_games": len(rr)}
        okm = True
        for mk in MKTS:
            dd, base, newe = defaultdict(list), [], []
            for r, nm, _ in rr:
                if mk == "MIN":
                    a, p0, p1 = r["real"], r["mean"], nm
                else:
                    if mk not in r["stats"] or r["mean"] <= 0.5:
                        continue
                    p0, a = r["stats"][mk]
                    p1 = p0 * nm / r["mean"]
                base.append(abs(p0 - a)); newe.append(abs(p1 - a))
                dd[r["gid"]].append(abs(p1 - a) - abs(p0 - a))
            ci = _boot(dd)
            o[mk] = {"champion_mae": _r(np.mean(base)), "exp_mae": _r(np.mean(newe)), "diff": _r(np.mean(newe) - np.mean(base)), "ci95": ci}
            if mk == "MIN":
                okm = okm and bool(ci) and ci[1] < 0
            if mk in ("PTS", "REB", "AST"):
                okm = okm and bool(ci) and ci[1] <= 0.02
        bench = [(r, p) for r, _, p in rr if r["type"] != "STARTER"]
        if bench:
            y = np.array([float(r["outcome"] != "PLAYED") for r, _ in bench])
            p0 = np.array([r["pdnp"] for r, _ in bench]); p1 = np.array([p for _, p in bench])
            o["dnp_brier_bench"] = {"champion": _r(np.mean((p0 - y) ** 2)), "exp": _r(np.mean((p1 - y) ** 2)),
                                    "diff": _r(np.mean((p1 - y) ** 2) - np.mean((p0 - y) ** 2))}
            o["dnp_calibration_exp"] = [{"band": f"{lo}-{hi}", "n": int(m.sum()), "mean_p": _r(p1[m].mean(), 3), "observed": _r(y[m].mean(), 3)}
                                        for lo, hi in ((0, .02), (.02, .1), (.1, .3), (.3, .6), (.6, 1.01)) for m in [(p1 >= lo) & (p1 < hi)] if m.any()]
            if e in ("E1", "E4"):
                okm = okm and o["dnp_brier_bench"]["diff"] <= 0
        o["verdict"] = "INSUFFICIENT" if ng < MIN_TEST_GAMES else ("PASS" if okm else "FAIL")
        out["experiments"][e] = o
    json.dump(out, open(path, "w"), indent=1, default=str)
    print(json.dumps(out, indent=1, default=str)[:6000])


if __name__ == "__main__":
    os.makedirs(os.path.dirname(os.path.abspath(sys.argv[1])), exist_ok=True)
    main(sys.argv[1])
