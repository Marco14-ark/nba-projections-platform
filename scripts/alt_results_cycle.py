"""Alternate final results from SportsGameOdds (cloud, $0, same key as odds). Runs inside nba-cycle, never blocks it.

1. Fetch finalized NBA events for recent games (own frequency + shared SGO free-plan budget).
2. Store them only in data/odds/sgo_results.db (licensed data: encrypted in the public state branch).
3. Cross-validate against every official NBA box already archived for the same games (exact pts/reb/ast/3PM and
   team points; minutes within 1). Summary (counts only) -> data/odds/sgo_validation.json.
4. Only when the source is VERIFIED (>= 10 games compared, all exact): settle published pregame distributions of
   finished games that have no official box yet, skipping games with conditional scenarios or any unidentified player
   who logged minutes. Each such settlement is logged to live/settlement_audit.jsonl with source SPORTSGAMEODDS.
Without SGO_API_KEY or ODDS_STATE_KEY nothing is fetched (state NO_KEY / NO_STATE_KEY)."""
import gzip, json, os, sqlite3, sys
from datetime import datetime, timedelta, timezone
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from nba_platform.core.names import name_key_from_full
from nba_platform.core.timeutil import iso_duration_minutes
from nba_platform.db.store import Store
from nba_platform.odds.budget import can_spend, rolling_allowance
from nba_platform.odds.match import match_event, match_player, team_index
from nba_platform.odds.providers import FetchResult
from nba_platform.odds.store import OddsStore
from nba_platform.pipeline.settle import pregame_snapshot, settle_published
from nba_platform.sources import sgo_results as R
from nba_platform.sources.teams import TEAMS

D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")
NOW = datetime.fromisoformat(os.environ["ALT_NOW"]) if os.environ.get("ALT_NOW") else datetime.now(timezone.utc)
MIN_GAP_H = 3
LOOKBACK_H = 72
SCHEMA = """CREATE TABLE IF NOT EXISTS sgo_results (event_id TEXT, game_id TEXT, fetched_at TEXT, payload TEXT,
              PRIMARY KEY (event_id, fetched_at));
            CREATE TABLE IF NOT EXISTS sgo_validation (game_id TEXT PRIMARY KEY, exact INTEGER, problems TEXT, checked_at TEXT);
            CREATE TABLE IF NOT EXISTS sgo_settled (game_id TEXT, db TEXT, settled_at TEXT, PRIMARY KEY (game_id, db));"""


def official_rows(arch):
    out = {}
    if not os.path.exists(arch):
        return out
    with gzip.open(arch, "rt") as f:
        for line in f:
            b = json.loads(line)["box"]
            if int(b.get("gameStatus", 0)) != 3:
                continue
            rows = []
            for side in ("homeTeam", "awayTeam"):
                for p in b[side]["players"]:
                    st = p.get("statistics") or {}
                    played = int(str(p.get("played", "0")) == "1")
                    rows.append({"player_id": f"P{p['personId']}", "played": played, "minutes": iso_duration_minutes(st.get("minutes")) or 0.0,
                                 "pts": st.get("points", 0) or 0, "reb": st.get("reboundsTotal", 0) or 0,
                                 "ast": st.get("assists", 0) or 0, "fg3m": st.get("threePointersMade", 0) or 0})
            out[b["gameId"]] = (rows, (int(b["homeTeam"]["score"]), int(b["awayTeam"]["score"])))
    return out


