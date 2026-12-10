"""V50 prospective test of STACK_V18_ROLE (V14 + role-band rate priors) vs V14, the main experimental model.
Read-only; aggregates only.

Pre-registered (2026-12-10, before the shadow produced any snapshot):
  sample   NBA games dated from the shadow's first snapshot on, whose tip has passed and whose final box is known; each
           model scored on its OWN last snapshot created before tip; players who played and are projected by both.
  success  with >= 30 NBA games:
             PTS and PRA mean |error| difference (V18 - V14): game-clustered 95% CI upper bound < 0, AND
             FGA, FTA, 3PA, REB, AST and MIN mean |error| difference: CI upper bound <= +0.02, AND
             game total mean |error| difference: CI upper bound <= +0.25 points.
           Fewer games -> PENDING. Nothing is promoted automatically (a MEETS_CRITERIA result needs the owner's approval).
  Walk-forward evidence that motivated it (rates only, given real on-court opportunity, 254 games, 5,545 player-games,
  2026-11-01..12-08): PTS MAE -0.0088 [-0.0163, -0.0010], FGA -0.0038, FTA -0.0059, AST -0.0090, 3PA +0.0015 [+0.0004, +0.0026].
  python scripts/eval/v18_compare.py OUT.json"""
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
from nba_platform.results.finals import final_boxes  # noqa: E402
from nba_platform.results.three_way import Model, _actual, _boot  # noqa: E402

D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")
SHADOW = "STACK_V18_ROLE"
REF_DB = "shadow_STACK_V14_USAGE.db"          # reference: V14 (main experimental)
MIN_GAMES = 30
MUST_IMPROVE, NOT_WORSE, TOTAL_NOT_WORSE = ("PTS", "PRA"), ("FGA", "FTA", "3PA", "REB", "AST", "MIN"), 0.25


def _r(x, k=4):
    return None if x is None or not np.isfinite(x) else round(float(x), k)


def total_mean(m, sid):
    row = m.c.execute("SELECT payload FROM game_market_forecasts WHERE snapshot_id=?", (sid,)).fetchone()
    if not row:
        return None
    pl = json.loads(row[0])
    blk = (pl.get(m.label(sid)) or pl.get("MIX") or (next(iter(pl.values())) if pl else {})) or {}
    return ((blk.get("markets") or {}).get("total") or {}).get("mean")


def compare(D=D):
    sdb = os.path.join(D, "live", f"shadow_{SHADOW}.db")
    if not os.path.exists(sdb):
        return {"status": "PENDING", "reason": "shadow sin base de datos todavía", "games": 0, "games_needed": MIN_GAMES}
    S = Model(sqlite3.connect(f"file:{sdb}?mode=ro", uri=True))
    first = min((s[0][0] for s in S.snaps.values() if s), default=None)
    if not first:
        return {"status": "PENDING", "reason": "shadow sin snapshots todavía", "games": 0, "games_needed": MIN_GAMES}
    C = Model(sqlite3.connect(f"file:{os.path.join(D, 'live', REF_DB)}?mode=ro", uri=True))
    boxes = final_boxes(D)
    now = datetime.now(timezone.utc).isoformat()
    games = C.c.execute("SELECT game_id, tip_utc FROM games WHERE game_date_et >= ? AND tip_utc < ?", (first[:10], now)).fetchall()
    per = {mk: defaultdict(list) for mk in MUST_IMPROVE + NOT_WORSE}
    err = {mk: {"c": [], "s": []} for mk in per}
    tot, tot_e = defaultdict(list), {"c": [], "s": []}
    used = set()
    for gid, tip in games:
        b = boxes.get(gid)
        sc, ss = C.snapshot_before(gid, tip), S.snapshot_before(gid, tip)
        if not (b and sc and ss):
            continue
        used.add(gid)
        pc, ps = C.proj(sc)[0], S.proj(ss)[0]
        for side in ("homeTeam", "awayTeam"):
            for p in b[side]["players"]:
                if str(p.get("played")) != "1":
                    continue
                pid, st = f"P{p['personId']}", p.get("statistics") or {}
                for mk in per:
                    a = _actual(st, mk)
                    if a is None or (pid, mk) not in pc or (pid, mk) not in ps or pc[(pid, mk)][0] is None or ps[(pid, mk)][0] is None:
                        continue
                    ec, es = abs(pc[(pid, mk)][0] - a), abs(ps[(pid, mk)][0] - a)
                    per[mk][gid].append(es - ec)
                    err[mk]["c"].append(ec); err[mk]["s"].append(es)
        tc, ts = total_mean(C, sc), total_mean(S, ss)
        y = sum(float(t.get("score") or 0) for t in (b["homeTeam"], b["awayTeam"]))
        if tc is not None and ts is not None and y > 0:
            tot[gid].append(abs(ts - y) - abs(tc - y))
            tot_e["c"].append(tc - y); tot_e["s"].append(ts - y)
    out = {"shadow": SHADOW, "since": first, "rule": __doc__.split("\n\n")[1].strip(), "games": len(used), "markets": {}}
    ok = True
    for mk, dd in per.items():
        v = [x for xs in dd.values() for x in xs]
        ci = _boot(dd)
        out["markets"][mk] = {"n": len(v), "v14_mae": _r(np.mean(err[mk]["c"]), 3) if v else None, "v18_mae": _r(np.mean(err[mk]["s"]), 3) if v else None,
                              "diff": _r(np.mean(v)) if v else None, "ci95": ci}
        if mk in MUST_IMPROVE:
            ok = ok and ci is not None and ci[1] < 0
        else:
            ok = ok and ci is not None and ci[1] <= 0.02
    tci = _boot(tot)
    out["total"] = {"games": len(tot), "v14_mae": _r(np.mean(np.abs(tot_e["c"])), 2) if tot else None, "v18_mae": _r(np.mean(np.abs(tot_e["s"])), 2) if tot else None,
                    "v14_bias": _r(np.mean(tot_e["c"]), 2) if tot else None, "v18_bias": _r(np.mean(tot_e["s"]), 2) if tot else None,
                    "diff": _r(np.mean([x[0] for x in tot.values()]), 3) if tot else None, "ci95": tci}
    ok = ok and tci is not None and tci[1] <= TOTAL_NOT_WORSE
    n = out["games"]
    out["status"] = "PENDING" if n < MIN_GAMES else ("MEETS_CRITERIA" if ok else "DOES_NOT_MEET_CRITERIA")
    out["games_needed"] = max(0, MIN_GAMES - n)
    return out


if __name__ == "__main__":
    res = compare()
    os.makedirs(os.path.dirname(os.path.abspath(sys.argv[1])), exist_ok=True)
    json.dump(res, open(sys.argv[1], "w"), indent=1, default=str)
    print(json.dumps({k: res.get(k) for k in ("status", "games", "games_needed")}))
