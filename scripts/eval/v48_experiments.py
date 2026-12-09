"""V48 walk-forward experiments on the FROZEN pregame forecasts (read-only; research option 'v48_exp').

Each experiment is a post-processing of a model's own frozen snapshot whose parameters are fitted ONLY on games dated
before the game being corrected (walk-forward; no result of that game or later games is used). Scored against the raw
model on the same observations, paired, game-clustered bootstrap 95% CI. Applied to Champion, V14 and V17 alike.
Nothing is published or promoted; a candidate that improves becomes a prospective shadow only with the owner's approval.

E1 ENV   league scoring environment: k = 1 + w (sum actual / sum projected - 1) over the last 60 earlier games
         (w = n / (n + 40), needs >= 30 earlier games, else k = 1). Team points, total and every player's PTS are
         multiplied by k (one factor, so players, teams and total stay coherent); margin scales the same way.
E2 TEMP  P(home win) temperature: p' = sigmoid(logit(p) / T), T in {0.8 .. 2.0} minimising log loss on earlier games
         (>= 40). Scored with Brier and log loss.
E3 DNP   P(did not play) recalibration: logit(p') = a + b logit(p), least log loss on earlier player-games (>= 500).
         Scored with Brier on later player-games.

PRE-REGISTERED (2026-12-09, before any game of the primary sample was played): E1 ENV on the CHAMPION.
  primary sample: games dated >= 2026-12-09; verdict needs >= 30 such games, else PENDING.
  PASS iff game TOTAL CRPS difference (E1 - Champion) has CI upper < 0 AND team-points MAE difference has CI upper < 0
  AND player PTS MAE difference has CI upper <= +0.01. Games before 2026-12-09 are EXPLORATORY (already seen).
  A PASS only makes E1 a candidate shadow; nothing is promoted without the owner's approval.

  python scripts/eval/v48_experiments.py OUT.json"""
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
from nba_platform.results.finals import final_boxes  # noqa: E402
from nba_platform.results.three_way import Model, _boot  # noqa: E402

D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")
PRIMARY_FROM, MIN_GAMES = "2026-12-09", 30
STACKS = {"CHAMPION": "prospective.db", "V14": "shadow_STACK_V14_USAGE.db", "V17": "shadow_STACK_V17_BOX_VOLUME.db"}
_r = V._r


def crps_points(vals, w, y):
    """CRPS of a discrete distribution on arbitrary points (E|X-y| - 0.5 E|X-X'|)."""
    v, w = np.asarray(vals, float), np.asarray(w, float)
    w = w / w.sum()
    o = np.argsort(v)
    v, w = v[o], w[o]
    e1 = float(np.sum(w * np.abs(v - y)))
    F = np.cumsum(w)
    e2 = 2 * float(np.sum(w * v * (2 * F - w - 1)))      # E|X-X'| for a discrete distribution
    return e1 - 0.5 * abs(e2) if e2 < 0 else e1 - 0.5 * e2


def paired(per_game):
    d = {g: v for g, v in per_game.items() if v}
    if not d:
        return None
    return {"diff": _r(np.mean([x for v in d.values() for x in v]), 4), "ci95": _boot(d), "games": len(d)}


def game_dists(m, sid, lab):
    return {mk: (lo, json.loads(c)) for mk, lo, c in m.c.execute("SELECT market, lo, counts FROM game_distributions WHERE snapshot_id=? AND scenario=?", (sid, lab))}


