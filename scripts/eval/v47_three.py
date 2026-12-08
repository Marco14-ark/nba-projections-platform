"""V47 descriptive comparison Champion / V14 / V17 on their frozen pregame snapshots (read-only; research option 'v47_three').
No criterion here decides anything and no model or pre-registered rule changes (those stay in v17_compare, three_way /
prospective_eval and v43_prereg). Every number comes from each model's OWN last snapshot created strictly before tip.

Samples (each comparison only on observations all compared models have):
  THREE      games where Champion, V14 and V17 all froze a pregame snapshot and the final box is verified.
  V14_CH     games where Champion and V14 both did (larger: V14 started earlier).
Projections: players who played and are projected by every compared model; MAE, bias, CRPS, P10-P90 coverage; paired
differences with a game-clustered bootstrap 95% CI (three_way._boot; fewer than 5 games -> no CI).
Real lines: the line the page showed (most balanced prices, last pregame evaluation) for PTS, REB, AST, 3PM, PRA; each
model's P(over) from its own snapshot through the page's chain (three_way._lines, unchanged); Brier, log loss,
calibration bands, paired Brier differences. Prices are never written out (licensed); only aggregates.
Game markets: total, margin, home/away points (MAE, bias, CRPS) and P(home win) Brier / log loss, paired.
Pregame integrity: for every model and game, snapshots created at or after tip (never used here) and how long before
tip the last valid one was frozen.

  python scripts/eval/v47_three.py OUT.json"""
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
sys.path.insert(0, os.path.join(ROOT, "scripts", "eval"))
import v47_accuracy as V  # noqa: E402
from nba_platform.results.finals import final_boxes  # noqa: E402
from nba_platform.results.three_way import Model, _actual, _boot, _lines  # noqa: E402

D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")
STACKS = {"CHAMPION": "prospective.db", "V14": "shadow_STACK_V14_USAGE.db", "V17": "shadow_STACK_V17_BOX_VOLUME.db"}
PM = ("MIN", "PTS", "REB", "AST", "3PM", "FGA", "3PA", "FTA", "PRA")
NOW = datetime.now(timezone.utc).isoformat()
_r = V._r


def pairs(names):
    """(later model, earlier model): differences are later - earlier, e.g. V14-CHAMPION, V17-CHAMPION, V17-V14."""
    return [(x, y) for i, x in enumerate(names) for y in names[:i]]


def paired_ci(a, b):
    """per-game lists of (x_a - x_b) -> mean and bootstrap CI."""
    d = {g: v for g, v in a.items() if v}
    if not d:
        return None
    return {"diff": _r(np.mean([x for v in d.values() for x in v]), 4), "ci95": _boot(d), "games": len(d)}


def proj_block(P, names):
    """P: model -> list of player records (v47 collect). Only (game, player) every model projected and who played."""
    idx = {k: {(r["gid"], r["pid"]): r for r in P[k] if r["played"]} for k in names}
    keys = set.intersection(*[set(v) for v in idx.values()])
    out = {"players": len(keys), "games": len({g for g, _ in keys}), "markets": {}}
    for mk in PM:
        ks = [k for k in keys if all(mk in idx[m][k]["m"] for m in names)]
        if not ks:
            continue
        blk = {"n": len(ks)}
        for m in names:
            blk[m] = V.summarize([dict(idx[m][k]["m"][mk], gid=k[0]) for k in ks])
            for z in ("pit_deciles", "rmse", "games"):
                blk[m].pop(z, None)
        for a, b in pairs(names):
            dm, dc = defaultdict(list), defaultdict(list)
            for k in ks:
                xa, xb = idx[a][k]["m"][mk], idx[b][k]["m"][mk]
                dm[k[0]].append(abs(xa["pred"] - xa["act"]) - abs(xb["pred"] - xb["act"]))
                if xa.get("crps") is not None and xb.get("crps") is not None:
                    dc[k[0]].append(xa["crps"] - xb["crps"])
            blk[f"{a}-{b}"] = {"mae": paired_ci(dm, None), "crps": paired_ci(dc, None)}
        out["markets"][mk] = blk
    return out


