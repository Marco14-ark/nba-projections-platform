"""V32 research audit (read-only; runs in the research-audit workflow on the decrypted state).

  python scripts/eval/v32_audit.py OUT.json            (env NBA_DATA_DIR)

1. odds: The Odds API usage per day by call type (credits the provider reported), remaining credits, and line coverage
   (games / players / markets with a real line before tip). Counts only: no prices or lines leave the runner.
2. cam_thomas: why the verified-box gate rejected 0022600326 (registry, snapshot roster, official rosters).
3. pregame_coverage: for every game since 2026-11-28, whether each model (Champion, V14, V15) froze a snapshot before tip.
4. rotations: for the evaluated games, players the Champion projected for real minutes who did not play, and whether the
   pregame snapshot already knew (status in its context), plus the final margin (blowouts).
5. shape: for every PTS line the page showed, the Champion distribution's mean, median and line (Under-lean anatomy)."""
from __future__ import annotations

import glob
import gzip
import json
import os
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from nba_platform.results.finals import final_boxes  # noqa: E402
from nba_platform.results.prospective_eval import _db  # noqa: E402
from nba_platform.results.three_way import MODELS, Model, _actual, evaluate  # noqa: E402

D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")


def _ro(p):
    return sqlite3.connect(f"file:{p}?mode=ro", uri=True) if os.path.exists(p) else None


def odds():
    c = _ro(os.path.join(D, "odds", "odds.db"))
    if c is None:
        return {"status": "NO_DB"}
    out = {"by_day": {}, "last_headers": None}
    days = defaultdict(lambda: {"calls": Counter(), "credits": Counter(), "fetches": 0, "http_errors": Counter()})
    for req, prov, http, cost, hdr in c.execute(
            "SELECT requested_at, provider, http_status, cost_units, headers FROM odds_fetches WHERE synthetic=0 ORDER BY requested_at"):
        if prov != "the_odds_api":
            continue
        d = days[req[:10]]
        d["fetches"] += 1
        if http and http != 200:
            d["http_errors"][str(http)] += 1
        try:
            h = json.loads(hdr or "{}")
        except ValueError:
            h = {}
        calls = h.get("calls") if isinstance(h, dict) else None
        if calls:
            for x in calls:
                d["calls"][x.get("type", "?")] += 1
                d["credits"][x.get("type", "?")] += int(x.get("cost") or 0)
        else:
            d["credits"]["unlabelled"] += int(cost or 0)
        if isinstance(h, dict) and h.get("x-requests-remaining") is not None:
            out["last_headers"] = {"at": req, "remaining": h.get("x-requests-remaining"), "used": h.get("x-requests-used")}
    out["by_day"] = {k: {"fetches": v["fetches"], "calls": dict(v["calls"]), "credits": dict(v["credits"]),
                         "credits_total": sum(v["credits"].values()), "http_errors": dict(v["http_errors"])}
                     for k, v in sorted(days.items())[-14:]}
    # line coverage before tip, per game date (Champion DB has the schedule)
    P = _ro(os.path.join(D, "live", "prospective.db"))
    games = {g: (d, t) for g, d, t in P.execute("SELECT game_id, game_date_et, tip_utc FROM games WHERE game_date_et >= '2026-11-20'")}
    P.close()
    cov = defaultdict(lambda: {"games": 0, "with_game_lines": 0, "with_player_lines": 0, "players": set(), "markets": Counter(),
                               "books": set(), "player_lines_unmatched": 0})
    for gid, (d, _) in games.items():
        cov[d]["games"] += 1
    seen_game, seen_pl = set(), set()
    for gid, kind, mk, pid, book, cap, ms in c.execute(
            """SELECT game_id, kind, market, player_id, book, captured_at, match_status FROM odds_quotes
               WHERE provider='the_odds_api' AND game_id IS NOT NULL"""):
        if gid not in games or cap >= games[gid][1]:
            continue
        x = cov[games[gid][0]]
        x["books"].add(book)
        if kind == "PLAYER":
            if pid is None:
                x["player_lines_unmatched"] += 1
                continue
            if (gid, pid, mk) not in seen_pl:
                seen_pl.add((gid, pid, mk))
                x["markets"][mk] += 1
            x["players"].add((gid, pid))
            if (gid, "P") not in seen_game:
                seen_game.add((gid, "P"))
                x["with_player_lines"] += 1
        else:
            if (gid, "G") not in seen_game:
                seen_game.add((gid, "G"))
                x["with_game_lines"] += 1
    out["coverage_by_date"] = {d: {**{k: v for k, v in x.items() if k not in ("players", "markets", "books")},
                                   "player_games": len(x["players"]), "player_markets": dict(x["markets"]), "books": len(x["books"])}
                               for d, x in sorted(cov.items())}
    # how long before tip the props were captured (we only buy inside the last 150 min)
    lead = []
    for gid, cap in c.execute("SELECT game_id, MIN(captured_at) FROM odds_quotes WHERE provider='the_odds_api' AND kind='PLAYER' AND game_id IS NOT NULL GROUP BY game_id"):
        if gid in games and cap < games[gid][1]:
            lead.append((datetime.fromisoformat(games[gid][1].replace("Z", "+00:00")) - datetime.fromisoformat(cap.replace("Z", "+00:00"))).total_seconds() / 60)
    out["props_first_capture_min_before_tip"] = sorted(round(x) for x in lead)
    unm = Counter(n for n, in c.execute("SELECT player_name FROM odds_quotes WHERE provider='the_odds_api' AND kind='PLAYER' AND player_id IS NULL"))
    out["unmatched_player_names"] = unm.most_common(25)
    c.close()
    return out


