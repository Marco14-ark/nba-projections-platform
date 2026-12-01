"""Final SCORES from The Odds API (/v4/sports/basketball_nba/scores, existing ODDS_API_KEY, free plan credits).

Why: cdn.nba.com refuses GitHub runners, so finished games stopped getting results. Scores settle the GAME markets
(moneyline, spread, total, team totals) of the immutable pregame quote evaluations. They do NOT settle player props or
minutes (no player stats): those wait for the official box score, and the champion/shadow distribution settlement
(prospective DBs) is left untouched so the official box can still settle every component later.

Credits: one call (2 credits, daysFrom=3) only when
  * a game without a final (official box or accepted score) tipped more than READY_H hours ago, within the last 3 days,
  * every such game should be over (latest pending tip + READY_H <= now: one call covers a whole night),
  * no scores call in the last MIN_GAP_H hours, and today's share of the free monthly budget allows it.
Typical use: ~1 call per game day (~60 credits/month). Never fetched without ODDS_STATE_KEY (licensed data stays encrypted).

Checks (nothing is fabricated): event must be `completed`; teams + tip time must match exactly one scheduled game; both
scores integers; where an OFFICIAL box exists the score is compared (mismatch -> source marked FAILED and nothing is
used). Accepted scores: data/odds/scores.db `final_scores` (one row per game, append-only)."""
import gzip, json, os, sqlite3, sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from nba_platform.odds.budget import allowance, can_spend
from nba_platform.odds.match import match_event, team_index
from nba_platform.odds.providers import TheOddsAPI
from nba_platform.odds.store import OddsStore
from nba_platform.sources.teams import TEAMS

D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")
NOW = datetime.fromisoformat(os.environ["SCORES_NOW"]) if os.environ.get("SCORES_NOW") else datetime.now(timezone.utc)
READY_H, MIN_GAP_H, DAYS = 3.5, 12, 3
SCHEMA = """CREATE TABLE IF NOT EXISTS final_scores (game_id TEXT PRIMARY KEY, provider TEXT, provider_event_id TEXT,
              home_pts INTEGER, away_pts INTEGER, last_update TEXT, fetched_at TEXT);
            CREATE TABLE IF NOT EXISTS score_checks (game_id TEXT PRIMARY KEY, provider TEXT, exact INTEGER, detail TEXT, checked_at TEXT);
            CREATE TRIGGER IF NOT EXISTS trg_fs_upd BEFORE UPDATE ON final_scores BEGIN SELECT RAISE(ABORT,'final_scores is append-only'); END;
            CREATE TRIGGER IF NOT EXISTS trg_fs_del BEFORE DELETE ON final_scores BEGIN SELECT RAISE(ABORT,'final_scores is append-only'); END;"""


def official_scores(arch):
    out = {}
    if os.path.exists(arch):
        with gzip.open(arch, "rt") as f:
            for line in f:
                if line.strip():
                    b = json.loads(line)["box"]
                    if int(b.get("gameStatus", 0)) == 3:
                        out[b["gameId"]] = (int(b["homeTeam"]["score"]), int(b["awayTeam"]["score"]))
    return out


def parse(ev):
    """-> (home_pts, away_pts) for a completed event, else None."""
    if not ev.get("completed"):
        return None
    sc = {s.get("name"): s.get("score") for s in ev.get("scores") or []}
    try:
        return int(sc[ev["home_team"]]), int(sc[ev["away_team"]])
    except (KeyError, TypeError, ValueError):
        return None


def source_status(sdb):
    n, ok = sdb.execute("SELECT COUNT(*), COALESCE(SUM(exact),0) FROM score_checks").fetchone()
    return {"games_compared": n, "games_exact": ok, "status": "FAILED" if ok < n else ("VERIFIED" if n else "UNCHECKED")}