def main():
    os.makedirs(os.path.join(D, "odds"), exist_ok=True)
    st = {"checked_at": NOW.isoformat(timespec="seconds")}
    key = os.environ.get("SGO_API_KEY", "").strip()
    sp = os.path.join(D, "odds", "sgo_results_status.json")
    if not key or not os.environ.get("ODDS_STATE_KEY", "").strip():
        st["state"] = "NO_KEY" if not key else "NO_STATE_KEY"
        json.dump(st, open(sp, "w"), indent=1); print(json.dumps(st)); return
    pdb = os.path.join(D, "live", "prospective.db")
    c = sqlite3.connect(f"file:{pdb}?mode=ro", uri=True); c.row_factory = sqlite3.Row
    games = [dict(g) for g in c.execute("SELECT * FROM games WHERE tip_utc >= ? AND tip_utc <= ?",
                                        ((NOW - timedelta(hours=LOOKBACK_H)).isoformat(), (NOW - timedelta(hours=3)).isoformat()))]
    pkeys = {r["player_id"]: r["name_key"] for r in c.execute("SELECT player_id, name_key FROM players")}
    c.close()
    rdb = sqlite3.connect(os.path.join(D, "odds", "sgo_results.db")); rdb.executescript(SCHEMA)
    store = OddsStore(os.path.join(D, "odds", "odds.db"))
    last = rdb.execute("SELECT MAX(fetched_at) FROM sgo_results").fetchone()[0]
    arch = os.path.join(D, "s2627", "nba_2026_27_pbp_box.jsonl.gz")
    off = official_rows(arch)
    pending = [g for g in games if g["game_id"] not in off]
    need = pending or [g for g in games if not rdb.execute("SELECT 1 FROM sgo_validation WHERE game_id=?", (g["game_id"],)).fetchone()]
    b = rolling_allowance(2500, store.usage_since("sportsgameodds", (NOW - timedelta(days=30)).isoformat()),
                          store.usage("sportsgameodds", NOW.strftime("%Y-%m"), NOW.strftime("%Y-%m-%d")), 30)
    st["budget_remaining_today"] = round(b["remaining_today"], 1)
    if not need:
        st["state"] = "NOTHING_TO_DO"
    elif last and (NOW - datetime.fromisoformat(last)).total_seconds() < MIN_GAP_H * 3600:
        st["state"] = "WAIT"
    elif not can_spend(b, len(need)):
        st["state"] = "BUDGET"
    else:
        tips = [datetime.fromisoformat(g["tip_utc"].replace("Z", "+00:00")) for g in need]
        res = R.fetch_finalized(key, (min(tips) - timedelta(minutes=10)).isoformat(), (max(tips) + timedelta(minutes=10)).isoformat())
        store.record(FetchResult("sportsgameodds", "v2/events:finalized", NOW.isoformat(), res["http"], res["ok"], res["error"],
                                 res["cost"], len(res["events"]), raw_sha256=res["sha256"]), [], [])
        st.update({"state": "OK" if res["ok"] else "ERROR", "http": res["http"], "error": res["error"], "events": len(res["events"])})
        tidx = team_index([{"team_id": t[0], "tricode": t[1], "city": t[2], "name": t[3]} for t in TEAMS])
        for ev in res["events"]:
            p = R.parse(ev)
            if p is None:
                continue
            gid, ms = match_event(p["home"], p["away"], p["starts_at"], games, tidx)
            rdb.execute("INSERT OR IGNORE INTO sgo_results VALUES (?,?,?,?)", (p["event_id"], gid, NOW.isoformat(), json.dumps(p)))
        rdb.commit()
    # latest parsed result per game
    latest = {}
    for gid, payload in rdb.execute("SELECT game_id, payload FROM sgo_results WHERE game_id IS NOT NULL ORDER BY fetched_at"):
        latest[gid] = json.loads(payload)
    gmap = {g["game_id"]: g for g in games}
    dbs = {"PROSPECTIVE": pdb, **{f[7:-3]: os.path.join(D, "live", f) for f in sorted(os.listdir(os.path.join(D, "live")))
                                  if f.startswith("shadow_") and f.endswith(".db")}}

    def mapped(gid, p):
        s0 = Store(pdb)
        snap = s0.q("SELECT snapshot_id FROM forecast_snapshots WHERE game_id=? ORDER BY created_at DESC LIMIT 1", (gid,))
        roster = {}
        if snap:
            pids = {r[0] for r in s0.q("SELECT DISTINCT player_id FROM prop_forecasts WHERE snapshot_id=?", (snap[0][0],))}
            roster = {pkeys[x]: x for x in pids if pkeys.get(x)}
        def ident(name):
            k = name_key_from_full(name) if name else None
            pid = match_player(k, roster)[0]
            if pid is None and k:                                   # not projected for this game: full player directory
                cand = [x for x, kk in pkeys.items() if kk == k]
                pid = cand[0] if len(cand) == 1 else None
            return pid
        pid_of = {pl["sgo_id"]: ident(pl["name"]) for pl in p["players"]}
        g = gmap.get(gid) or dict(s0.q("SELECT * FROM games WHERE game_id=?", (gid,))[0])
        return R.settle_rows(p, pid_of, {"home": g["home_team_id"], "away": g["away_team_id"]})

    # 3) cross-validation against official boxes
    for gid, p in latest.items():
        if gid in off and not rdb.execute("SELECT 1 FROM sgo_validation WHERE game_id=?", (gid,)).fetchone():
            rows, probs = mapped(gid, p)
            # exact: 1 = identical, 0 = data disagreement, -1 = not comparable (a player could not be identified)
            exact = -1 if rows is None else int(not (probs := R.compare(off[gid][0], rows, off[gid][1], (p["home_pts"], p["away_pts"]))))
            rdb.execute("INSERT OR REPLACE INTO sgo_validation VALUES (?,?,?,?)", (gid, exact, json.dumps(probs[:20]), NOW.isoformat()))
    rdb.commit()
    n, ok = rdb.execute("SELECT COUNT(*), COALESCE(SUM(exact),0) FROM sgo_validation WHERE exact >= 0").fetchone()
    rep = {"games_compared": n, "games_exact": ok, "checked_at": NOW.isoformat(timespec="seconds"),
           "games_unidentified": rdb.execute("SELECT COUNT(*) FROM sgo_validation WHERE exact < 0").fetchone()[0]}
    rep["status"] = R.verification_status(rep)
    json.dump(rep, open(os.path.join(D, "odds", "sgo_validation.json"), "w"), indent=1)
    st["validation"] = rep
    # 4) provisional settlement, only from a verified source
    settled = []
    if rep["status"] == "VERIFIED":
        for gid, p in latest.items():
            if gid in off:
                continue                                                  # official box exists: official path settles it
            rows, probs = mapped(gid, p)
            if rows is None:
                st.setdefault("skipped", {})[gid] = probs[:5]
                continue
            for name, dbp in dbs.items():
                if rdb.execute("SELECT 1 FROM sgo_settled WHERE game_id=? AND db=?", (gid, name)).fetchone():
                    continue
                s = Store(dbp)
                g = s.q("SELECT * FROM games WHERE game_id=?", (gid,))
                snap = pregame_snapshot(s, gid, g[0]["tip_utc"]) if g else None
                if not snap:
                    continue
                if s.q("SELECT 1 FROM forecast_publications WHERE snapshot_id=? AND publication='CONDITIONAL'", (snap["snapshot_id"],)):
                    st.setdefault("skipped", {})[gid] = ["conditional scenarios: wait for the official box"]
                    continue
                s.upsert_game({**{k: v for k, v in dict(g[0]).items()}, "status": 3, "home_score": p["home_pts"], "away_score": p["away_pts"]})
                r = settle_published(s, gid, rows, p["home_pts"], p["away_pts"])
                s.commit()
                rdb.execute("INSERT OR IGNORE INTO sgo_settled VALUES (?,?,?)", (gid, name, NOW.isoformat()))
                settled.append({"game_id": gid, "db": name, "status": r.get("status")})
                with open(os.path.join(D, "live", "settlement_audit.jsonl"), "a") as f:
                    f.write(json.dumps({"at": NOW.isoformat(), "game_id": gid, "db": name, "source": "SPORTSGAMEODDS",
                                        "validation": rep, "result": r.get("status")}) + "\n")
        rdb.commit()
    st["settled"] = settled
    json.dump(st, open(sp, "w"), indent=1)
    print(json.dumps(st, indent=1, default=str))


if __name__ == "__main__":
    main()