def cam_thomas():
    out = {}
    P = _ro(os.path.join(D, "live", "prospective.db"))
    out["players_like"] = [list(r) for r in P.execute(
        "SELECT player_id, full_name, name_key FROM players WHERE name_key LIKE 'thomas|%' OR full_name LIKE '%Cam Thomas%' OR full_name LIKE 'Cameron Thomas%'")]
    g = P.execute("SELECT game_id, game_date_et, tip_utc, home_team_id, away_team_id, status FROM games WHERE game_id='0022600326'").fetchone()
    out["game"] = list(g) if g else None
    snap = P.execute("SELECT snapshot_id, created_at FROM forecast_snapshots WHERE game_id='0022600326' ORDER BY created_at DESC LIMIT 1").fetchone()
    if snap:
        rows = P.execute("SELECT DISTINCT f.player_id, p.full_name, f.team_id FROM prop_forecasts f LEFT JOIN players p ON p.player_id=f.player_id WHERE snapshot_id=?",
                         (snap[0],)).fetchall()
        out["snapshot"] = snap[1]
        out["snapshot_players_named_thomas"] = [list(r) for r in rows if r[1] and "Thomas" in r[1]]
        out["snapshot_roster_size"] = len(rows)
    for pid in [r[0] for r in out["players_like"]]:
        out.setdefault("logs", {})[pid] = [list(r) for r in P.execute(
            "SELECT game_date_et, team_id, played, minutes, source FROM player_game_logs WHERE player_id=? ORDER BY game_date_et DESC LIMIT 6", (pid,))]
    P.close()
    hits = []
    for f in glob.glob(os.path.join(D, "**", "*roster*"), recursive=True)[:400]:
        try:
            op = gzip.open if f.endswith(".gz") else open
            with op(f, "rt") as fh:
                txt = fh.read()
        except (OSError, UnicodeDecodeError):
            continue
        if "Cam Thomas" in txt or "Cameron Thomas" in txt:
            hits.append(os.path.relpath(f, D))
    out["official_roster_files_with_name"] = hits[:20]
    a = _ro(os.path.join(D, "odds", "alt_results.db"))
    if a is not None:
        tabs = [r[0] for r in a.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        out["alt_tables"] = tabs
        for t in tabs:
            cols = [r[1] for r in a.execute(f"PRAGMA table_info({t})")]
            if "game_id" in cols:
                rows = a.execute(f"SELECT * FROM {t} WHERE game_id='0022600326'").fetchall()
                if rows:
                    out.setdefault("alt_rows", {})[t] = [[str(v)[:600] for v in r] for r in rows[-3:]]
        a.close()
    return out


def pregame_coverage():
    M = {k: Model(c) for k, c in ((k, _db(D, v)) for k, v in MODELS.items()) if c is not None}
    P = _ro(os.path.join(D, "live", "prospective.db"))
    now = datetime.now(timezone.utc).isoformat()
    rows, first = [], {k: min((s[0][0] for s in m.snaps.values() if s), default=None) for k, m in M.items()}
    for gid, d, tip in P.execute("SELECT game_id, game_date_et, tip_utc FROM games WHERE game_date_et >= '2026-11-28' AND tip_utc < ? ORDER BY tip_utc", (now,)):
        r = {"game_id": gid, "date": d, "tip": tip}
        for k, m in M.items():
            s = m.snaps.get(gid) or []
            pre = [x for x in s if x[0] < tip]
            r[k] = {"pregame": bool(pre), "last_before_min": round((datetime.fromisoformat(tip.replace("Z", "+00:00")) -
                                                                     datetime.fromisoformat(pre[-1][0])).total_seconds() / 60) if pre else None}
        rows.append(r)
    P.close()
    return {"first_snapshot_ever": first, "games": rows}


def rotations(obs_games):
    M = Model(_db(D, MODELS["CHAMPION"]))
    P = _ro(os.path.join(D, "live", "prospective.db"))
    names = dict(P.execute("SELECT player_id, full_name FROM players"))
    tips = dict(P.execute("SELECT game_id, tip_utc FROM games"))
    boxes = final_boxes(D)
    out = []
    for gid in sorted(obs_games):
        sid = M.snapshot_before(gid, tips[gid])
        ctx = json.loads(M.c.execute("SELECT context FROM forecast_snapshots WHERE snapshot_id=?", (sid,)).fetchone()[0])
        st = {**(ctx.get("statuses") or {}).get("home", {}), **(ctx.get("statuses") or {}).get("away", {})}
        pj, team = M.proj(sid)
        b = boxes[gid]
        played = {f"P{p['personId']}": (str(p.get("played")) == "1", _actual(p.get("statistics") or {}, "MIN") or 0.0)
                  for s in ("homeTeam", "awayTeam") for p in b[s]["players"]}
        surprises = []
        for (pid, mk), (mean, *_ ) in pj.items():
            if mk != "MIN" or mean is None:
                continue
            pl, mins = played.get(pid, (False, 0.0))
            if mean >= 12 and not pl:
                surprises.append({"player": names.get(pid, pid), "team": team.get(pid), "proj_min": round(mean, 1), "pregame_status": st.get(pid),
                                  "in_box": pid in played})
            elif pl and mins - mean >= 12:
                surprises.append({"player": names.get(pid, pid), "team": team.get(pid), "proj_min": round(mean, 1), "actual_min": mins,
                                  "pregame_status": st.get(pid), "kind": "MORE_MINUTES"})
        unprojected = [names.get(p, p) for p, (pl, m) in played.items() if pl and (p, "MIN") not in pj and m > 0]
        out.append({"game_id": gid, "snapshot_window": ctx.get("window"), "minutes_before_tip": ctx.get("minutes_before_tip"),
                    "margin": abs(int(b["homeTeam"]["score"]) - int(b["awayTeam"]["score"])), "p_blowout": ctx.get("p_blowout"),
                    "out_known_pregame": {s: (ctx.get(s) or {}).get("out") for s in ("home", "away")},
                    "surprises": surprises, "played_without_projection": unprojected})
    P.close()
    return out


def shape(tw):
    """Champion PTS distribution vs the line the page showed: where the mean, median and line sit."""
    from nba_platform.odds.value import dist_probs
    M = Model(_db(D, MODELS["CHAMPION"]))
    out = []
    for o in tw.get("observations") or []:
        ln = (o.get("lines") or {}).get("PTS")
        if not ln:
            continue
        tips = M.c.execute("SELECT tip_utc FROM games WHERE game_id=?", (o["game_id"],)).fetchone()
        sid = M.snapshot_before(o["game_id"], tips[0]) if tips else None     # last pregame snapshot (may differ from the quote's)
        dd = M.dist(sid, o["player_id"], "PTS")
        if not dd:
            continue
        lo, counts = dd
        n = sum(counts)
        cum, med = 0, None
        for i, c_ in enumerate(counts):
            cum += c_
            if cum >= n / 2:
                med = lo + i
                break
        mean = sum((lo + i) * c_ for i, c_ in enumerate(counts)) / n
        raw = dist_probs(lo, counts, ln["line"])
        out.append({"tier": o["tier"], "rank": o["rank"], "line": ln["line"], "mean": round(mean, 2), "median": med,
                    "raw_over": round(raw["over"], 4), "page_over": ln["p_over"]["CHAMPION"], "actual": o["actual"]["PTS"],
                    "proj_min": o["proj"]["CHAMPION"].get("MIN"), "actual_min": o["actual"].get("MIN")})
    return out


def main(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tw = evaluate(D, detail=True)
    res = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "odds": odds(), "cam_thomas": cam_thomas(),
           "pregame_coverage": pregame_coverage(), "three_way": tw}
    res["rotations"] = rotations({o["game_id"] for o in tw.get("observations") or []})
    res["shape"] = shape(tw)
    json.dump(res, open(path, "w"), indent=1, default=lambda o: o.item() if hasattr(o, "item") else str(o))
    print(json.dumps({k: res[k] for k in ("odds", "cam_thomas")}, indent=1, default=str)[:12000])


if __name__ == "__main__":
    main(sys.argv[1])
