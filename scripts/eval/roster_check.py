"""Read-only roster check for upcoming games: players who PLAYED for each team in its verified games since 2026-11-28
(official or verified box) but are missing from the Champion's latest pregame snapshot of the team's next game (neither
projected nor listed OUT). Also: players projected who last played for ANOTHER team.  python scripts/eval/roster_check.py OUT.json"""
import json, os, sqlite3, sys
from datetime import datetime, timezone
D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")
P = sqlite3.connect(f"file:{os.path.join(D, 'live', 'prospective.db')}?mode=ro", uri=True)
now = datetime.now(timezone.utc).isoformat()
names = dict(P.execute("SELECT player_id, full_name FROM players"))
tri = dict(P.execute("SELECT team_id, tricode FROM teams"))
out = []
for gid, tip, h, a in P.execute("SELECT game_id, tip_utc, home_team_id, away_team_id FROM games WHERE tip_utc > ? ORDER BY tip_utc LIMIT 12", (now,)).fetchall():
    snap = P.execute("SELECT snapshot_id, context, created_at FROM forecast_snapshots WHERE game_id=? ORDER BY created_at DESC LIMIT 1", (gid,)).fetchone()
    if not snap:
        out.append({"game_id": gid, "error": "no snapshot"}); continue
    sid, ctx, ca = snap
    ctx = json.loads(ctx)
    proj = {r[0]: r[1] for r in P.execute("SELECT DISTINCT player_id, team_id FROM minutes_forecasts WHERE snapshot_id=?", (sid,))}
    for side, tid in (("home", h), ("away", a)):
        listed = set(((ctx.get(side) or {}).get("out")) or []) | set((((ctx.get("statuses") or {}).get(side)) or {}))
        recent = {r[0]: r[1] for r in P.execute("SELECT player_id, MAX(game_date_et) FROM player_game_logs WHERE team_id=? AND played=1 AND game_date_et >= '2026-11-28' GROUP BY player_id", (tid,))}
        missing = [{"player": names.get(p, p), "last_played": d} for p, d in recent.items() if p not in proj and p not in listed]
        other = []
        for p, t in proj.items():
            if t != tid:
                continue
            lt = P.execute("SELECT team_id, MAX(game_date_et) FROM player_game_logs WHERE player_id=? AND played=1", (p,)).fetchone()
            if lt and lt[0] and lt[0] != tid:
                other.append({"player": names.get(p, p), "last_team": tri.get(lt[0], lt[0]), "date": lt[1]})
        out.append({"game_id": gid, "tip": tip, "team": tri.get(tid, tid), "snapshot_at": ca, "projected": sum(1 for t in proj.values() if t == tid),
                    "played_recently_but_missing": missing, "projected_but_last_played_elsewhere": other})
os.makedirs(os.path.dirname(os.path.abspath(sys.argv[1])), exist_ok=True)
json.dump(out, open(sys.argv[1], "w"), indent=1)
print(json.dumps(out, indent=1)[:6000])
