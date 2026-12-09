"""V49: settlement status of every published pregame snapshot of a date range (read-only).

For each game, model DB and component: the publication (SINGLE / MIXTURE / CONDITIONAL), whether settlement rows exist,
their settle_method, and whether an official box score is archived. Unsettled published snapshots of finished games are
listed with the reason the results cycle recorded (if any).

  python scripts/eval/settlement_check.py OUT.json --from 2026-11-29 --to 2026-11-29"""
from __future__ import annotations

import json
import os
import sqlite3
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from nba_platform.results.finals import final_boxes  # noqa: E402

D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")


def check(path, d0, d1):
    boxes = final_boxes(D)
    live = os.path.join(D, "live")
    dbs = {"CHAMPION": "prospective.db", **{f[7:-3]: f for f in sorted(os.listdir(live)) if f.startswith("shadow_") and f.endswith(".db")}}
    out = {"from": d0, "to": d1, "models": {}}
    for name, f in dbs.items():
        c = sqlite3.connect(f"file:{os.path.join(live, f)}?mode=ro", uri=True)
        games = c.execute("SELECT game_id, tip_utc, status, home_score, away_score FROM games WHERE game_date_et BETWEEN ? AND ? ORDER BY tip_utc", (d0, d1)).fetchall()
        rows = []
        for gid, tip, status, hs, as_ in games:
            snap = c.execute("SELECT snapshot_id, created_at FROM forecast_snapshots WHERE game_id=? AND created_at < ? ORDER BY created_at DESC LIMIT 1", (gid, tip)).fetchone()
            if not snap:
                rows.append({"game_id": gid, "pregame_snapshot": None})
                continue
            pubs = c.execute("SELECT component, publication FROM forecast_publications WHERE snapshot_id=?", (snap[0],)).fetchall()
            st = c.execute("SELECT component, settle_method, COUNT(*) FROM settlements WHERE game_id=? GROUP BY component, settle_method", (gid,)).fetchall()
            rows.append({"game_id": gid, "tip": tip, "game_status": status, "score": [hs, as_], "official_box": gid in boxes and boxes[gid].get("_source", "official") == "official",
                         "box_available": gid in boxes, "snapshot": snap[0], "publications": sorted({f"{a}:{b}" for a, b in pubs}),
                         "settlements": [{"component": a, "method": b, "rows": n} for a, b, n in st], "settled": bool(st)})
        out["models"][name] = {"games": len(rows), "settled": sum(1 for r in rows if r.get("settled")),
                               "unsettled": [r for r in rows if r.get("pregame_snapshot", 1) is not None and not r.get("settled")], "rows": rows}
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    json.dump(out, open(path, "w"), indent=1, default=str)
    print(json.dumps({k: {"games": v["games"], "settled": v["settled"], "unsettled": [(u["game_id"], u.get("publications")) for u in v["unsettled"]]}
                      for k, v in out["models"].items()}, default=str))


if __name__ == "__main__":
    a = sys.argv
    check(a[1], a[a.index("--from") + 1] if "--from" in a else "2026-11-29", a[a.index("--to") + 1] if "--to" in a else "2026-11-29")
