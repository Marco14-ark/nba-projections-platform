"""V50 research (read-only; research option 'v50'). Every shadow stack against the Champion on the SAME games and the
SAME pregame windows, plus a diagnosis of where the Over/Under probability error comes from.

A. SHADOWS. For each shadow DB with frozen pregame snapshots: paired differences (shadow - Champion), game-clustered
   bootstrap 95% CI, on the games both have: player MAE / CRPS for MIN, PTS, REB, AST, 3PM, FGA, FTA, PRA; 80% interval
   coverage; game TOTAL / MARGIN MAE and CRPS; P(home win) Brier; and on the real lines the page showed: log loss and
   Brier of P(over). PROSPECTIVE (frozen before tip, never refitted) but the shadows were chosen in the past: a shadow
   that looks best here is a CANDIDATE, confirmed only by a pre-registered test on later games.

B. OVER/UNDER DIAGNOSIS (Champion and V14, shown lines, settled, pushes out):
   location  slope of (actual - line) on (model mean - line): 1 = the model's disagreement with the line is real,
             0 = it is noise. Correlation and the share of instances where the model is on the right side.
   width     PIT of the actual inside the model's own distribution (uniform if the width is right), 80% coverage,
             mean |actual - model mean| / model SD.
   both      log loss of P(over) when the model distribution is re-centred on its own mean shrunk toward the line by
             the walk-forward slope (diagnostic only - it uses the line, so it is NEVER a candidate for the page) vs
             widened (WIDEN) vs current: tells which component carries the error.
             The line is the market's number; it is used here only to measure, never to build a projection.

  python scripts/eval/v50_shadows.py OUT.json"""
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

D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")
MKTS = ("MIN", "PTS", "REB", "AST", "3PM", "FGA", "FTA", "PRA")
_r = V._r
EPS = 1e-4


def ll(p, y):
    p = min(max(p, EPS), 1 - EPS)
    return -(y * math.log(p) + (1 - y) * math.log(1 - p))


def paired(per_game):
    d = {g: v for g, v in per_game.items() if v}
    if not d:
        return None
    return {"diff": _r(np.mean([x for v in d.values() for x in v]), 4), "ci95": _boot(d), "games": len(d)}


def dist_stats(d):
    lo, c = d
    c = np.asarray(c, float)
    v = lo + np.arange(len(c))
    w = c / c.sum()
    mu = float((v * w).sum())
    sd = float(math.sqrt(max(1e-9, (w * (v - mu) ** 2).sum())))
    return v, w, mu, sd


def p_over(v, w, line):
    o, u = w[v > line].sum(), w[v < line].sum()
    return float(o / max(1e-12, o + u))


def line_rows(M, name, games, boxes, cal):
    raw = []
    TW._lines(D, {"CHAMPION": M["CHAMPION"], **({name: M[name]} if name != "CHAMPION" else {})}, games, boxes, {}, cal,
              lambda *a: None, {}, {}, rows_out=raw)
    out = []
    for r in raw:
        if r["actual"] is None or r["actual"] == r["line"]:
            continue
        x = {"gid": r["gid"], "mk": r["mk"], "line": r["line"], "act": r["actual"], "y": float(r["actual"] > r["line"]),
             "nv": _implied(r["po"]) / (_implied(r["po"]) + _implied(r["pu"])), "p": {}}
        for k, p in r["p"].items():
            if p.get("_dist") is None:
                continue
            x["p"][k] = {"q": p["over"] / max(1e-9, p["over"] + p["under"]), "dist": p["_dist"]}
        out.append(x)
    return out