def run_model(name, m, games, boxes):
    P, G, _ = V.collect(name, m, games, boxes)
    dates = {g: d for g, d, *_ in games}
    G = sorted(G, key=lambda g: (g["date"], g["gid"]))
    out = {"games": len(G)}
    # ---------------- E1 ENV
    e1 = {k: defaultdict(list) for k in ("TOTAL_mae", "TOTAL_crps", "TEAM_mae", "PTS_mae", "MARGIN_mae")}
    kk, bias_raw, bias_adj = [], [], []
    pts_by_game = defaultdict(list)
    for r in P:
        if r["played"] and "PTS" in r["m"]:
            pts_by_game[r["gid"]].append(r["m"]["PTS"])
    for i, g in enumerate(G):
        prior = [x for x in G[:i] if x["date"] < g["date"] and "TOTAL" in x["m"]][-60:]
        k = 1.0
        if len(prior) >= 30:
            ratio = sum(x["m"]["TOTAL"]["act"] for x in prior) / sum(x["m"]["TOTAL"]["pred"] for x in prior)
            w = len(prior) / (len(prior) + 40)
            k = 1 + w * (ratio - 1)
        kk.append(k)
        if "TOTAL" not in g["m"]:
            continue
        T = g["m"]["TOTAL"]
        e1["TOTAL_mae"][g["gid"]].append(abs(T["pred"] * k - T["act"]) - abs(T["pred"] - T["act"]))
        bias_raw.append(T["pred"] - T["act"]); bias_adj.append(T["pred"] * k - T["act"])
        if T.get("crps") is not None:
            lab, _ = V.game_payload(m, m.snapshot_before(g["gid"], next(t for gg, d, t, *_ in games if gg == g["gid"])))
            gd = game_dists(m, m.snapshot_before(g["gid"], next(t for gg, d, t, *_ in games if gg == g["gid"])), lab).get("TOTAL")
            if gd:
                lo, c = gd
                vals = (lo + np.arange(len(c))) * k
                e1["TOTAL_crps"][g["gid"]].append(crps_points(vals, c, T["act"]) - T["crps"])
        for s in ("HOME_PTS", "AWAY_PTS"):
            if s in g["m"]:
                x = g["m"][s]
                e1["TEAM_mae"][g["gid"]].append(abs(x["pred"] * k - x["act"]) - abs(x["pred"] - x["act"]))
        if "MARGIN" in g["m"]:
            x = g["m"]["MARGIN"]
            e1["MARGIN_mae"][g["gid"]].append(abs(x["pred"] * k - x["act"]) - abs(x["pred"] - x["act"]))
        for x in pts_by_game.get(g["gid"], []):
            e1["PTS_mae"][g["gid"]].append(abs(x["pred"] * k - x["act"]) - abs(x["pred"] - x["act"]))
    def sub(dd, primary):
        keep = {g for g in dd if (dates.get(g, "") >= PRIMARY_FROM) == primary}
        return {g: v for g, v in dd.items() if g in keep}
    prim = {k: paired(sub(v, True)) for k, v in e1.items()}
    ng = (prim.get("TOTAL_crps") or {}).get("games") or 0
    ok = all((prim.get(k) or {}).get("ci95") and prim[k]["ci95"][1] < lim for k, lim in (("TOTAL_crps", 0), ("TEAM_mae", 0))) \
        and (prim.get("PTS_mae") or {}).get("ci95") and prim["PTS_mae"]["ci95"][1] <= 0.01
    out["E1_PREREG"] = {"primary_from": PRIMARY_FROM, "games": ng, "verdict": "PENDING" if ng < MIN_GAMES else ("PASS" if ok else "NOT_PASS"),
                        "primary": prim, "exploratory_seen_data": {k: paired(sub(v, False)) for k, v in e1.items()}}
    out["E1_ENV"] = {"k_last": _r(kk[-1] if kk else None, 4), "k_range": [_r(min(kk), 4), _r(max(kk), 4)] if kk else None,
                     "total_bias_raw": _r(np.mean(bias_raw)), "total_bias_adj": _r(np.mean(bias_adj)),
                     **{k: paired(v) for k, v in e1.items()}}
    # ---------------- E2 TEMP
    Ts = np.round(np.arange(0.8, 2.01, 0.05), 2)
    lg = lambda p: math.log(max(1e-4, min(1 - 1e-4, p)) / (1 - max(1e-4, min(1 - 1e-4, p))))  # noqa: E731
    sig = lambda z: 1 / (1 + math.exp(-z))  # noqa: E731
    br, ll = defaultdict(list), defaultdict(list)
    tused = []
    for i, g in enumerate(G):
        if g["p_home_win"] is None:
            continue
        prior = [x for x in G[:i] if x["date"] < g["date"] and x["p_home_win"] is not None]
        T = 1.0
        if len(prior) >= 40:
            T = min(Ts, key=lambda t: -sum(x["home_win"] * math.log(sig(lg(x["p_home_win"]) / t)) + (1 - x["home_win"]) * math.log(1 - sig(lg(x["p_home_win"]) / t)) for x in prior))
        tused.append(float(T))
        p0, p1, y = g["p_home_win"], sig(lg(g["p_home_win"]) / T), g["home_win"]
        br[g["gid"]].append((p1 - y) ** 2 - (p0 - y) ** 2)
        q0, q1 = min(max(p0, 1e-4), 1 - 1e-4), min(max(p1, 1e-4), 1 - 1e-4)
        ll[g["gid"]].append(-(y * math.log(q1) + (1 - y) * math.log(1 - q1)) + (y * math.log(q0) + (1 - y) * math.log(1 - q0)))
    out["E2_TEMP"] = {"T_last": tused[-1] if tused else None, "T_used": sorted(set(tused)), "brier": paired(br), "logloss": paired(ll)}
    # ---------------- E3 DNP
    rows = sorted([(r["date"], r["gid"], r["p_dnp"], 0.0 if r["played"] else 1.0) for r in P if r["p_dnp"] is not None])
    bd = defaultdict(list)
    fitted = None
    for d in sorted({x[0] for x in rows}):
        prior = [x for x in rows if x[0] < d]
        if len(prior) >= 500:
            X = np.array([lg(x[2]) for x in prior]); Y = np.array([x[3] for x in prior])
            best = None
            for a in np.arange(-1.0, 1.01, 0.1):
                for b in np.arange(0.5, 1.51, 0.05):
                    p = 1 / (1 + np.exp(-(a + b * X)))
                    l_ = -np.mean(Y * np.log(np.clip(p, 1e-4, 1)) + (1 - Y) * np.log(np.clip(1 - p, 1e-4, 1)))
                    if best is None or l_ < best[0]:
                        best = (l_, a, b)
            fitted = (round(best[1], 2), round(best[2], 2))
        for x in [x for x in rows if x[0] == d]:
            p0 = x[2]
            p1 = sig(fitted[0] + fitted[1] * lg(p0)) if fitted else p0
            bd[x[1]].append((p1 - x[3]) ** 2 - (p0 - x[3]) ** 2)
    out["E3_DNP"] = {"params_last": fitted, "brier": paired(bd)}
    return out


def main(path):
    boxes = final_boxes(D)
    res = {"rule": __doc__.split("\n\n")[1].strip(), "models": {}}
    for name, f in STACKS.items():
        m = Model(sqlite3.connect(f"file:{os.path.join(D, 'live', f)}?mode=ro", uri=True))
        games = m.c.execute("SELECT game_id, game_date_et, tip_utc, home_poss, away_poss FROM games WHERE tip_utc < ? ORDER BY tip_utc", (V.NOW,)).fetchall()
        res["models"][name] = run_model(name, m, games, boxes)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    json.dump(res, open(path, "w"), indent=1, default=str)
    print(json.dumps(res, default=str)[:3000])


if __name__ == "__main__":
    main(sys.argv[1])