def game_block(G, names):
    idx = {k: {g["gid"]: g for g in G[k]} for k in names}
    gids = set.intersection(*[set(v) for v in idx.values()])
    out = {"games": len(gids), "markets": {}}
    for mk in V.GMKTS:
        gs = [g for g in gids if all(mk in idx[m][g]["m"] for m in names)]
        if not gs:
            continue
        blk = {"n": len(gs)}
        for m in names:
            s = V.summarize([idx[m][g]["m"][mk] for g in gs])
            blk[m] = {k: s.get(k) for k in ("mae", "bias", "crps", "cov80")}
        for a, b in pairs(names):
            dm = {g: [abs(idx[a][g]["m"][mk]["pred"] - idx[a][g]["m"][mk]["act"]) - abs(idx[b][g]["m"][mk]["pred"] - idx[b][g]["m"][mk]["act"])] for g in gs}
            dc = {g: [idx[a][g]["m"][mk]["crps"] - idx[b][g]["m"][mk]["crps"]] for g in gs
                  if idx[a][g]["m"][mk].get("crps") is not None and idx[b][g]["m"][mk].get("crps") is not None}
            blk[f"{a}-{b}"] = {"mae": paired_ci(dm, None), "crps": paired_ci(dc, None)}
        out["markets"][mk] = blk
    gw = [g for g in gids if all(idx[m][g]["p_home_win"] is not None for m in names)]
    if gw:
        w = {"n": len(gw)}
        for m in names:
            w[m] = {k: v for k, v in V.brier_block([idx[m][g]["p_home_win"] for g in gw], [idx[m][g]["home_win"] for g in gw]).items() if k != "bands"}
        for a, b in pairs(names):
            w[f"{a}-{b}"] = paired_ci({g: [(idx[a][g]["p_home_win"] - idx[a][g]["home_win"]) ** 2 - (idx[b][g]["p_home_win"] - idx[b][g]["home_win"]) ** 2] for g in gw}, None)
        out["p_home_win"] = w
    return out


def lines_block(M, games, boxes, names):
    cal_p = os.path.join(ROOT, "models", "calibration_beta_mkt.json")
    cal = json.load(open(cal_p)) if os.path.exists(cal_p) else None
    res = _lines(D, {k: M[k] for k in names}, games, boxes, {}, cal, lambda *a: None, {}, {})
    if "_shown" not in res:
        return {"status": res.get("status"), "reason": res.get("reason")}
    rows = []
    for (gid, pid), mks in res["_shown"].items():
        b = boxes.get(gid)
        bp = next((p for s in ("homeTeam", "awayTeam") for p in b[s]["players"] if f"P{p['personId']}" == pid), None) if b else None
        if bp is None or str(bp.get("played")) != "1":
            continue
        for mk, x in mks.items():
            a = _actual(bp.get("statistics") or {}, mk)
            if a is None or a == x["line"]:
                continue
            q = {m: x["p_over"][m] / max(1e-9, x["p_over"][m] + x["p_under"][m]) for m in names}
            rows.append({"gid": gid, "mk": mk, "y": float(a > x["line"]), "q": q,
                         "nv": (lambda po, pu: po / (po + pu))(*[(100 / (v + 100) if v > 0 else -v / (-v + 100)) for v in (x["price_over"], x["price_under"])])})
    out = {"settled_lines": len(rows), "games": len({r["gid"] for r in rows}), "by_market": {}}
    for mk in ("ALL", "PTS", "REB", "AST", "3PM", "PRA"):
        R = [r for r in rows if mk == "ALL" or r["mk"] == mk]
        if not R:
            continue
        y = np.array([r["y"] for r in R])
        blk = {"n": len(R), "games": len({r["gid"] for r in R}), "real_over_rate": _r(y.mean())}
        nv = np.array([r["nv"] for r in R])
        blk["book_novig"] = {"brier": _r(np.mean((nv - y) ** 2), 4)}
        for m in names:
            q = np.array([r["q"][m] for r in R])
            qc = np.clip(q, 1e-4, 1 - 1e-4)
            bands = []
            for lo, hi in ((0, .35), (.35, .45), (.45, .55), (.55, .65), (.65, 1.01)):
                k = (q >= lo) & (q < hi)
                if k.any():
                    bands.append({"band": f"{lo:.2f}-{min(hi, 1):.2f}", "n": int(k.sum()), "p_over": _r(q[k].mean()), "real_over": _r(y[k].mean())})
            blk[m] = {"brier": _r(np.mean((q - y) ** 2), 4), "logloss": _r(-np.mean(y * np.log(qc) + (1 - y) * np.log(1 - qc)), 4),
                      "mean_p_over": _r(q.mean()), "side_hit_rate": _r(np.mean((q > .5) == (y == 1))), "calibration": bands}
            blk[f"{m}-BOOK_NOVIG"] = paired_ci({g: [(r["q"][m] - r["y"]) ** 2 - (r["nv"] - r["y"]) ** 2 for r in R if r["gid"] == g] for g in {r["gid"] for r in R}}, None)
        for a, b in pairs(names):
            blk[f"{a}-{b}"] = paired_ci({g: [(r["q"][a] - r["y"]) ** 2 - (r["q"][b] - r["y"]) ** 2 for r in R if r["gid"] == g] for g in {r["gid"] for r in R}}, None)
        out["by_market"][mk] = blk
    return out


