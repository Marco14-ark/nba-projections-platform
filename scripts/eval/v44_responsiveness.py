"""V44: do the PUBLIC (Champion) projections react to new pregame information? (read-only; research-audit 'v44').

For every game since FROM, the Champion's snapshots in time order (each one frozen before tip). For each consecutive
pair: which input components of the hash tree changed (ROSTER, INJURY, STARTERS, MODEL, ...), which players changed
official status, and how much the projection moved (largest |delta PTS mean| of a player, sum of |delta minutes| / 2,
team points, total, margin). Evaluations that found nothing new (job_runs SKIPPED) are counted per game.
This separates "the model does not move because its inputs did not change" from "the pipeline did not update".

Also: data freshness of the statistical inputs - last game date with play-by-play derived fields (needed by the
Champion's opportunity rates, which drop games without them) vs last game date with box-score rows."""
from __future__ import annotations

import json
import os
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from nba_platform.results.three_way import Model  # noqa: E402

D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")
FROM = "2026-11-20"
NOW = datetime.now(timezone.utc)


def _r(x, k=2):
    return None if x is None or not np.isfinite(x) else round(float(x), k)


def snap_view(P, M, sid):
    lab = M.label(sid)
    pts, mins, team = {}, {}, {}
    for pid, tid, mk, mean, mm in P.execute("SELECT player_id, team_id, market, mean, minutes_mean FROM prop_forecasts "
                                            "WHERE snapshot_id=? AND scenario=? AND market='PTS'", (sid, lab)):
        pts[pid], mins[pid], team[pid] = mean or 0.0, mm or 0.0, tid
    pl = json.loads((P.execute("SELECT payload FROM game_market_forecasts WHERE snapshot_id=?", (sid,)).fetchone() or ["{}"])[0])
    blk = ((pl.get(lab) or pl.get("MIX") or (next(iter(pl.values())) if pl else {})) or {}).get("markets") or {}
    h, ctx = P.execute("SELECT hashes, context FROM forecast_snapshots WHERE snapshot_id=?", (sid,)).fetchone()
    h, ctx = json.loads(h), json.loads(ctx)
    st = {**((ctx.get("statuses") or {}).get("home") or {}), **((ctx.get("statuses") or {}).get("away") or {})}
    comps = {k: h.get(k) for k in ("ROSTER", "INJURY", "STARTERS", "MODEL") if k in h}      # input layers only
    return {"pts": pts, "min": mins, "team": team, "home": blk.get("projected_home"), "away": blk.get("projected_away"),
            "total": (blk.get("total") or {}).get("mean"), "margin": (blk.get("margin") or {}).get("mean"), "status": st,
            "comps": comps, "conf": ctx.get("confirmed_starters") or {}}


