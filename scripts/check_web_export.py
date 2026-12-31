"""Validate the published web data against the frozen snapshots (read-only).
  python scripts/check_web_export.py WEB_DATA_DIR"""
import json, os, re, sqlite3, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from nba_platform.sim.conditional import given_played, summary  # noqa: E402
D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")
W = sys.argv[1]
_STACK = os.environ.get("EXPORT_STACK", "").strip()            # V44: validate a shadow export against its own DB
c = sqlite3.connect(f"file:{D}/live/{'shadow_' + _STACK + '.db' if _STACK else 'prospective.db'}?mode=ro", uri=True); c.row_factory = sqlite3.Row
ODB = sqlite3.connect(f"file:{D}/odds/odds.db?mode=ro", uri=True) if os.path.exists(f"{D}/odds/odds.db") else None
problems, checked = [], {"games": 0, "props": 0, "injuries": 0}
for f in os.listdir(os.path.join(W, "games")):
    g = json.load(open(os.path.join(W, "games", f)))
    fc = g["forecast"]
    fc_gid = g["game_id"]
    snap = c.execute("SELECT * FROM forecast_snapshots WHERE snapshot_id=?", (fc["snapshot_id"],)).fetchone()
    if snap is None:
        problems.append(f"{f}: snapshot not in DB"); continue
    if snap["created_at"] >= g["tip_utc"]:
        problems.append(f"{f}: post-tip snapshot")
    payload = json.loads(c.execute("SELECT payload FROM game_market_forecasts WHERE snapshot_id=?", (fc["snapshot_id"],)).fetchone()[0])
    for gm in fc["game_markets"]:
        if abs(payload[gm["label"]]["markets"]["p_home_win"] - gm["markets"]["p_home_win"]) > 1e-4:
            problems.append(f"{f}: p_home_win mismatch {gm['label']}")
    for p in g["props"]["players"]:
        for mk, v in p["markets"].items():
            row = c.execute("SELECT mean, p_dnp FROM prop_forecasts WHERE snapshot_id=? AND player_id=? AND market=? AND scenario=?",
                            (fc["snapshot_id"], p["player_id"], mk, p["scenario"])).fetchone()
            if row is None or abs(row[0] - v.get("mean_all", v["mean"])) > 0.006:
                problems.append(f"{f}: prop mismatch {p['player_id']} {mk}")
            elif _STACK and mk in (p.get("dist") or {}):
                # V56: the shown distribution must be the snapshot's own, given that he plays (recomputed here from the DB)
                dr = c.execute("SELECT lo, counts FROM prop_distributions WHERE snapshot_id=? AND player_id=? AND market=? AND scenario=?",
                               (fc["snapshot_id"], p["player_id"], mk, p["scenario"])).fetchone()
                cc = given_played(dr[0], json.loads(dr[1]), row[1])
                if cc != p["dist"][mk]["c"] or abs(summary(dr[0], cc)["mean"] - v["mean"]) > 0.006:
                    problems.append(f"{f}: conditional distribution mismatch {p['player_id']} {mk}")
            checked["props"] += 1
        # player must be in that team's available list in the snapshot context
        ctx = json.loads(snap["context"])
        side = "home" if p["home"] else "away"
        if p["player_id"] not in ctx["available"][side]:
            problems.append(f"{f}: {p['player_id']} not in snapshot roster")
    for side in ("home", "away"):
        for i in fc["injuries"][side]:
            checked["injuries"] += 1
            # official injury report entries carry the report's own time; pregame box-score inactives are
            # timestamped by the moment the box was captured (the box has no report time of its own)
            need_report_ts = i["source"] == "nba_injury_report"
            if not (i["source"] and i["observed_at"] and (i["report_ts"] or not need_report_ts)):
                problems.append(f"{f}: injury without source/timestamp {i['player_id']}")
    # V8: every published sportsbook price must exist in the real odds history (no invented / synthetic lines)
    for o in (fc.get("odds") or {}).get("rows", []):
        checked["odds_rows"] = checked.get("odds_rows", 0) + 1
        hit = ODB.execute("""SELECT 1 FROM odds_quotes q JOIN odds_fetches f ON f.fetch_id=q.fetch_id
                             WHERE f.synthetic=0 AND f.ok=1 AND q.provider=? AND q.book=? AND q.game_id=? AND q.market=? AND q.side=?
                             AND q.price=? AND (q.line IS ? OR q.line=?) LIMIT 1""",
                          (o["provider"], o["book"], fc_gid, o["market"], o["side"], o["price"], o["line"], o["line"])).fetchone() if ODB else None
        if not hit:
            problems.append(f"{f}: odds row not found in odds history {o['book']} {o['market']} {o['side']} {o['price']}")
        # V13: once a game has started only quotes captured strictly before tip may be shown / evaluated
        if g["status"] != "SCHEDULED" and o.get("captured_at") and o["captured_at"] >= g["tip_utc"]:
            problems.append(f"{f}: post-tip odds row {o['book']} {o['market']} captured {o['captured_at']}")
        if o.get("line_type") == "CURRENT" and g["status"] != "SCHEDULED":
            problems.append(f"{f}: 'CURRENT' line type on a started game")
    for lb, v in (fc.get("coherence") or {}).items():
        for side, x in v.items():
            if abs((x["team"] or 0) - (x["sum_players"] or 0)) > 0.6:
                problems.append(f"{f}: player points do not add up to team total ({lb} {side})")
    checked["games"] += 1
blob = "".join(open(os.path.join(r, x)).read() for r, _, fs in os.walk(W) for x in fs)
for pat in (r"/home/", r"/Users/", r"@gmail", r"\.db\b", r"token", r"password"):
    if re.search(pat, blob, re.I):
        problems.append(f"private-looking pattern in export: {pat}")
print(json.dumps({"checked": checked, "problems": problems[:20], "n_problems": len(problems)}, indent=1))