def integrity(M, games):
    out = {}
    for k, m in M.items():
        late, lead = [], []
        for g in games:
            s = m.snaps.get(g["game_id"]) or []
            post = [ca for ca, _, _ in s if ca >= g["tip_utc"]]
            pre = [ca for ca, _, _ in s if ca < g["tip_utc"]]
            if post:
                late.append({"game_id": g["game_id"], "post_tip_snapshots": len(post)})
            if pre:
                lead.append((datetime.fromisoformat(g["tip_utc"]) - datetime.fromisoformat(pre[-1])).total_seconds() / 60)
        out[k] = {"games_with_pregame": len(lead), "post_tip_snapshots": late,
                  "last_pregame_minutes_before_tip": {"min": _r(min(lead), 1) if lead else None, "median": _r(np.median(lead), 1) if lead else None}}
    return out


def main(path):
    boxes = final_boxes(D)
    M = {k: Model(sqlite3.connect(f"file:{os.path.join(D, 'live', f)}?mode=ro", uri=True)) for k, f in STACKS.items()}
    C = M["CHAMPION"].c
    rows = C.execute("SELECT game_id, game_date_et, tip_utc, home_poss, away_poss FROM games WHERE tip_utc < ? ORDER BY tip_utc", (NOW,)).fetchall()
    first = {k: min((s[0][0] for s in m.snaps.values() if s), default="9") for k, m in M.items()}
    res = {"generated_at": NOW[:19] + "Z", "rule": __doc__.split("\n\n")[1].strip(), "first_snapshot": first, "samples": {}}
    PC, GC = {}, {}
    for k, m in M.items():
        PC[k], GC[k], _ = V.collect(k, m, rows, boxes)
    for name, models in (("THREE", ["CHAMPION", "V14", "V17"]), ("V14_CH", ["CHAMPION", "V14"])):
        common = set.intersection(*[{r["gid"] for r in PC[k]} for k in models])
        Ps = {k: [r for r in PC[k] if r["gid"] in common] for k in models}
        Gs = {k: [g for g in GC[k] if g["gid"] in common] for k in models}
        gl = [{"game_id": g, "tip_utc": t, "game_date_et": d} for g, d, t, *_ in rows if g in common]
        res["samples"][name] = {"games": len(common), "dates": [min((x["game_date_et"] for x in gl), default=None), max((x["game_date_et"] for x in gl), default=None)],
                                "projections": proj_block(Ps, models), "game_markets": game_block(Gs, models),
                                "real_lines": lines_block(M, gl, boxes, models)}
    tonight = [{"game_id": g, "tip_utc": t} for g, d, t, *_ in rows if d >= "2026-12-06"]
    res["pregame_integrity"] = integrity(M, tonight)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    json.dump(res, open(path, "w"), indent=1, default=str)
    print(json.dumps({k: v["games"] for k, v in res["samples"].items()}))


if __name__ == "__main__":
    main(sys.argv[1])
