"""Reported starting lineups (V23): Highlightly NBA API GET /lineups/{matchId} (already-integrated provider, same key).

What it is: Highlightly documents the endpoint as "query up to a few hours before the game starts"; it publishes no
timestamp and no statement that the five are OFFICIAL. So every pregame capture is stored as REPORTED (with OUR
capture time), never as CONFIRMED. The Champion does not use it; the shadow STACK_V12_LINEUPS does (evaluation).

Each run (free plan; own daily cap shared with the results cycle):
  * PREGAME: games tipping within the next 150 min are (re)polled every >= 20 min until tip; a change of the five is
    recorded with the time it was first seen.
  * VERIFICATION (post-game): for official NBA finals still in the archive, the endpoint's isStarter is compared with
    the official box starters (does the provider identify the right five? does identification work?). This checks
    data correctness, NOT pregame timing (no independent pregame source exists while cdn.nba.com refuses the runner).
Writes data/odds/lineups.db (append-only, encrypted in the public state branch), data/live/lineups_reported.json
(latest pregame report per game/team, identified players only) and data/odds/lineups_status.json (aggregates)."""
import gzip, json, os, sqlite3, sys
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from nba_platform.odds.match import match_event, team_index
from nba_platform.lineups.reported import five_from_report
from nba_platform.sources.results_providers import Highlightly, hl_match_fields
from nba_platform.sources.teams import TEAMS

D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")
NOW = datetime.fromisoformat(os.environ["LINEUPS_NOW"]) if os.environ.get("LINEUPS_NOW") else datetime.now(timezone.utc)
ET = ZoneInfo("America/New_York")
LINEUP_DAILY = 40          # Highlightly free plan 100/day: results cycle keeps <= 55, lineups <= 40
PREGAME_MIN = 100          # start polling 100 min before tip
REPOLL_MIN = 35            # then at most every 35 min until tip: ~3 captures per game (about 90, 55 and 20 min before)
HL_SHARED_DAILY = 95       # V25: one free-plan quota (100/day) shared by results + lineups, 5 kept as margin
PREGAME_PER_GAME = 3       # V25: quota reserved per remaining game of the UTC day (verification/post-game never eat it)
VERIFY_TARGET, VERIFY_PER_RUN = 20, 4
POST_PER_RUN = 6           # post-game fives of finished games without an official box (scoring only)
SCHEMA = """
CREATE TABLE IF NOT EXISTS obs (game_id TEXT, team_id INTEGER, side TEXT, observed_at TEXT, phase TEXT, minutes_to_tip REAL,
  n_listed INTEGER, n_starters INTEGER, starters TEXT, n_unidentified INTEGER, provider_match_id TEXT,
  PRIMARY KEY (game_id, team_id, observed_at));
CREATE TABLE IF NOT EXISTS verify (game_id TEXT, team_id INTEGER, at TEXT, n_common INTEGER, exact INTEGER, identified INTEGER,
  PRIMARY KEY (game_id, team_id));
CREATE TABLE IF NOT EXISTS usage (at TEXT PRIMARY KEY, calls INTEGER);
CREATE TABLE IF NOT EXISTS match_ids (game_id TEXT PRIMARY KEY, match_id TEXT, found_at TEXT);
CREATE TRIGGER IF NOT EXISTS trg_obs_upd BEFORE UPDATE ON obs BEGIN SELECT RAISE(ABORT,'obs is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_obs_del BEFORE DELETE ON obs BEGIN SELECT RAISE(ABORT,'obs is append-only'); END;
"""


