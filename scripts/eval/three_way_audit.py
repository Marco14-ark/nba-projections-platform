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


def divergences(tw, thr=3.0):
    """Top-scorer rows where V15 and the Champion differ by more than thr points: minutes, scenario and rates of both."""
    import numpy as np
    from nba_platform.db.store import Store
    from nba_platform.pipeline.autopilot import load_frames
    from nba_platform.sim.rates import OpportunityRates, RatesConfig
    from nba_platform.results.three_way import MODELS, Model
    from nba_platform.results.prospective_eval import _db
    rows = [r for r in (tw.get("top_scorers") or {}).get("rows", []) if r["proj"].get("V15") is not None and r["proj"].get("CHAMPION") is not None
            and abs(r["proj"]["V15"] - r["proj"]["CHAMPION"]) > thr]
    if not rows:
        return []
    st = Store(os.path.join(D, "live", "prospective.db"))
    names = {r["full_name"]: r["player_id"] for r in st.q("SELECT player_id, full_name FROM players")}
    M = {k: Model(_db(D, v)) for k, v in MODELS.items()}
    tips = {r["game_id"]: r["tip_utc"] for r in st.q("SELECT game_id, tip_utc FROM games")}
    out, cache = [], {}
    for r in rows:
        pid, d = names.get(r["player"]), r["date"]
        if d not in cache:
            logs, games = load_frames(st, d)
            cache[d] = (logs, OpportunityRates(logs, games, d), OpportunityRates(logs, games, d, RatesConfig(pbp_estimate=True)))
        logs, rc, rv = cache[d]
        snap = {}
        for k, m in M.items():
            sid = m.snapshot_before(r["game_id"], tips[r["game_id"]])
            pj = m.proj(sid)[0] if sid else {}
            snap[k] = {"snapshot": sid, "label": m.label(sid) if sid else None, "min": (pj.get((pid, "MIN")) or (None,))[0],
                       **{mk: (pj.get((pid, mk)) or (None,))[0] for mk in ("PTS", "FGA", "FTA", "3PA")}}
        keys = ["use", "f_fga", "f_trip", "p3", "pct3", "pctrim", "pctmid", "games"]
        rate = {lab: ({k: round(float(R.P.loc[pid, k]), 4) for k in keys} if pid in R.P.index else "unknown") for lab, R in (("champion", rc), ("v15", rv))}
        lg = logs[(logs.player_id == pid) & (logs.game_date_et >= "2026-11-15")]
        recent = [{c: (None if (isinstance(v, float) and np.isnan(v)) else v) for c, v in x.items()} for x in
                  lg[["game_id", "game_date_et", "played", "minutes", "pts", "fga", "fta", "tov", "source"]].to_dict("records")]
        out.append({"player": r["player"], "game_id": r["game_id"], "proj": r["proj"], "snapshots": snap, "rates": rate,
                    "league_use": {"champion": round(float(rc.L["use"]), 4), "v15": round(float(rv.L["use"]), 4)}, "recent_logs": recent})
    return out


def coverage():
    """Every game since OOS_FROM: final box, and each model's first/last snapshot vs tip (why a game is in or out)."""
    from nba_platform.results.three_way import MODELS, OOS_FROM, Model
    from nba_platform.results.prospective_eval import _db
    fb = final_boxes(D)
    M = {k: Model(c) for k, c in ((k, _db(D, v)) for k, v in MODELS.items()) if c is not None}
    P = sqlite3.connect(f"file:{os.path.join(D, 'live', 'prospective.db')}?mode=ro", uri=True)
    out = []
    for gid, tip, d, st in P.execute("SELECT game_id, tip_utc, game_date_et, status FROM games WHERE game_date_et >= ? AND tip_utc < ? ORDER BY tip_utc",
                                     (OOS_FROM, datetime.now(timezone.utc).isoformat())):
        b = fb.get(gid)
        row = {"game_id": gid, "date": d, "tip": tip, "status": st, "final_box": bool(b), "box_source": (b.get("_source") or "NBA_OFFICIAL") if b else None}
        for k, m in M.items():
            s_ = m.snaps.get(gid) or []
            row[k] = {"n": len(s_), "first": s_[0][0] if s_ else None, "pregame": m.snapshot_before(gid, tip) is not None}
        out.append(row)
    P.close()
    return out


def main(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    res = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "data_check": data_check(),
           "three_way": evaluate(D, detail=True), "coverage": coverage()}
    res["v15_divergences"] = divergences(res["three_way"])
    json.dump(res, open(path, "w"), indent=1, default=lambda o: o.item() if hasattr(o, "item") else str(o))
    tw = res["three_way"]
    print(json.dumps(res["v15_divergences"], indent=1, default=str)[:6000])
    print(json.dumps({"data_check": res["data_check"], "games": tw.get("games"), "status": tw.get("status"),
                      "lines": {k: v for k, v in (tw.get("lines") or {}).items() if k != "markets"}}, indent=1, default=str))


if __name__ == "__main__":
    main(sys.argv[1])
