"""V40 daily check of the automatic line capture (V37): coverage, lead time, matching and credits per ET game day.
Aggregates only (no line or price leaves the runner).   python scripts/eval/lines_daily.py OUT.json [--days 7]"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")
PROV = "the_odds_api"


def _dt(s):
    return datetime.fromisoformat(str(s).replace("Z", "+00:00"))


def build(D, now, days=7):
    pdb, odb = os.path.join(D, "live", "prospective.db"), os.path.join(D, "odds", "odds.db")
    if not (os.path.exists(pdb) and os.path.exists(odb)):
        return {"status": "NO_DATA"}
    P = sqlite3.connect(f"file:{pdb}?mode=ro", uri=True)
    O = sqlite3.connect(f"file:{odb}?mode=ro", uri=True)
    d0 = (now - timedelta(days=days)).date().isoformat()
    games = {g: (d, t) for g, d, t in P.execute("SELECT game_id, game_date_et, tip_utc FROM games WHERE game_date_et >= ? AND game_date_et <= ?",
                                                (d0, (now + timedelta(days=1)).date().isoformat()))}
    P.close()
    per = defaultdict(lambda: {"games": 0, "games_with_pts": 0, "games_with_game_lines": 0, "players": defaultdict(set),
                               "lead_h": [], "unmatched_player_quotes": 0, "player_quotes": 0, "books": set()})
    for gid, (d, _) in games.items():
        per[d]["games"] += 1
    first = {}
    for gid, kind, mk, pid, book, cap, ms in O.execute(
            "SELECT game_id, kind, market, player_id, book, captured_at, match_status FROM odds_quotes WHERE provider=? AND game_id IS NOT NULL", (PROV,)):
        if gid not in games or cap >= games[gid][1]:
            continue                                   # only lines captured before tip count
        x = per[games[gid][0]]
        x["books"].add(book)
        if kind == "PLAYER":
            x["player_quotes"] += 1
            if pid is None:
                x["unmatched_player_quotes"] += 1
                continue
            x["players"][mk].add((gid, pid))
            if mk == "PTS":
                first[gid] = min(first.get(gid, cap), cap)
        else:
            x.setdefault("_gl", set()).add(gid)
    for gid, cap in first.items():
        per[games[gid][0]]["lead_h"].append((_dt(games[gid][1]) - _dt(cap)).total_seconds() / 3600)
    credits = defaultdict(Counter)
    remaining = None
    for req, ep, cost, hdr in O.execute("SELECT requested_at, endpoint, cost_units, headers FROM odds_fetches WHERE provider=? AND synthetic=0 "
                                        "AND requested_at >= ? ORDER BY requested_at", (PROV, d0)):
        et = (_dt(req) - timedelta(hours=5)).date().isoformat()
        try:
            h = json.loads(hdr or "{}")
        except ValueError:
            h = {}
        calls = h.get("calls") if isinstance(h, dict) else None
        if calls:
            for c in calls:
                credits[et][c.get("type", "?")] += int(c.get("cost") or 0)
        else:
            credits[et]["scores" if ep == "v4/scores" else "unlabelled"] += int(cost or 0)
        if isinstance(h, dict) and str(h.get("x-requests-remaining") or "").isdigit():
            remaining = {"at": req, "remaining": int(h["x-requests-remaining"])}
    O.close()
    out = {"generated_at": now.isoformat(timespec="seconds"), "provider": PROV, "provider_remaining": remaining, "days": {}}
    for d in sorted(set(per) | set(credits)):
        x = per[d]
        lh = sorted(x["lead_h"])
        out["days"][d] = {"games": x["games"], "games_with_pts": len(first.keys() & {g for g, (dd, _) in games.items() if dd == d}),
                          "games_with_game_lines": len(x.get("_gl", ())), "players_by_market": {m: len(v) for m, v in sorted(x["players"].items())},
                          "first_pts_lead_hours": {"min": round(lh[0], 1), "median": round(lh[len(lh) // 2], 1), "max": round(lh[-1], 1)} if lh else None,
                          "match_rate": round(1 - x["unmatched_player_quotes"] / x["player_quotes"], 4) if x["player_quotes"] else None,
                          "books": len(x["books"]), "credits": dict(credits.get(d, {})), "credits_total": sum(credits.get(d, {}).values())}
    return out


if __name__ == "__main__":
    days = int(sys.argv[sys.argv.index("--days") + 1]) if "--days" in sys.argv else 7
    res = build(D, datetime.now(timezone.utc), days)
    json.dump(res, open(sys.argv[1], "w"), indent=1)
    print(json.dumps(res, indent=1)[:3000])