def ou_diagnosis(rows, k, dates):
    R = [r for r in rows if k in r["p"]]
    if not R:
        return None
    dm, da, pit, cov, z = [], [], [], [], []
    for r in R:
        v, w, mu, sd = dist_stats(r["p"][k]["dist"])
        dm.append(mu - r["line"]); da.append(r["act"] - r["line"])
        F = w[v < r["act"]].sum() + 0.5 * w[v == r["act"]].sum()
        pit.append(F)
        cw = np.cumsum(w)
        lo_, hi_ = v[np.searchsorted(cw, .1)], v[min(len(v) - 1, np.searchsorted(cw, .9))]
        cov.append(lo_ <= r["act"] <= hi_)
        z.append(abs(r["act"] - mu) / sd)
        r["_mu"], r["_v"], r["_w"] = mu, v, w
    dm, da = np.array(dm), np.array(da)
    slope = float(np.polyfit(dm, da, 1)[0]) if len(R) > 10 else None
    right = np.mean(np.sign(dm[dm != 0]) == np.sign(da[dm != 0])) if (dm != 0).any() else None
    # walk-forward diagnostic re-centring (uses the line: NEVER a page candidate)
    srt = sorted(R, key=lambda r: (dates.get(r["gid"], ""), r["gid"]))
    L = {"CURRENT": [], "RECENTRE_DIAG": [], "BOOK": []}
    for i, r in enumerate(srt):
        d = dates.get(r["gid"], "")
        prior = [x for x in srt[:i] if dates.get(x["gid"], "") < d]
        s = 1.0
        if len(prior) >= 200:
            a_ = np.array([x["_mu"] - x["line"] for x in prior]); b_ = np.array([x["act"] - x["line"] for x in prior])
            s = float(np.clip(np.polyfit(a_, b_, 1)[0], 0.0, 1.0))
        shift = (s - 1.0) * (r["_mu"] - r["line"])
        L["CURRENT"].append(ll(r["p"][k]["q"], r["y"]))
        L["RECENTRE_DIAG"].append(ll(p_over(r["_v"] + shift, r["_w"], r["line"]), r["y"]))
        L["BOOK"].append(ll(r["nv"], r["y"]))
    pit = np.array(pit)
    return {"n": len(R), "games": len({r["gid"] for r in R}),
            "location": {"slope_actual_on_model_gap": _r(slope, 3), "corr": _r(np.corrcoef(dm, da)[0, 1], 3),
                         "model_right_side": _r(right), "mean_abs_model_gap": _r(np.mean(np.abs(dm)), 2)},
            "width": {"pit_mean": _r(pit.mean()), "pit_sd": _r(pit.std(), 3), "pit_sd_uniform": 0.289,
                      "pit_tails_lt10_gt90": [_r(np.mean(pit < .1)), _r(np.mean(pit > .9))], "cov80": _r(np.mean(cov)),
                      "mean_abs_z": _r(np.mean(z), 3), "mean_abs_z_if_normal": 0.798},
            "logloss_walk_forward": {k_: _r(np.mean(v_), 4) for k_, v_ in L.items()}}