def main(path):
    P = sqlite3.connect(f"file:{os.path.join(D, 'live', 'prospective.db')}?mode=ro", uri=True)
    M = Model(P)
    names = dict(P.execute("SELECT player_id, full_name FROM players"))
    tri = dict(P.execute("SELECT team_id, tricode FROM teams"))
    games = P.execute("SELECT game_id, game_date_et, tip_utc FROM games WHERE game_date_et >= ? AND tip_utc < ? ORDER BY tip_utc",
                      (FROM, NOW.isoformat())).fetchall()
    pairs, per_game, examples = [], [], []
    for gid, d, tip in games:
        snaps = [(ca, sid, w) for ca, sid, w in M.snaps.get(gid, []) if ca < tip]
        skipped = P.execute("SELECT COUNT(*) FROM job_runs WHERE job=? AND status='SKIPPED' AND started_at < ?", (f"refresh:{gid}", tip)).fetchone()[0]
        per_game.append({"n_snapshots": len(snaps), "skipped_no_change": skipped, "windows": [w for _, _, w in snaps]})
        views = [(ca, w, snap_view(P, M, sid)) for ca, sid, w in snaps]
        for (ca0, w0, a), (ca1, w1, b) in zip(views, views[1:]):
            changed = sorted(k for k in set(a["comps"]) | set(b["comps"]) if a["comps"].get(k) != b["comps"].get(k))
            common = set(a["pts"]) & set(b["pts"])
            dp = {p: b["pts"][p] - a["pts"][p] for p in common}
            dm = {p: b["min"][p] - a["min"][p] for p in common}
            stc = {p: (a["status"].get(p), b["status"].get(p)) for p in set(a["status"]) | set(b["status"]) if a["status"].get(p) != b["status"].get(p)}
            removed = set(a["pts"]) - set(b["pts"])          # players dropped from the projection (ruled OUT)
            added = set(b["pts"]) - set(a["pts"])
            row = {"gid": gid, "date": d, "from": w0, "to": w1, "changed": changed, "status_changes": len(stc),
                   "players_removed": len(removed), "players_added": len(added),
                   "max_abs_dpts": max((abs(x) for x in dp.values()), default=0.0),
                   "minutes_moved": sum(abs(x) for x in dm.values()) / 2,
                   "d_total": (b["total"] or 0) - (a["total"] or 0), "d_margin": (b["margin"] or 0) - (a["margin"] or 0),
                   "conf_changed": a["conf"] != b["conf"]}
            pairs.append(row)
            if removed or any(v[1] == "OUT" for v in stc.values()):
                outs = sorted(removed | {p for p, v in stc.items() if v[1] == "OUT"})
                for tid in {a["team"].get(p) for p in outs if a["team"].get(p)}:
                    gain = sorted(((dm[p], p) for p in common if b["team"].get(p) == tid), reverse=True)[:3]
                    examples.append({"date": d, "game_id": gid, "team": tri.get(tid, tid), "windows": f"{w0}->{w1}",
                                     "out": [names.get(p, p) for p in outs if a["team"].get(p) == tid],
                                     "out_projected_minutes_before": _r(sum(a["min"].get(p, 0) for p in outs if a["team"].get(p) == tid), 1),
                                     "top_minutes_gainers": [{"player": names.get(p, p), "d_min": _r(x, 1), "d_pts": _r(dp[p], 1)} for x, p in gain],
                                     "d_team_points": _r(((b["home"] or 0) - (a["home"] or 0)) if tid == P.execute("SELECT home_team_id FROM games WHERE game_id=?", (gid,)).fetchone()[0]
                                                         else ((b["away"] or 0) - (a["away"] or 0)), 2),
                                     "d_total": _r(row["d_total"], 2)})
    def agg(rr):
        if not rr:
            return {"n": 0}
        return {"n": len(rr), "mean_max_abs_dpts": _r(np.mean([r["max_abs_dpts"] for r in rr])), "share_max_dpts_ge_1": _r(np.mean([r["max_abs_dpts"] >= 1 for r in rr])),
                "mean_minutes_moved": _r(np.mean([r["minutes_moved"] for r in rr])), "mean_abs_d_total": _r(np.mean([abs(r["d_total"]) for r in rr])),
                "mean_abs_d_margin": _r(np.mean([abs(r["d_margin"]) for r in rr]))}
    by_change = defaultdict(list)
    for r in pairs:
        key = "INJURY_STATUS" if (r["status_changes"] or r["players_removed"]) else ("+".join(r["changed"]) or "NO_INPUT_HASH_CHANGE")
        by_change[key].append(r)
    # statistical-input freshness
    cols = {r[1] for r in P.execute("PRAGMA table_info(player_game_logs)")}
    pbp_last = P.execute("SELECT MAX(game_date_et) FROM player_game_logs WHERE team_poss_on IS NOT NULL").fetchone()[0] if "team_poss_on" in cols else None
    box_last = P.execute("SELECT MAX(game_date_et) FROM player_game_logs WHERE played=1").fetchone()[0]
    src = dict(P.execute("SELECT COALESCE(source,'official'), COUNT(DISTINCT game_id) FROM player_game_logs WHERE game_date_et > COALESCE(?, '') GROUP BY 1", (pbp_last,))) if "source" in cols else {}
    out = {"generated_at": NOW.isoformat(timespec="seconds"), "games": len(per_game),
           "snapshots_per_game": {"mean": _r(np.mean([g["n_snapshots"] for g in per_game])), "min": int(min(g["n_snapshots"] for g in per_game)) if per_game else None},
           "evaluations_without_change_per_game": _r(np.mean([g["skipped_no_change"] for g in per_game])),
           "windows_seen": dict(Counter(w for g in per_game for w in g["windows"])),
           "consecutive_snapshot_pairs": len(pairs), "by_trigger": {k: agg(v) for k, v in sorted(by_change.items(), key=lambda kv: -len(kv[1]))},
           "examples_player_ruled_out": sorted(examples, key=lambda e: -(e["out_projected_minutes_before"] or 0))[:12],
           "input_freshness": {"last_game_with_pbp_fields": pbp_last, "last_game_with_box_rows": box_last,
                               "games_after_pbp_by_source": src,
                               "note": "Las tasas del Champion (uso, %, rebote y asistencia por posesión) descartan los partidos sin campos de play-by-play"}}
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    json.dump(out, open(path, "w"), indent=1, default=str)
    print(json.dumps(out, indent=1, default=str)[:7000])


if __name__ == "__main__":
    main(sys.argv[1])
