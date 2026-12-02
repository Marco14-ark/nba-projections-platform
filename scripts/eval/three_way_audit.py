"""V30 research audit (read-only, runs in the research-audit workflow on the decrypted state).

  python scripts/eval/three_way_audit.py OUT.json            (env NBA_DATA_DIR)

1. data_check: FTA still missing in the verified alternate boxes / alt logs, and which recovered games the V15 rates
   estimate for each forecast date (same code path as the shadow), plus V15 snapshots frozen after the recovery.
2. three_way: nba_platform.results.three_way.evaluate with per-player rows (top scorers incl. the line the page showed).
The output is a private workflow artifact (14-day retention); the public page only gets the aggregate block."""
from __future__ import annotations

import json
import os
import sqlite3
import sys
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from nba_platform.results.finals import final_boxes  # noqa: E402
from nba_platform.results.three_way import evaluate  # noqa: E402

D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")


def data_check():
    out = {}
    fb = final_boxes(D)
    miss = {}
    for gid, b in fb.items():
        if (b.get("_source") or "NBA_OFFICIAL") == "NBA_OFFICIAL":
            continue
        n = sum(1 for s in ("homeTeam", "awayTeam") for p in b[s]["players"]
                if str(p.get("played")) == "1" and (p.get("statistics") or {}).get("freeThrowsAttempted") is None)
        if n:
            miss[gid] = n
    out["alt_boxes"] = {"verified_alt_games": sum(1 for b in fb.values() if (b.get("_source") or "NBA_OFFICIAL") != "NBA_OFFICIAL"),
                        "games_with_missing_fta": miss}
    ar = os.path.join(D, "odds", "alt_results.db")
    if os.path.exists(ar):
        c = sqlite3.connect(f"file:{ar}?mode=ro", uri=True)
        try:
            out["supplements"] = [{"game_id": g, "added_at": a} for g, a in c.execute("SELECT game_id, added_at FROM alt_box_supplements ORDER BY added_at")]
        except sqlite3.Error as e:
            out["supplements"] = str(e)
        c.close()
    from nba_platform.db.store import Store
    from nba_platform.pipeline.autopilot import load_frames
    from nba_platform.sim.pbp_estimate import estimate_missing
    st = Store(os.path.join(D, "live", "prospective.db"))
    alt = st.q("""SELECT game_id, COUNT(*) n, SUM(fta IS NULL) n_fta_null FROM player_game_logs
                  WHERE source IS NOT NULL AND played=1 GROUP BY game_id ORDER BY game_id""")
    out["alt_logs"] = {"games": len(alt), "games_with_fta_null": {r["game_id"]: r["n_fta_null"] for r in alt if r["n_fta_null"]}}
    today = datetime.now(timezone.utc).date()
    est = {}
    for k in range(-2, 2):
        d = (today + timedelta(days=k)).isoformat()
        logs, games = load_frames(st, d)
        _, _, ids = estimate_missing(logs, games[games["game_date_et"] < d])
        alt_before = sorted({r["game_id"] for r in alt} & set(logs["game_id"]))
        est[d] = {"alt_games_before": len(alt_before), "estimated": len(ids), "not_estimated": sorted(set(alt_before) - set(ids))}
    out["v15_estimated_by_forecast_date"] = est
    st.conn.close()
    v15 = os.path.join(D, "live", "shadow_STACK_V15_EST_RATES.db")
    if os.path.exists(v15):
        c = sqlite3.connect(f"file:{v15}?mode=ro", uri=True)
        out["v15_snapshots"] = [{"game_date": d, "snapshots": n, "first": a, "last": b} for d, n, a, b in c.execute(
            """SELECT g.game_date_et, COUNT(*), MIN(s.created_at), MAX(s.created_at) FROM forecast_snapshots s
               JOIN games g ON g.game_id=s.game_id GROUP BY g.game_date_et ORDER BY g.game_date_et""")]
        c.close()
    return out


def main(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    res = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "data_check": data_check(),
           "three_way": evaluate(D, detail=True)}
    json.dump(res, open(path, "w"), indent=1, default=lambda o: o.item() if hasattr(o, "item") else str(o))
    tw = res["three_way"]
    print(json.dumps({"data_check": res["data_check"], "games": tw.get("games"), "status": tw.get("status"),
                      "lines": {k: v for k, v in (tw.get("lines") or {}).items() if k != "markets"}}, indent=1, default=str))


if __name__ == "__main__":
    main(sys.argv[1])
