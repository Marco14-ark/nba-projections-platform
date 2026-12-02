"""V41 prospective test of rule A2 (shadow STACK_V16_A2_STARTERS) vs the Champion. Read-only; aggregates only.

Pre-registered (2 dic 2026, before any prospective result):
  sample      team-games WITHOUT a confirmed official five in the Champion's last pregame snapshot, real starters known
              (official box or verified post-game five), both models frozen before tip, game dates from the shadow's
              first snapshot on.
  success     starter accuracy >= Champion + 1 pp, game-clustered 95% CI of the paired difference above 0, perfect
              fives not fewer, AND minutes and PTS mean |error| not worse (paired CI upper bound <= +0.10), with >= 30
              games. Fewer games -> PENDING. Nothing is promoted automatically.
  python scripts/eval/a2_compare.py OUT.json"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts", "eval"))
from starters_audit import audit  # noqa: E402
from nba_platform.results.finals import final_boxes  # noqa: E402
from nba_platform.results.three_way import Model, _actual, _boot  # noqa: E402

D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")
SHADOW = "STACK_V16_A2_STARTERS"
MIN_GAMES, PP, NOT_WORSE = 30, 0.01, 0.10


def compare(D=D):
    sdb = os.path.join(D, "live", f"shadow_{SHADOW}.db")
    if not os.path.exists(sdb):
        return {"status": "PENDING", "reason": "shadow sin base de datos todavía"}
    first = sqlite3.connect(f"file:{sdb}?mode=ro", uri=True).execute("SELECT MIN(created_at) FROM forecast_snapshots").fetchone()[0]
    if not first:
        return {"status": "PENDING", "reason": "shadow sin snapshots todavía"}
    rc = {(r["game_id"], r["team"]): r for r in audit(D) if r["is_last"]}
    rs = {(r["game_id"], r["team"]): r for r in audit(D, sdb) if r["is_last"]}
    keys = [k for k in rc if k in rs and not rc[k]["confirmed"] and rc[k]["date"] >= first[:10]
            and rs[k]["snapshot_created_at"] >= first]
    out = {"shadow": SHADOW, "since": first, "rule": __doc__.split("\n\n")[1].strip(), "team_games": len(keys),
           "games": len({k[0] for k in keys})}
    if not keys:
        out["status"] = "PENDING"
        return out
    acc = lambda R: sum(R[k]["correct"] for k in keys) / (5 * len(keys))
    d = defaultdict(list)
    for k in keys:
        d[k[0]].append((rs[k]["correct"] - rc[k]["correct"]) / 5)
    diff = sum(x for v in d.values() for x in v) / len(keys)
    out["starters"] = {"champion": round(acc(rc), 4), "a2": round(acc(rs), 4), "diff": round(diff, 4), "ci95": _boot(d),
                       "perfect": {"champion": sum(rc[k]["correct"] == 5 for k in keys), "a2": sum(rs[k]["correct"] == 5 for k in keys)}}
    # minutes and points of every player who played in those games (same observations for both models)
    mc = Model(sqlite3.connect(f"file:{os.path.join(D, 'live', 'prospective.db')}?mode=ro", uri=True))
    ms = Model(sqlite3.connect(f"file:{sdb}?mode=ro", uri=True))
    boxes = final_boxes(D)
    tips = dict(mc.c.execute("SELECT game_id, tip_utc FROM games"))
    pair = {"MIN": defaultdict(list), "PTS": defaultdict(list)}
    for gid in {k[0] for k in keys}:
        b = boxes.get(gid)
        sc, ss = mc.snapshot_before(gid, tips[gid]), ms.snapshot_before(gid, tips[gid])
        if not (b and sc and ss):
            continue
        pc, ps = mc.proj(sc)[0], ms.proj(ss)[0]
        for side in ("homeTeam", "awayTeam"):
            for p in b[side]["players"]:
                pid, st = f"P{p['personId']}", p.get("statistics") or {}
                if str(p.get("played")) != "1":
                    continue
                for mk in pair:
                    a = _actual(st, mk)
                    if a is None or (pid, mk) not in pc or (pid, mk) not in ps:
                        continue
                    pair[mk][gid].append(abs(ps[(pid, mk)][0] - a) - abs(pc[(pid, mk)][0] - a))
    out["paired_abs_error_a2_minus_champion"] = {mk: {"diff": round(sum(x for v in dd.values() for x in v) / max(1, sum(len(v) for v in dd.values())), 4),
                                                      "ci95": _boot(dd), "n": sum(len(v) for v in dd.values())} for mk, dd in pair.items()}
    ng = out["games"]
    ci = out["starters"]["ci95"]
    ok = (ng >= MIN_GAMES and diff >= PP and ci and ci[0] > 0 and out["starters"]["perfect"]["a2"] >= out["starters"]["perfect"]["champion"]
          and all((v["ci95"] or [0, 1])[1] <= NOT_WORSE for v in out["paired_abs_error_a2_minus_champion"].values()))
    out["status"] = "PENDING" if ng < MIN_GAMES else ("MEETS_CRITERIA" if ok else "DOES_NOT_MEET_CRITERIA")
    out["games_needed"] = max(0, MIN_GAMES - ng)
    return out


if __name__ == "__main__":
    res = compare()
    json.dump(res, open(sys.argv[1], "w"), indent=1, default=str)
    print(json.dumps(res, indent=1, default=str)[:3000])