def main(path):
    boxes = final_boxes(D)
    live = os.path.join(D, "live")
    files = {"CHAMPION": "prospective.db", **{f[7:-3]: f for f in sorted(os.listdir(live)) if f.startswith("shadow_") and f.endswith(".db")}}
    M = {k: Model(sqlite3.connect(f"file:{os.path.join(live, f)}?mode=ro", uri=True)) for k, f in files.items()}
    C = M["CHAMPION"].c
    games = C.execute("SELECT game_id, game_date_et, tip_utc, home_poss, away_poss FROM games WHERE tip_utc < ? ORDER BY tip_utc", (V.NOW,)).fetchall()
    gl = [{"game_id": g, "tip_utc": t, "game_date_et": d} for g, d, t, *_ in games]
    dates = {g: d for g, d, *_ in games}
    cal_p = os.path.join(ROOT, "models", "calibration_beta_mkt.json")
    cal = json.load(open(cal_p)) if os.path.exists(cal_p) else None
    TW.OOS_FROM = "2026-10-01"
    PC, GC = {}, {}
    for k, m in M.items():
        try:
            PC[k], GC[k], _ = V.collect(k, m, games, boxes)
        except Exception as e:  # noqa: BLE001
            print("collect failed", k, e)
    res = {"generated_at": V.NOW[:19] + "Z", "rule": __doc__.split("\n\n")[0].strip(), "shadows": {}, "ou_diagnosis": {}}
    cp = {(r["gid"], r["pid"]): r for r in PC["CHAMPION"]}
    cg = {g["gid"]: g for g in GC["CHAMPION"]}
    for k in PC:
        if k == "CHAMPION":
            continue
        common = {r["gid"] for r in PC[k]} & {r["gid"] for r in PC["CHAMPION"]}
        if len(common) < 5:
            res["shadows"][k] = {"games": len(common)}
            continue
        blk = {"games": len(common), "dates": [min(dates[g] for g in common), max(dates[g] for g in common)], "players": {}, "game": {}}
        for mk in MKTS:
            dm, dc, cov = defaultdict(list), defaultdict(list), [0, 0, 0]
            for r in PC[k]:
                c = cp.get((r["gid"], r["pid"]))
                if r["gid"] not in common or not c or not r["played"] or mk not in r["m"] or mk not in c["m"]:
                    continue
                a, b = r["m"][mk], c["m"][mk]
                dm[r["gid"]].append(abs(a["pred"] - a["act"]) - abs(b["pred"] - b["act"]))
                if a.get("crps") is not None and b.get("crps") is not None:
                    dc[r["gid"]].append(a["crps"] - b["crps"])
                if a.get("p10") is not None and b.get("p10") is not None:
                    cov[0] += 1; cov[1] += a["p10"] <= a["act"] <= a["p90"]; cov[2] += b["p10"] <= b["act"] <= b["p90"]
            blk["players"][mk] = {"mae": paired(dm), "crps": paired(dc), "cov80": [_r(cov[1] / cov[0]), _r(cov[2] / cov[0])] if cov[0] else None}
        for mk in ("TOTAL", "MARGIN", "HOME_PTS", "AWAY_PTS"):
            dm, dc = defaultdict(list), defaultdict(list)
            for g in GC[k]:
                c = cg.get(g["gid"])
                if g["gid"] not in common or not c or mk not in g["m"] or mk not in c["m"]:
                    continue
                a, b = g["m"][mk], c["m"][mk]
                dm[g["gid"]].append(abs(a["pred"] - a["act"]) - abs(b["pred"] - b["act"]))
                if a.get("crps") is not None and b.get("crps") is not None:
                    dc[g["gid"]].append(a["crps"] - b["crps"])
            blk["game"][mk] = {"mae": paired(dm), "crps": paired(dc)}
        bw = {g["gid"]: [(g["p_home_win"] - g["home_win"]) ** 2 - (cg[g["gid"]]["p_home_win"] - g["home_win"]) ** 2]
              for g in GC[k] if g["gid"] in common and g["gid"] in cg and g["p_home_win"] is not None and cg[g["gid"]]["p_home_win"] is not None}
        blk["game"]["p_home_win_brier"] = paired(bw)
        try:
            rows = line_rows(M, k, gl, boxes, cal)
            Lg, Bg = defaultdict(list), defaultdict(list)
            for r in rows:
                if k in r["p"] and "CHAMPION" in r["p"]:
                    Lg[r["gid"]].append(ll(r["p"][k]["q"], r["y"]) - ll(r["p"]["CHAMPION"]["q"], r["y"]))
                    Bg[r["gid"]].append((r["p"][k]["q"] - r["y"]) ** 2 - (r["p"]["CHAMPION"]["q"] - r["y"]) ** 2)
            blk["real_lines"] = {"n": sum(len(v) for v in Lg.values()), "logloss": paired(Lg), "brier": paired(Bg)}
            if k == "STACK_V14_USAGE":
                res["ou_diagnosis"]["V14"] = ou_diagnosis(rows, k, dates)
                res["ou_diagnosis"]["CHAMPION_same_rows"] = ou_diagnosis(rows, "CHAMPION", dates)
        except Exception as e:  # noqa: BLE001
            blk["real_lines"] = {"error": repr(e)[:300]}
        res["shadows"][k] = blk
        print(k, blk["games"], json.dumps({mk: (blk["players"][mk]["mae"] or {}).get("diff") for mk in MKTS}),
              (blk.get("real_lines") or {}).get("logloss"), flush=True)
    try:
        rows = line_rows(M, "CHAMPION", gl, boxes, cal)
        res["ou_diagnosis"]["CHAMPION_all"] = ou_diagnosis(rows, "CHAMPION", dates)
    except Exception as e:  # noqa: BLE001
        res["ou_diagnosis"]["CHAMPION_all"] = {"error": repr(e)[:300]}
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    json.dump(res, open(path, "w"), indent=1, default=str)
    print(json.dumps(res["ou_diagnosis"], default=str)[:3000])


if __name__ == "__main__":
    main(sys.argv[1])
