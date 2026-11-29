"""MODEL VALIDATED rule (per market), from settled PREGAME quotes only (decision = first capture before tip).

Unit of evidence: one decision per (game, player/team side, market) — the first book captured — so that the same
prop quoted by several books is not counted several times. Pushes and voids are excluded.

A market is VALIDATED only when ALL hold:
  * n >= MIN_N decisions over >= MIN_GAMES distinct games (prospective, real quotes);
  * calibration: expected calibration error (10 bins on the model's Over/home probability) <= MAX_ECE and the
    upper end of its game-clustered bootstrap 95% interval <= MAX_ECE_HI;
  * versus the book's no-vig probability: the upper end of the 95% interval of (model log loss - no-vig log loss)
    <= MAX_LL_DIFF_HI (the model is not demonstrably worse than the market's own price).
Otherwise INSUFFICIENT_DATA (sample too small) or NOT_VALIDATED (enough sample, a criterion failed).
Winning-bet counts or ROI never validate a market."""
from __future__ import annotations

from collections import defaultdict

import numpy as np

MIN_N, MIN_GAMES = 300, 30
MAX_ECE, MAX_ECE_HI, MAX_LL_DIFF_HI = 0.03, 0.05, 0.005


def _ece(p, y):
    p, y = np.asarray(p), np.asarray(y)
    tot = 0.0
    for a in np.arange(0, 1, .1):
        m = (p >= a) & (p < a + .1) if a < .9 else (p >= a)
        if m.any():
            tot += m.sum() / len(p) * abs(p[m].mean() - y[m].mean())
    return float(tot)


def _boot(games, f, n=1000, seed=7):
    keys = list(games)
    rng = np.random.default_rng(seed)
    vals = []
    for _ in range(n):
        pick = rng.integers(0, len(keys), len(keys))
        rows = [r for i in pick for r in games[keys[i]]]
        vals.append(f(rows))
    return [float(np.percentile(vals, 2.5)), float(np.percentile(vals, 97.5))]


def decisions(rows: list[dict], no_vig) -> dict:
    """rows: settled rows (pregame_settled.db). -> market -> list of decision dicts (one per game/side/market)."""
    first = {}
    for r in sorted(rows, key=lambda r: r["decision_captured_at"]):
        if r["outcome"] not in ("win", "loss") or r["price_other"] is None or r["p_model"] is None:
            continue
        ref_side = r["side"] in ("over", "home")
        k = (r["game_id"], r["player_id"] or r["team_side"], r["market"])
        if k in first:
            continue
        p_side = r["p_model"] / max(1e-9, 1 - (r["p_push"] or 0))
        q_side = no_vig(r["price"], r["price_other"])[0]
        y_side = 1.0 if r["outcome"] == "win" else 0.0
        # express everything on the Over/home side so calibration bins are comparable
        p, q, y = (p_side, q_side, y_side) if ref_side else (1 - p_side, 1 - q_side, 1 - y_side)
        pr_over, pr_under = (r["price"], r["price_other"]) if ref_side else (r["price_other"], r["price"])
        first[k] = {"game_id": r["game_id"], "p": float(np.clip(p, 1e-4, 1 - 1e-4)), "q": float(np.clip(q, 1e-4, 1 - 1e-4)), "y": y,
                    "price_over": pr_over, "price_under": pr_under}
    out = defaultdict(list)
    for (g, s, m), d in first.items():
        out[m].append(d)
    return out


def evaluate(dec: list[dict]) -> dict:
    n = len(dec)
    games = defaultdict(list)
    for d in dec:
        games[d["game_id"]].append(d)
    res = {"n": n, "games": len(games), "rule": f"n>={MIN_N}, games>={MIN_GAMES}, ECE<={MAX_ECE} (CI95 hi<={MAX_ECE_HI}), "
                                                 f"logloss(model)-logloss(no-vig) CI95 hi<={MAX_LL_DIFF_HI}"}
    if n == 0:
        return {**res, "status": "INSUFFICIENT_DATA"}
    p = np.array([d["p"] for d in dec]); q = np.array([d["q"] for d in dec]); y = np.array([d["y"] for d in dec])
    ll = lambda a, yy: -(yy * np.log(a) + (1 - yy) * np.log(1 - a))
    res.update({"brier": float(np.mean((p - y) ** 2)), "brier_novig": float(np.mean((q - y) ** 2)),
                "logloss": float(np.mean(ll(p, y))), "logloss_novig": float(np.mean(ll(q, y))),
                "ece": _ece(p, y), "hit_rate_over": float(y.mean()), "mean_p_over": float(p.mean()),
                "calibration": [{"bin": f"{a:.1f}-{a + .1:.1f}", "n": int(((p >= a) & (p < a + .1)).sum()),
                                 "p_mean": float(p[(p >= a) & (p < a + .1)].mean()) if ((p >= a) & (p < a + .1)).any() else None,
                                 "hit_rate": float(y[(p >= a) & (p < a + .1)].mean()) if ((p >= a) & (p < a + .1)).any() else None}
                                for a in np.arange(0, 1, .1)]})
    # hypothetical ROI: 1 unit on the side the model prefers over the book's no-vig price, at the DECISION price
    # (the first pre-tip capture; never a later price). Reported with a game-clustered interval; it never validates.
    def _profit(d):
        over = d["p"] > d["q"]
        price = d["price_over"] if over else d["price_under"]
        won = d["y"] == 1.0 if over else d["y"] == 0.0
        dec = 1 + (price / 100 if price > 0 else 100 / -price)
        return dec - 1 if won else -1.0
    priced = [d for d in dec if d.get("price_over") is not None and d.get("price_under") is not None and d["p"] != d["q"]]
    if priced:
        res["roi_hypothetical"] = {"n_bets": len(priced), "roi": float(np.mean([_profit(d) for d in priced])),
                                   "rule": "1u on the side where model probability > no-vig probability, decision price"}
        if len(games) >= 5:
            pg = defaultdict(list)
            for d in priced:
                pg[d["game_id"]].append(d)
            res["roi_hypothetical"]["ci95"] = _boot(pg, lambda rows: float(np.mean([_profit(d) for d in rows])))
    if n < MIN_N or len(games) < MIN_GAMES:
        return {**res, "status": "INSUFFICIENT_DATA"}
    f_ece = lambda rows: _ece([r["p"] for r in rows], [r["y"] for r in rows])
    f_ll = lambda rows: float(np.mean([ll(r["p"], r["y"]) - ll(r["q"], r["y"]) for r in rows]))
    res["ece_ci95"] = _boot(games, f_ece)
    res["logloss_diff_ci95"] = _boot(games, f_ll)
    ok = res["ece"] <= MAX_ECE and res["ece_ci95"][1] <= MAX_ECE_HI and res["logloss_diff_ci95"][1] <= MAX_LL_DIFF_HI
    return {**res, "status": "VALIDATED" if ok else "NOT_VALIDATED"}


def by_market(rows: list[dict], no_vig) -> dict:
    return {m: evaluate(d) for m, d in sorted(decisions(rows, no_vig).items())}
