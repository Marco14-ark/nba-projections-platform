"""UNRECORDED forecast (owner request): the same full simulation for a game that could not be frozen before tip.

  python scripts/eval/unrecorded_forecast.py CAPTURE.json(.gz) GAME_ID OUT.json

Runs scripts/live_forecast.py with --now = the capture time (information available BEFORE tip only) for the Champion
and V14, each into a THROWAWAY copy of its database in a temp folder. Nothing is written to the production state, the
ledger or the public page; the result is NOT a pregame snapshot, is never settled and never enters any evaluation."""
from __future__ import annotations

import gzip
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")
STACKS = {"CHAMPION": ("prospective.db", []),
          "V14": ("shadow_STACK_V14_USAGE.db", ["--stack", "STACK_V14_USAGE", "--minutes-cfg", "{}",
                                                 "--rates-cfg", json.dumps({"k_use": 50.0, "hl_use_games": 20.0}), "--joint-cfg", "{}"])}


def main(cap_path, gid, out_path):
    tmp = tempfile.mkdtemp()
    cap = json.load(gzip.open(cap_path, "rt") if cap_path.endswith(".gz") else open(cap_path))
    bp = os.path.join(tmp, "bundle.json")
    json.dump(cap, open(bp, "w"))
    row = next(g for g in cap["schedule"] if g["gameId"] == gid)
    res = {"game_id": gid, "status": "UNRECORDED — no es un snapshot pregame, no se publica ni se evalúa",
           "information_as_of": cap["captured_at"], "tip_utc": row["t"], "teams": f"{row.get('at')} @ {row.get('ht')}",
           "injury_report": cap.get("injury_pdf_url"), "models": {}}
    for name, (dbf, extra) in STACKS.items():
        db = os.path.join(tmp, dbf)
        shutil.copy(os.path.join(D, "live", dbf), db)
        r = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "live_forecast.py"), bp, db, "--now", cap["captured_at"],
                            "--dates", row["t"][:10] if row["t"][11:13] >= "05" else _prev(row["t"][:10]), *extra],
                           capture_output=True, text=True, env={**os.environ, "NBA_CODE_DIR": ROOT})
        c = sqlite3.connect(db)
        snap = c.execute("SELECT snapshot_id, created_at FROM forecast_snapshots WHERE game_id=? ORDER BY created_at DESC LIMIT 1", (gid,)).fetchone()
        if not snap:
            res["models"][name] = {"error": (r.stderr or r.stdout)[-1500:]}
            continue
        sid = snap[0]
        gm = json.loads(c.execute("SELECT payload FROM game_market_forecasts WHERE snapshot_id=?", (sid,)).fetchone()[0])
        lab = next(iter(gm))
        m = gm[lab]["markets"]
        keep = ("projected_home", "projected_away", "p_home_win", "p_away_win", "fair_ml_home", "fair_ml_away", "model_fair_spread_home",
                "model_fair_total", "p_overtime")
        game = {k: m.get(k) for k in keep}
        for k in ("total", "margin", "team_total_home", "team_total_away"):
            v = m.get(k) or {}
            game[k] = {x: v.get(x) for x in ("mean", "p10", "p50", "p90") if x in v}
        names = dict(c.execute("SELECT player_id, full_name FROM players"))
        plab = c.execute("SELECT DISTINCT scenario FROM prop_forecasts WHERE snapshot_id=?", (sid,)).fetchall()
        sc = "BASE" if ("BASE",) in plab else (plab[0][0] if plab else None)
        props = {}
        for pid, tid, mk, mean, p10, p90, mins, pdnp in c.execute(
                "SELECT player_id, team_id, market, mean, p10, p90, minutes_mean, p_dnp FROM prop_forecasts WHERE snapshot_id=? AND scenario=?", (sid, sc)):
            p = props.setdefault(pid, {"player": names.get(pid, pid), "team_id": tid, "min": round(mins or 0, 1), "p_dnp": round(pdnp or 0, 3)})
            if mk in ("PTS", "REB", "AST", "3PM", "PRA"):
                p[mk] = [round(mean, 1), round(p10), round(p90)]
        res["models"][name] = {"snapshot_scratch": sid, "scenario": lab, "n_sims": c.execute("SELECT n_sims FROM forecast_snapshots WHERE snapshot_id=?", (sid,)).fetchone()[0],
                               "game": game, "players": sorted(props.values(), key=lambda x: -x["min"])}
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    json.dump(res, open(out_path, "w"), indent=1, default=str)
    print(json.dumps({k: (v.get("game") if isinstance(v, dict) else v) for k, v in res["models"].items()}, default=str)[:1500])
    shutil.rmtree(tmp, ignore_errors=True)


def _prev(d):
    from datetime import date, timedelta
    return (date.fromisoformat(d) - timedelta(days=1)).isoformat()


if __name__ == "__main__":
    main(*sys.argv[1:4])