def main():
    os.makedirs(os.path.join(D, "odds"), exist_ok=True)
    sp = os.path.join(D, "odds", "scores_status.json")
    st = {"checked_at": NOW.isoformat(timespec="seconds"), "provider": "the_odds_api"}
    prov = TheOddsAPI()
    if not prov.configured or not os.environ.get("ODDS_STATE_KEY", "").strip():
        st["state"] = "NO_KEY" if not prov.configured else "NO_STATE_KEY"
        json.dump(st, open(sp, "w"), indent=1); print(json.dumps(st)); return
    c = sqlite3.connect(f"file:{os.path.join(D, 'live', 'prospective.db')}?mode=ro", uri=True); c.row_factory = sqlite3.Row
    games = [dict(g) for g in c.execute("SELECT * FROM games WHERE tip_utc >= ? AND tip_utc <= ?",
                                        ((NOW - timedelta(days=DAYS)).isoformat(), (NOW - timedelta(hours=READY_H)).isoformat()))]
    # V26: the whole night of every pending game (ET date), including games not yet over: one call per night, made
    # only once the night's LAST game is over (before, an early call left the late games without a score for 12 h)
    night = defaultdict(list)
    for g in c.execute("SELECT game_date_et, tip_utc FROM games WHERE tip_utc >= ?", ((NOW - timedelta(days=DAYS)).isoformat(),)):
        night[g[0]].append(datetime.fromisoformat(g[1].replace("Z", "+00:00")))
    c.close()
    sdb = sqlite3.connect(os.path.join(D, "odds", "scores.db")); sdb.executescript(SCHEMA)
    off = official_scores(os.path.join(D, "s2627", "nba_2026_27_pbp_box.jsonl.gz"))
    have = {r[0] for r in sdb.execute("SELECT game_id FROM final_scores")}
    pending = [g for g in games if g["game_id"] not in off and g["game_id"] not in have]
    store = OddsStore(os.path.join(D, "odds", "odds.db"))
    month, day = NOW.strftime("%Y-%m"), NOW.strftime("%Y-%m-%d")
    b = allowance(prov.monthly_limit, store.usage(prov.name, month), store.usage(prov.name, month, day), NOW)
    last = store.q("SELECT MAX(requested_at) FROM odds_fetches WHERE provider=? AND endpoint='v4/scores' AND synthetic=0", (prov.name,))[0][0]
    since_h = None if not last else (NOW - datetime.fromisoformat(last)).total_seconds() / 3600
    latest_tip = max((t for d_ in {g["game_date_et"] for g in pending} for t in night.get(d_, [])), default=None)
    # games that were not over yet at the previous call: that call could not have covered them
    missed = [g for g in pending if last and datetime.fromisoformat(g["tip_utc"].replace("Z", "+00:00")) + timedelta(hours=READY_H)
              > datetime.fromisoformat(last)]
    st.update({"pending": [g["game_id"] for g in pending], "budget_remaining_today": round(b["remaining_today"], 1),
               "hours_since_last_call": None if since_h is None else round(since_h, 1)})
    if not pending:
        st["state"] = "NOTHING_TO_DO"
    elif source_status(sdb)["status"] == "FAILED":
        st["state"] = "SOURCE_FAILED_VERIFICATION"
    elif since_h is not None and since_h < MIN_GAP_H and not missed:
        st["state"] = "WAIT"
    elif latest_tip and NOW < latest_tip + timedelta(hours=READY_H):
        st["state"] = "WAIT_GAMES_OVER"
    elif not (can_spend(b, prov.SCORES_COST) or b["remaining_month"] >= 4 * prov.SCORES_COST):
        # 2 credits a night may exceed what props left of TODAY's share; it is still taken from the monthly
        # effective limit (90 % of 500), which the daily shares of the following days absorb
        st["state"] = "BUDGET"
    else:
        res, evs = prov.scores(DAYS)
        store.record(res, [], [])
        st.update({"state": "OK" if res.ok else "ERROR", "http": res.http_status, "error": res.error, "events": len(evs),
                   "credits": res.cost_units})
        tidx = team_index([{"team_id": t[0], "tricode": t[1], "city": t[2], "name": t[3]} for t in TEAMS])
        allg = games
        acc, unmatched = [], 0
        for ev in evs:
            sc = parse(ev)
            if sc is None:
                continue
            gid, why = match_event(ev.get("home_team") or "", ev.get("away_team") or "", ev.get("commence_time") or "", allg, tidx)
            if gid is None:
                unmatched += 1
                continue
            if gid in off:
                exact = int(tuple(off[gid]) == sc)
                sdb.execute("INSERT OR IGNORE INTO score_checks VALUES (?,?,?,?,?)",
                            (gid, prov.name, exact, json.dumps({"official": off[gid], "provider": sc}), NOW.isoformat()))
                continue
            if gid not in have:
                sdb.execute("INSERT OR IGNORE INTO final_scores VALUES (?,?,?,?,?,?,?)",
                            (gid, prov.name, str(ev.get("id")), sc[0], sc[1], ev.get("last_update"), NOW.isoformat()))
                acc.append(gid)
        sdb.commit()
        st.update({"accepted": acc, "unmatched_events": unmatched})
    st["verification"] = source_status(sdb)
    st["still_pending"] = [g["game_id"] for g in pending
                           if not sdb.execute("SELECT 1 FROM final_scores WHERE game_id=?", (g["game_id"],)).fetchone()]
    json.dump(st, open(sp, "w"), indent=1)
    print(json.dumps(st, indent=1))


if __name__ == "__main__":
    main()