def _dt(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def official_starters(D):
    out = {}
    p = os.path.join(D, "s2627", "nba_2026_27_pbp_box.jsonl.gz")
    if os.path.exists(p):
        with gzip.open(p, "rt") as f:
            for line in f:
                if line.strip():
                    b = json.loads(line)["box"]
                    if int(b.get("gameStatus", 0)) == 3:
                        out[b["gameId"]] = {int(b[s]["teamId"]): {f"P{x['personId']}" for x in b[s]["players"] if str(x.get("starter")) == "1"}
                                            for s in ("homeTeam", "awayTeam")}
    return out


def identities(P, gid):
    """name_key -> pid for players of this game (latest snapshot), pid -> team, and the league directory."""
    from nba_platform.core.names import name_key_from_full  # noqa: F401
    snap = P.execute("SELECT snapshot_id FROM forecast_snapshots WHERE game_id=? ORDER BY created_at DESC LIMIT 1", (gid,)).fetchone()
    team_of = {}
    if snap:
        team_of = {r[0]: r[1] for r in P.execute("SELECT DISTINCT player_id, team_id FROM minutes_forecasts WHERE snapshot_id=?", (snap[0],))}
    keys = {r[0]: r[1] for r in P.execute("SELECT player_id, name_key FROM players")}
    roster = {keys[p]: p for p in team_of if keys.get(p)}
    return roster, team_of


def main():
    st = {"checked_at": NOW.isoformat(timespec="seconds"), "provider": "highlightly", "endpoint": "/lineups/{matchId}",
          "state_meaning": "REPORTED: provider-reported five captured before tip (not an official confirmation)"}
    sp = os.path.join(D, "odds", "lineups_status.json")
    key = os.environ.get("HIGHLIGHTLY_API_KEY", "").strip()
    if not key or not os.environ.get("ODDS_STATE_KEY", "").strip():
        st["state"] = "NO_KEY" if not key else "NO_STATE_KEY"
        json.dump(st, open(sp, "w"), indent=1); print(json.dumps(st)); return
    os.makedirs(os.path.join(D, "odds"), exist_ok=True)
    L = sqlite3.connect(os.path.join(D, "odds", "lineups.db")); L.executescript(SCHEMA)
    P = sqlite3.connect(f"file:{os.path.join(D, 'live', 'prospective.db')}?mode=ro", uri=True)
    directory = {}
    for pid, k in P.execute("SELECT player_id, name_key FROM players"):
        directory.setdefault(k, []).append(pid)
    tidx = team_index([{"team_id": t[0], "tricode": t[1], "city": t[2], "name": t[3]} for t in TEAMS])
    cols = ["game_id", "home_team_id", "away_team_id", "tip_utc", "status", "game_date_et"]
    games = [dict(zip(cols, r)) for r in P.execute(f"SELECT {','.join(cols)} FROM games WHERE tip_utc >= ? AND tip_utc <= ?",
                                                    ((NOW - timedelta(days=21)).isoformat(), (NOW + timedelta(minutes=PREGAME_MIN)).isoformat()))]

    def last_obs(gid):
        r = L.execute("SELECT MAX(observed_at) FROM obs WHERE game_id=? AND phase='PREGAME'", (gid,)).fetchone()[0]
        return _dt(r) if r else None
    pre = [g for g in games if g["status"] == 1 and NOW < _dt(g["tip_utc"]) <= NOW + timedelta(minutes=PREGAME_MIN)
           and (last_obs(g["game_id"]) is None or NOW - last_obs(g["game_id"]) >= timedelta(minutes=REPOLL_MIN))]
    off = official_starters(D)
    # V24: real starters of finished games WITHOUT an official box (cdn.nba.com refuses the runner): the provider's
    # post-game five (verified identical to the official five on every official game compared) - used only to SCORE
    # starter predictions afterwards, never as a pregame input
    from nba_platform.results.finals import final_scores
    fin = final_scores(D)
    have_post = {r[0] for r in L.execute("SELECT DISTINCT game_id FROM obs WHERE phase='POSTGAME'")}
    post = sorted([g for g in games if g["game_id"] in fin and g["game_id"] not in off and g["game_id"] not in have_post
                   and _dt(g["tip_utc"]) < NOW - timedelta(hours=3)], key=lambda g: g["tip_utc"], reverse=True)[:POST_PER_RUN]
    done_v = {r[0] for r in L.execute("SELECT DISTINCT game_id FROM verify")}
    ver = [] if len(done_v) >= VERIFY_TARGET else sorted([g for g in games if g["game_id"] in off and g["game_id"] not in done_v],
                                                         key=lambda g: g["tip_utc"], reverse=True)[:VERIFY_PER_RUN]
    used = L.execute("SELECT COALESCE(SUM(calls),0) FROM usage WHERE substr(at,1,10)=?", (NOW.date().isoformat(),)).fetchone()[0]
    # V25: the free plan is ONE 100/day quota shared with the results cycle. Lineups may use what results has not used
    # today (keeping 10 for it and 5 of margin), never less than its own 40.
    global LINEUP_DAILY
    res_used = 0
    ap = os.path.join(D, "odds", "alt_results.db")
    if os.path.exists(ap):
        A_ = sqlite3.connect(f"file:{ap}?mode=ro", uri=True)
        try:
            res_used = A_.execute("SELECT COALESCE(SUM(calls),0) FROM alt_usage WHERE provider='highlightly' AND substr(at,1,10)=?",
                                  (NOW.date().isoformat(),)).fetchone()[0]
        except sqlite3.Error:
            pass
        A_.close()
    LINEUP_DAILY = max(40, HL_SHARED_DAILY - 10 - res_used)       # leave the results cycle at least 10 more today
    st["results_used_today_calls"] = res_used
    # V25: quota reserved for the pregame captures still to come today (the UTC day resets at midnight); verification and
    # post-game scoring only use what is left, and every match id is cached so a capture costs one request
    midnight = datetime(NOW.year, NOW.month, NOW.day, tzinfo=timezone.utc) + timedelta(days=1)
    still = [r for r in P.execute("SELECT game_id, tip_utc FROM games WHERE status=1 AND tip_utc > ? AND tip_utc <= ?",
                                  (NOW.isoformat(), (midnight + timedelta(minutes=PREGAME_MIN)).isoformat()))]
    polled = {r[0]: r[1] for r in L.execute("SELECT game_id, COUNT(DISTINCT observed_at) FROM obs WHERE phase='PREGAME' GROUP BY game_id")}
    reserve = sum(max(0, PREGAME_PER_GAME - polled.get(g, 0)) for g, _ in still) + 2
    spare = max(0, LINEUP_DAILY - used - reserve)
    if spare <= 0:
        ver, post = [], []
    else:
        ver, post = ver[:max(0, spare // 2)], post[:max(0, spare - min(len(ver), spare // 2))]
    st.update({"used_today_calls": used, "daily_cap": LINEUP_DAILY, "pregame_reserve": reserve, "pregame_due": len(pre),
               "verification_due": len(ver), "postgame_due": len(post)})
    cached = {r[0]: r[1] for r in L.execute("SELECT game_id, match_id FROM match_ids")}
    api = Highlightly(key)
    errors = []
    if pre or ver or post:
        by_date = {}
        for g in pre + ver + post:
            by_date.setdefault(_dt(g["tip_utc"]).astimezone(ET).date().isoformat(), []).append(g)
        for d, gs in sorted(by_date.items()):
            if used + api.calls >= LINEUP_DAILY - 1:
                errors.append("DAILY_CAP"); break
            pairs = [(cached[g["game_id"]], g["game_id"]) for g in gs if g["game_id"] in cached]
            if len(pairs) < len(gs):                  # some match ids unknown: one /matches call for the date, then cached
                ms, err = api.matches(d)
                if err:
                    errors.append(f"{d}:{err}")
                    continue
                for m in ms:
                    eid, hn, an, sa = hl_match_fields(m)
                    gid, _ = match_event(hn, an, sa, gs, tidx)
                    if gid and gid not in cached:
                        cached[gid] = eid
                        L.execute("INSERT OR IGNORE INTO match_ids VALUES (?,?,?)", (gid, eid, NOW.isoformat()))
                        pairs.append((eid, gid))
            for eid, gid in pairs:
                if used + api.calls >= LINEUP_DAILY:
                    errors.append("DAILY_CAP")
                    break
                g = next(x for x in gs if x["game_id"] == gid)
                lu, err = api.lineups(eid)
                if err or lu is None:
                    errors.append(f"{gid}:{err or 'UNPARSEABLE'}")
                    continue
                roster, team_of = identities(P, gid)
                phase = "PREGAME" if NOW < _dt(g["tip_utc"]) else "POSTGAME"
                for side, tid in (("home", g["home_team_id"]), ("away", g["away_team_id"])):
                    rows = lu.get(side) or []
                    f5 = five_from_report(rows, roster, team_of, tid, directory)
                    ok = f5["starters"]
                    L.execute("INSERT OR IGNORE INTO obs VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                              (gid, tid, side, NOW.isoformat(), phase, round((_dt(g["tip_utc"]) - NOW).total_seconds() / 60, 1),
                               len(rows), f5["n_reported"], json.dumps(ok), f5["n_unidentified"], eid))
                    if phase == "POSTGAME" and gid in off and tid in off[gid]:
                        real = off[gid][tid]
                        L.execute("INSERT OR IGNORE INTO verify VALUES (?,?,?,?,?,?)",
                                  (gid, tid, NOW.isoformat(), len(set(ok) & real), int(set(ok) == real and len(real) == 5),
                                   int(f5["n_unidentified"] == 0)))
        L.execute("INSERT OR REPLACE INTO usage VALUES (?,?)", (NOW.isoformat(), api.calls))
        L.commit()
    # ---------------------------------------------------------------- latest pregame report per game/team (identified fives only)
    rep = {}
    for gid, tid, side, at, starters, n_st, n_un in L.execute(
            "SELECT game_id, team_id, side, observed_at, starters, n_starters, n_unidentified FROM obs WHERE phase='PREGAME' ORDER BY observed_at"):
        s = json.loads(starters)
        cur = rep.setdefault(gid, {}).get(side)
        complete = n_st == 5 and n_un == 0 and len(s) == 5
        entry = {"team_id": tid, "starters": s, "complete": complete, "observed_at": at,
                 "first_observed_at": cur["first_observed_at"] if cur and cur["starters"] == s else at,
                 "changed_from": (cur["starters"] if cur and cur["starters"] != s else (cur or {}).get("changed_from")),
                 "source": "Highlightly /lineups", "state": "REPORTED"}
        rep[gid][side] = entry
    json.dump({"generated_at": NOW.isoformat(timespec="seconds"), "games": rep}, open(os.path.join(D, "live", "lineups_reported.json"), "w"), indent=1)
    v = L.execute("SELECT COUNT(*), COALESCE(SUM(exact),0), COALESCE(SUM(n_common),0), COALESCE(SUM(identified),0) FROM verify").fetchone()
    pg = L.execute("SELECT COUNT(DISTINCT game_id), MIN(minutes_to_tip), MAX(minutes_to_tip) FROM obs WHERE phase='PREGAME' AND n_starters=5").fetchone()
    st.update({"state": "ERROR" if errors and not api.calls else "OK", "calls_this_run": api.calls, "errors": errors[:10],
               "verification_postgame": {"team_games": v[0], "exact_five": v[1], "starters_matched": v[2], "of": 5 * v[0],
                                         "fully_identified": v[3],
                                         "note": "post-game endpoint vs official box starters: correctness of the provider's five and of our player identification"},
               "pregame": {"games_with_full_five_before_tip": pg[0], "earliest_min_before_tip": pg[2], "latest_min_before_tip": pg[1]}})
    L.close(); P.close()
    json.dump(st, open(sp, "w"), indent=1)
    print(json.dumps(st, indent=1))


if __name__ == "__main__":
    main()
