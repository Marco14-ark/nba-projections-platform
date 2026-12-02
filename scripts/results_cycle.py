"""V20 autonomous final results from keyed, authorized APIs (Highlightly, DunkAPI). Runs inside nba-cycle, never blocks it.

Why: cdn.nba.com answers 403 to GitHub runners, so finished games stopped settling. Rules (nothing is ever fabricated):
 1. Budget: Highlightly <= HL_DAILY requests per UTC day (free plan 100); DunkAPI <= DK_MONTHLY credits per month (500).
    A pending game is retried at most every RETRY_H hours; nothing is fetched for games that already have a box.
 2. Raw/normalised provider data is stored ONLY in data/odds/alt_results.db (encrypted in the public state branch;
    the providers' terms forbid offering their data as files/datasets). Published pages show derived results only.
 3. VERIFICATION per provider: its boxes for games that already have an OFFICIAL NBA box are compared exactly
    (team points; pts/reb/ast/3PM/FGM/FGA/3PA per player; minutes within 1). VERIFIED needs >= MIN_VERIFIED games
    compared and >= 95 % exact. Until then the provider settles nothing.
 4. ACCEPTANCE of a pending game (no official box): provider VERIFIED + final + every player who logged minutes
    identified (NBA personId) + team minutes consistent with the periods played + score consistent with the
    match score when the provider gives one + agreement with the other provider when both have it.
    Accepted boxes -> table alt_boxes (one per game: PRIMARY KEY, INSERT OR IGNORE = no duplicates).
 5. Accepted games settle the published pregame distributions of the champion and every shadow (conditional
    scenarios are skipped unless every condition is decided by the box), logged to live/settlement_audit.jsonl.
An official box, if it ever arrives, always wins (the official path settles first; accepted alt boxes are kept for audit).
Without keys: state NO_KEY, nothing fetched."""
from __future__ import annotations
import gzip, json, os, re, sqlite3, sys
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from nba_platform.core.names import name_key, name_key_from_full
from nba_platform.core.timeutil import iso_duration_minutes
from nba_platform.db.store import Store
from nba_platform.odds.match import match_event, match_player, team_index
from nba_platform.pipeline.settle import pregame_snapshot, settle_published
from nba_platform.sources.results_providers import DunkAPI, Highlightly, hl_match_fields
from nba_platform.sources.teams import TEAMS

D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")
NOW = datetime.fromisoformat(os.environ["ALT_NOW"]) if os.environ.get("ALT_NOW") else datetime.now(timezone.utc)
ET = ZoneInfo("America/New_York")
HL_DAILY, DK_MONTHLY = 55, 450         # V23: Highlightly 100/day shared with lineups_cycle (<= 40)
RETRY_H, LOOKBACK_D, MIN_AFTER_TIP_H = 2, 21, 3
GATED_MIN = 20              # GATED verification needs at least this many official games compared
VERIFY_TARGET = 30          # official games compared before the verdict is final (status is recomputed on every run)
MIN_VERIFIED, MIN_EXACT_SHARE = 10, 0.95
# parsed data, attempts and verification belong to one parser version: a parser fix re-verifies from scratch
TAG = {"highlightly": f"highlightly@v{Highlightly.PARSER_VERSION}", "dunkapi": f"dunkapi@v{DunkAPI.PARSER_VERSION}"}
COMPARE = ("pts", "reb", "ast", "fg3m", "fgm", "fga", "fg3a")
COMPARE_RULE = "v2"
# V29: accepted Highlightly boxes parsed before V25 lack FTA/FTM/TOV/OREB/DREB (and V27 fields). A low-priority backfill
# re-fetches those games (free daily budget, after pregame lineups and pending results) and stores ONLY the missing
# fields in alt_box_supplements, and only when every verified field (minutes, pts/reb/ast/3PM/FGM/FGA/3PA, played) of
# every player is identical to the accepted box. The accepted box itself is never changed (append-only).
SUPP_FIELDS = (("freeThrowsAttempted", "fta"), ("freeThrowsMade", "ftm"), ("turnovers", "tov"), ("reboundsOffensive", "oreb"),
               ("reboundsDefensive", "dreb"), ("steals", "stl"), ("blocks", "blk"), ("foulsPersonal", "pf"), ("plusMinusPoints", "plus_minus"))
CORE = (("points", "pts"), ("reboundsTotal", "reb"), ("assists", "ast"), ("threePointersMade", "fg3m"), ("fieldGoalsMade", "fgm"),
        ("fieldGoalsAttempted", "fga"), ("threePointersAttempted", "fg3a"))
BACKFILL_MAX_CALLS, BACKFILL_RETRY_H = 12, 20


def supplement_from(box: dict, rows: list[dict]) -> tuple[dict | None, str]:
    """Missing fields of an accepted box from a re-fetched parse, or (None, reason) if any verified field differs."""
    new = {r["player_id"]: r for r in rows}
    out = {}
    for key in ("homeTeam", "awayTeam"):
        for p in box[key]["players"]:
            pid = f"P{p['personId']}"
            r = new.get(pid)
            if r is None:
                return None, f"{pid} missing in the re-fetched box"
            stt = p.get("statistics") or {}
            if (p.get("played") == "1") != bool(r["played"]):
                return None, f"{pid} played differs"
            if abs((iso_duration_minutes(stt.get("minutes")) or 0.0) - (r["minutes"] or 0.0)) > 0.02:
                return None, f"{pid} minutes differ"
            for bk, rk in CORE:
                if (stt.get(bk) or 0) != (r.get(rk) or 0):
                    return None, f"{pid} {bk} differs"
            add = {bk: r.get(rk) for bk, rk in SUPP_FIELDS if stt.get(bk) is None and r.get(rk) is not None}
            if p.get("played") == "1" and stt.get("freeThrowsAttempted") is None and "freeThrowsAttempted" not in add:
                return None, f"{pid} FTA still missing"
            if add:
                out[pid] = add
    return (out, "ok") if out else (None, "nothing missing")         # v2: < 1 official minute with every stat 0 equals a whole-minute provider's 0
SCHEMA = """CREATE TABLE IF NOT EXISTS alt_results (provider TEXT, event_id TEXT, game_id TEXT, fetched_at TEXT, payload TEXT,
              PRIMARY KEY (provider, event_id, fetched_at));
            CREATE TABLE IF NOT EXISTS alt_attempts (provider TEXT, game_id TEXT, at TEXT, outcome TEXT, PRIMARY KEY (provider, game_id, at));
            CREATE TABLE IF NOT EXISTS alt_validation (provider TEXT, game_id TEXT, exact INTEGER, problems TEXT, checked_at TEXT,
              PRIMARY KEY (provider, game_id));
            CREATE TABLE IF NOT EXISTS alt_usage (provider TEXT, at TEXT, calls INTEGER, credits INTEGER, PRIMARY KEY (provider, at));
            CREATE TABLE IF NOT EXISTS alt_boxes (game_id TEXT PRIMARY KEY, provider TEXT, box TEXT, checks TEXT, accepted_at TEXT);
            CREATE TABLE IF NOT EXISTS alt_settled (game_id TEXT, db TEXT, provider TEXT, settled_at TEXT, result TEXT, PRIMARY KEY (game_id, db));
            CREATE TABLE IF NOT EXISTS alt_box_supplements (game_id TEXT PRIMARY KEY, provider TEXT, fields TEXT, fetched_at TEXT,
              checks TEXT, added_at TEXT);
            CREATE TABLE IF NOT EXISTS alt_backfill_attempts (game_id TEXT, at TEXT, outcome TEXT, PRIMARY KEY (game_id, at));
            CREATE TRIGGER IF NOT EXISTS trg_abs_upd BEFORE UPDATE ON alt_box_supplements BEGIN SELECT RAISE(ABORT,'alt_box_supplements is append-only'); END;
            CREATE TRIGGER IF NOT EXISTS trg_abs_del BEFORE DELETE ON alt_box_supplements BEGIN SELECT RAISE(ABORT,'alt_box_supplements is append-only'); END;
            CREATE TRIGGER IF NOT EXISTS trg_ab_upd BEFORE UPDATE ON alt_boxes BEGIN SELECT RAISE(ABORT,'alt_boxes is append-only'); END;
            CREATE TRIGGER IF NOT EXISTS trg_ab_del BEFORE DELETE ON alt_boxes BEGIN SELECT RAISE(ABORT,'alt_boxes is append-only'); END;"""


def official_rows(arch):
    out = {}
    if not os.path.exists(arch):
        return out
    with gzip.open(arch, "rt") as f:
        for line in f:
            if not line.strip():
                continue
            b = json.loads(line)["box"]
            if int(b.get("gameStatus", 0)) != 3:
                continue
            rows = []
            for side in ("homeTeam", "awayTeam"):
                for p in b[side]["players"]:
                    st = p.get("statistics") or {}
                    v = lambda k: st.get(k, 0) or 0
                    rows.append({"player_id": f"P{p['personId']}", "played": int(str(p.get("played", "0")) == "1"),
                                 "minutes": iso_duration_minutes(st.get("minutes")) or 0.0, "pts": v("points"), "reb": v("reboundsTotal"),
                                 "ast": v("assists"), "fg3m": v("threePointersMade"), "fgm": v("fieldGoalsMade"),
                                 "fga": v("fieldGoalsAttempted"), "fg3a": v("threePointersAttempted")})
            out[b["gameId"]] = (rows, (int(b["homeTeam"]["score"]), int(b["awayTeam"]["score"])), int(b.get("period") or 4))
    return out


def map_rows(p, roster, directory, team_ids):
    """normalised provider result -> settlement rows keyed by NBA personId. (rows|None, problems)."""
    rows, problems = [], []
    for pl in p["players"]:
        played = (pl["minutes"] or 0) > 0 and not pl.get("dnp")
        if pl["side"] not in ("home", "away"):
            if played:
                problems.append(f"unknown team for {pl['name']}")
            continue
        k = name_key_from_full(pl["name"]) if pl["name"] else None
        pid = match_player(k, roster)[0]
        if pid is None and k:
            cand = directory.get(k) or []
            pid = cand[0] if len(cand) == 1 else None
        if pid is None and pl["name"]:
            # the same person written in another order: compound given name ('Yanic Konan | Niederhauser') or
            # family name first ('Yang | Hansen' listed as 'Hansen Yang'); exact keys only, unique match required
            parts = pl["name"].split()
            alts = {name_key(" ".join(parts[:-1]), parts[-1]), name_key(parts[-1], " ".join(parts[:-1]))} - {k} if len(parts) > 1 else set()
            hits = {roster[a] for a in alts if a in roster} or {x for a in alts for x in (directory.get(a) or [])}
            pid = hits.pop() if len(hits) == 1 else None
        if pid is None:
            if played:
                problems.append(f"unmatched player with minutes: {pl['name']}")
            continue
        if played and any(pl[x] is None for x in ("pts", "reb", "ast", "fg3m")):
            problems.append(f"missing stats for {pl['name']}")
        # 0 whole minutes and every stat 0 without an explicit DNP flag: may have played seconds -> AMBIGUOUS (props stay pending)
        ambiguous = (not played and pl.get("dnp") is None and (pl["minutes"] is not None and pl["minutes"] == 0)
                     and all((pl[x] or 0) == 0 for x in ("pts", "reb", "ast", "fg3m", "fga", "fgm", "fg3a")))
        rows.append({"player_id": pid, "team_id": team_ids[pl["side"]], "side": pl["side"], "played": int(played), "ambiguous": ambiguous,
                     "available": int(played), "starter": pl.get("starter"), "minutes": pl["minutes"] or 0.0,
                     **{x: pl[x] or 0 for x in ("pts", "reb", "ast", "fg3m", "fgm", "fga", "fg3a")},
                     **{x: pl.get(x) for x in ("fta", "ftm", "tov", "oreb", "dreb", "stl", "blk", "pf", "plus_minus")}})     # None when absent (never 0)
    if len({r["player_id"] for r in rows}) != len(rows):
        problems.append("one NBA player matched twice")
    return (None, problems) if problems else (rows, [])


def compare(off_rows, alt_rows, off_score, alt_score):
    bad = []
    if tuple(off_score) != tuple(alt_score):
        bad.append(f"score {off_score} vs {alt_score}")
    a = {r["player_id"]: r for r in alt_rows}
    for o in off_rows:
        if not o["played"]:
            continue
        r = a.get(o["player_id"])
        if r is None or not r["played"]:
            # whole-minute providers show < 1 official minute as 0: identical when every stat is 0 in both sources
            if float(o["minutes"]) < 1.0 and all(float(o[k]) == 0 for k in COMPARE) and (r is None or all(float(r[k]) == 0 for k in COMPARE)):
                continue
            bad.append(f"{o['player_id']} missing")
            continue
        for k in COMPARE:
            if float(o[k]) != float(r[k]):
                bad.append(f"{o['player_id']} {k} {o[k]} vs {r[k]}")
        if abs(float(o["minutes"]) - float(r["minutes"])) > 1.0:
            bad.append(f"{o['player_id']} minutes {o['minutes']:.1f} vs {r['minutes']:.1f}")
    extra = {p for p, r in a.items() if r["played"]} - {o["player_id"] for o in off_rows if o["played"]}
    return bad + [f"{p} played only in provider" for p in sorted(extra)]


def minutes_consistent(rows):
    """Each team's minutes must equal 240 + 25 per overtime (5 players on court), within rounding of the provider."""
    for side in ("home", "away"):
        tot = sum(r["minutes"] for r in rows if r["side"] == side)
        n = sum(1 for r in rows if r["side"] == side and r["played"])
        if not any(abs(tot - (240 + 25 * ot)) <= max(3.0, 0.5 * n) for ot in range(0, 5)):
            return False, f"{side} minutes {tot:.1f}"
    return True, None


def gate_ok(p, rows, ind):
    """Per-game acceptance gate: team minutes consistent with the periods played, provider score consistent with its own
    box, and the players' points adding up EXACTLY to an independent final score. -> (ok, reason)."""
    ok_m, why = minutes_consistent(rows)
    if p.get("score_check") is False or not ok_m:
        return False, f"score/minutes inconsistent {why or ''}".strip()
    sums = (int(sum(r["pts"] for r in rows if r["side"] == "home")), int(sum(r["pts"] for r in rows if r["side"] == "away")))
    if sums != (ind["home"], ind["away"]) or (p["home_pts"], p["away_pts"]) != sums:
        return False, "player points do not add up to the independent final score"
    return True, None


def status_of(rdb, prov):
    """VERIFIED when either
      EXACT: >= MIN_VERIFIED official games compared and >= 95 % identical, or
      GATED: >= GATED_MIN games compared, EVERY game with a disagreement was rejected by the per-game gate, and the gate
             passed >= 90 % of the identical games (it is not just rejecting everything). Then only games that pass the
             same gate are accepted, so the measured error rate among accepted verification games is 0."""
    n, ok = rdb.execute("SELECT COUNT(*), COALESCE(SUM(exact),0) FROM alt_validation WHERE provider=? AND exact >= 0", (prov,)).fetchone()
    bad_passed = rdb.execute("SELECT COUNT(*) FROM alt_validation WHERE provider=? AND exact = 0 AND gate_pass = 1", (prov,)).fetchone()[0]
    bad_unknown = rdb.execute("SELECT COUNT(*) FROM alt_validation WHERE provider=? AND exact = 0 AND gate_pass IS NULL", (prov,)).fetchone()[0]
    good_pass = rdb.execute("SELECT COUNT(*) FROM alt_validation WHERE provider=? AND exact = 1 AND gate_pass = 1", (prov,)).fetchone()[0]
    if n >= MIN_VERIFIED and ok >= MIN_EXACT_SHARE * n:
        st, mode = "VERIFIED", "EXACT"
    elif n >= GATED_MIN and bad_passed == 0 and bad_unknown == 0 and ok and good_pass >= 0.9 * ok:
        st, mode = "VERIFIED", "GATED"
    else:
        st, mode = ("FAILED" if n >= MIN_VERIFIED else "PENDING"), None
    return {"games_compared": n, "games_exact": ok, "status": st, "mode": mode,
            "gate": {"wrong_games_rejected": (n - ok) - bad_passed - bad_unknown, "wrong_games_passed": bad_passed,
                     "exact_games_passed": good_pass},
            "games_unidentified": rdb.execute("SELECT COUNT(*) FROM alt_validation WHERE provider=? AND exact < 0", (prov,)).fetchone()[0]}


def to_nba_box(gid, g, rows, home_pts, away_pts, names, provider):
    """Accepted rows -> the archive's box shape (consumers read it exactly like an official box; `_source` says it is not)."""
    def iso(m):
        s = round((m or 0) * 60)
        return f"PT{s // 60:02d}M{s % 60:02d}.00S"
    box = {"gameId": gid, "gameStatus": 3, "gameTimeUTC": g["tip_utc"], "_source": provider, "_source_note": "verified alternate box score"}
    for side, key, pts in (("home", "homeTeam", home_pts), ("away", "awayTeam", away_pts)):
        pls = []
        for r in rows:
            if r["side"] != side:
                continue
            fn, ln = names.get(r["player_id"], ("", ""))
            pls.append({"personId": int(r["player_id"][1:]), "firstName": fn, "familyName": ln,
                        "played": "1" if r["played"] else ("?" if r.get("ambiguous") else "0"),
                        "starter": ("1" if r["starter"] else "0") if r["starter"] is not None else None,
                        "statistics": {"minutes": iso(r["minutes"]), "points": r["pts"], "reboundsTotal": r["reb"], "assists": r["ast"],
                                       "threePointersMade": r["fg3m"], "fieldGoalsMade": r["fgm"], "fieldGoalsAttempted": r["fga"],
                                       "threePointersAttempted": r["fg3a"],
                                       **{k: r.get(x) for k, x in (("freeThrowsAttempted", "fta"), ("freeThrowsMade", "ftm"), ("turnovers", "tov"),
                                                                   ("reboundsOffensive", "oreb"), ("reboundsDefensive", "dreb"), ("steals", "stl"),
                                                                   ("blocks", "blk"), ("foulsPersonal", "pf"), ("plusMinusPoints", "plus_minus"))
                                          if r.get(x) is not None}}})
        box[key] = {"teamId": g[f"{side}_team_id"], "score": pts, "players": pls}
    return box


def main():
    os.makedirs(os.path.join(D, "odds"), exist_ok=True)
    sp = os.path.join(D, "odds", "alt_results_status.json")
    st = {"checked_at": NOW.isoformat(timespec="seconds"), "providers": {}}
    keys = {"highlightly": os.environ.get("HIGHLIGHTLY_API_KEY", "").strip(), "dunkapi": os.environ.get("DUNKAPI_KEY", "").strip()}
    if not os.environ.get("ODDS_STATE_KEY", "").strip():
        st["state"] = "NO_STATE_KEY"                      # provider data may never be stored in clear
        json.dump(st, open(sp, "w"), indent=1); print(json.dumps(st)); return
    pdb = os.path.join(D, "live", "prospective.db")
    c = sqlite3.connect(f"file:{pdb}?mode=ro", uri=True); c.row_factory = sqlite3.Row
    games = [dict(g) for g in c.execute("SELECT * FROM games WHERE tip_utc >= ? AND tip_utc <= ?",
                                        ((NOW - timedelta(days=LOOKBACK_D)).isoformat(), (NOW - timedelta(hours=MIN_AFTER_TIP_H)).isoformat()))]
    names, directory = {}, {}
    for r in c.execute("SELECT player_id, name_key, first_name, last_name FROM players"):
        names[r["player_id"]] = (r["first_name"] or "", r["last_name"] or "")
        directory.setdefault(r["name_key"], []).append(r["player_id"])
    c.close()
    # official team rosters (stats.nba.com commonteamroster, captured with the bundles): identify players who have not
    # appeared in an official box yet (rookies, two-way), by NBA personId
    import glob as _glob
    from nba_platform.core.names import name_key_from_full as _nk
    for f_ in sorted(_glob.glob(os.path.join(D, "live", "bundle_*.json")), reverse=True):
        b_ = json.load(open(f_))
        if b_.get("rosters"):
            for rr in b_["rosters"]:
                pid_ = f"P{rr['PLAYER_ID']}"
                k_ = _nk(str(rr.get("PLAYER", "")))
                if pid_ not in names and k_:
                    parts = str(rr.get("PLAYER", "")).split(" ", 1)
                    names[pid_] = (parts[0], parts[1] if len(parts) > 1 else "")
                    directory.setdefault(k_, []).append(pid_)
            break
    gmap = {g["game_id"]: g for g in games}
    rdb = sqlite3.connect(os.path.join(D, "odds", "alt_results.db")); rdb.executescript(SCHEMA)
    _vc = {r[1] for r in rdb.execute("PRAGMA table_info(alt_validation)")}
    if "gate_pass" not in _vc:
        rdb.execute("ALTER TABLE alt_validation ADD COLUMN gate_pass INTEGER")
    if "rule" not in _vc:
        rdb.execute("ALTER TABLE alt_validation ADD COLUMN rule TEXT")
    off = official_rows(os.path.join(D, "s2627", "nba_2026_27_pbp_box.jsonl.gz"))
    accepted = {r[0] for r in rdb.execute("SELECT game_id FROM alt_boxes")}
    pending = [g for g in games if g["game_id"] not in off and g["game_id"] not in accepted]
    tidx = team_index([{"team_id": t[0], "tricode": t[1], "city": t[2], "name": t[3]} for t in TEAMS])

    def roster_of(gid):
        s0 = Store(pdb)
        snap = s0.q("SELECT snapshot_id FROM forecast_snapshots WHERE game_id=? ORDER BY created_at DESC LIMIT 1", (gid,))
        if not snap:
            return {}
        pids = {r[0] for r in s0.q("SELECT DISTINCT player_id FROM prop_forecasts WHERE snapshot_id=?", (snap[0][0],))}
        keyof = {pid: k for k, v in directory.items() for pid in v}
        return {keyof[x]: x for x in pids if keyof.get(x)}

    def latest(prov):
        out = {}
        for gid, payload in rdb.execute("SELECT game_id, payload FROM alt_results WHERE provider=? AND game_id IS NOT NULL ORDER BY fetched_at", (TAG[prov],)):
            out[gid] = json.loads(payload)
        return out

    month = NOW.strftime("%Y-%m")
    for prov, cls in (("highlightly", Highlightly), ("dunkapi", DunkAPI)):
        ptag = TAG[prov]
        ps = {"key": bool(keys[prov])}
        st["providers"][prov] = ps
        if not keys[prov]:
            ps["state"] = "NO_KEY"
            continue
        used_day = rdb.execute("SELECT COALESCE(SUM(calls),0) FROM alt_usage WHERE provider=? AND substr(at,1,10)=?", (prov, NOW.date().isoformat())).fetchone()[0]
        used_month = rdb.execute("SELECT COALESCE(SUM(credits),0) FROM alt_usage WHERE provider=? AND substr(at,1,7)=?", (prov, month)).fetchone()[0]
        if prov == "highlightly":                 # V26: shared free plan; pregame lineups keep their reserve
            from nba_platform.sources.hl_budget import available as _hl_available
            budget = min(HL_DAILY - used_day, _hl_available(D, NOW, "results"))
        else:
            budget = (DK_MONTHLY - used_month) // 5
        ps.update({"used_today_calls": used_day, "used_month_credits": used_month})
        have = latest(prov)
        vstat = status_of(rdb, ptag)
        # what to fetch: pending games (retry spacing), plus official games for verification while not VERIFIED
        def due(gid):
            last = rdb.execute("SELECT MAX(at) FROM alt_attempts WHERE provider=? AND game_id=?", (ptag, gid)).fetchone()[0]
            return not last or (NOW - datetime.fromisoformat(last)).total_seconds() >= RETRY_H * 3600
        accepted = {r[0] for r in rdb.execute("SELECT game_id FROM alt_boxes")}
        want = [g for g in pending if g["game_id"] not in accepted and due(g["game_id"])]
        if vstat["status"] != "VERIFIED":
            done_v = {r[0] for r in rdb.execute("SELECT game_id FROM alt_validation WHERE provider=?", (ptag,))}
            ver = sorted([g for g in games if g["game_id"] in off and g["game_id"] not in done_v and g["game_id"] not in have and due(g["game_id"])],
                         key=lambda g: g["tip_utc"], reverse=True)[:max(0, VERIFY_TARGET - vstat["games_compared"] - vstat["games_unidentified"])][:12]
            want = ver + want                     # keep verifying (PENDING or FAILED) up to VERIFY_TARGET official games
        if not want:
            ps["state"] = "NOTHING_TO_DO"
        elif budget <= 1:
            ps["state"] = "BUDGET"
        else:
            api = cls(keys[prov])
            by_date = {}
            for g in want:
                by_date.setdefault(datetime.fromisoformat(g["tip_utc"].replace("Z", "+00:00")).astimezone(ET).date().isoformat(), []).append(g)
            fetched, errors = 0, []
            for d, gs in sorted(by_date.items(), reverse=True):
                if api.calls >= budget - 1:
                    break
                ms, err = api.matches(d)
                if err:
                    errors.append(f"{d}:{err}")
                    if err in ("HTTP_401", "HTTP_403", "HTTP_402", "HTTP_429"):
                        break
                    continue
                for m in ms:
                    eid, hn, an, sa = (hl_match_fields(m) if prov == "highlightly" else DunkAPI.match_fields(m))
                    gid, _ = match_event(hn, an, sa, gs, tidx)
                    if gid is None or api.calls >= budget:
                        continue
                    if not cls.is_final(m):
                        rdb.execute("INSERT OR IGNORE INTO alt_attempts VALUES (?,?,?,?)", (ptag, gid, NOW.isoformat(), "NOT_FINAL"))
                        continue
                    raw, err = api.box(eid)
                    p = cls.parse(m, raw) if not err else None
                    rdb.execute("INSERT OR IGNORE INTO alt_attempts VALUES (?,?,?,?)", (ptag, gid, NOW.isoformat(), err or ("OK" if p else "UNPARSEABLE")))
                    if p:
                        rdb.execute("INSERT OR IGNORE INTO alt_results VALUES (?,?,?,?,?)", (ptag, p["event_id"], gid, NOW.isoformat(), json.dumps(p)))
                        fetched += 1
                for g in gs:          # games the provider did not list on that date
                    if not rdb.execute("SELECT 1 FROM alt_attempts WHERE provider=? AND game_id=? AND at=?", (ptag, g["game_id"], NOW.isoformat())).fetchone():
                        rdb.execute("INSERT OR IGNORE INTO alt_attempts VALUES (?,?,?,?)", (ptag, g["game_id"], NOW.isoformat(), "NOT_LISTED"))
            rdb.execute("INSERT OR REPLACE INTO alt_usage VALUES (?,?,?,?)", (prov, NOW.isoformat(), api.calls, api.credits))
            rdb.commit()
            ps.update({"state": "ERROR" if errors and not fetched else "OK", "calls": api.calls, "credits": api.credits,
                       "fetched": fetched, "errors": errors[:5]})
        # verification against official boxes
        for gid, p in latest(prov).items():
            prev_v = rdb.execute("SELECT exact, gate_pass, rule FROM alt_validation WHERE provider=? AND game_id=?", (ptag, gid)).fetchone()
            # re-validate: unidentified players (identities may improve) or a row checked under an older comparison rule
            if gid in off and (prev_v is None or prev_v[0] < 0 or prev_v[1] is None or prev_v[2] != COMPARE_RULE):
                g = gmap.get(gid)
                if not g:
                    continue
                rows, probs = map_rows(p, roster_of(gid), directory, {"home": g["home_team_id"], "away": g["away_team_id"]})
                exact = -1 if rows is None else int(not (probs := compare(off[gid][0], rows, off[gid][1], (p["home_pts"], p["away_pts"]))))
                # would the per-game acceptance gate (used for pending games) have let this box through?
                gate = int(rows is not None and gate_ok(p, rows, {"home": off[gid][1][0], "away": off[gid][1][1]})[0])
                rdb.execute("INSERT OR REPLACE INTO alt_validation (provider, game_id, exact, problems, checked_at, gate_pass, rule) VALUES (?,?,?,?,?,?,?)",
                            (ptag, gid, exact, json.dumps(probs[:20]), NOW.isoformat(), gate, COMPARE_RULE))
        rdb.commit()
        ps["validation"] = {**status_of(rdb, ptag), "parser": ptag}
        # what disagreed, without the numbers (field names and identities only)
        ps["validation_problems"] = {gid: sorted({re.sub(r"\s[-\d.]+\s+vs\s+[-\d.]+$", "", x) for x in json.loads(pr)})[:8]
                                     for gid, ex, pr in rdb.execute("SELECT game_id, exact, problems FROM alt_validation WHERE provider=? AND exact != 1", (ptag,))}

    # independent final scores (The Odds API, verified against official boxes) for the per-game cross-check
    from nba_platform.results.finals import final_scores as _fs
    IND_SCORES = {k: v for k, v in _fs(D, {}).items() if not v["has_box"]}
    # acceptance of pending games
    verified = [p for p in ("highlightly", "dunkapi") if status_of(rdb, TAG[p])["status"] == "VERIFIED"]
    lat = {p: latest(p) for p in ("highlightly", "dunkapi")}
    acc, skipped = [], {}
    for g in pending:
        gid = g["game_id"]
        if rdb.execute("SELECT 1 FROM alt_boxes WHERE game_id=?", (gid,)).fetchone():
            continue
        cands = {}
        for prov in ("highlightly", "dunkapi"):
            p = lat[prov].get(gid)
            if not p:
                continue
            rows, probs = map_rows(p, roster_of(gid), directory, {"home": g["home_team_id"], "away": g["away_team_id"]})
            if rows is None:
                skipped[f"{prov}:{gid}"] = probs[:5]; continue
            if not p.get("final"):
                skipped[f"{prov}:{gid}"] = ["not final"]; continue
            ind = IND_SCORES.get(gid)
            if ind is None:
                skipped[f"{prov}:{gid}"] = ["waiting for an independent final score"]; continue
            ok_g, why = gate_ok(p, rows, ind)
            if not ok_g:
                skipped[f"{prov}:{gid}"] = [why]; continue
            cands[prov] = (p, rows)
        if len(cands) == 2:                              # both have it: they must agree exactly
            (p1, r1), (p2, r2) = cands["highlightly"], cands["dunkapi"]
            diff = compare(r1, r2, (p1["home_pts"], p1["away_pts"]), (p2["home_pts"], p2["away_pts"]))
            if diff:
                skipped[gid] = ["providers disagree"] + diff[:4]; continue
        use = next((p for p in verified if p in cands), None)
        if use is None:
            if cands:
                skipped[gid] = ["provider not VERIFIED yet against official boxes"]
            continue
        p, rows = cands[use]
        checks = {"verified_provider": use, "validation": status_of(rdb, TAG[use]), "parser": TAG[use], "cross_checked_with": [x for x in cands if x != use],
                  "minutes_consistent": True, "score_check": p.get("score_check")}
        box = to_nba_box(gid, g, rows, p["home_pts"], p["away_pts"], names, use)
        rdb.execute("INSERT OR IGNORE INTO alt_boxes VALUES (?,?,?,?,?)", (gid, use, json.dumps(box), json.dumps(checks), NOW.isoformat()))
        acc.append(gid)
    rdb.commit()
    st["accepted"] = acc
    st["skipped"] = skipped
    # settlement of accepted boxes in every category DB (champion + shadows), once per (game, db)
    dbs = {"PROSPECTIVE": pdb, **{f[7:-3]: os.path.join(D, "live", f) for f in sorted(os.listdir(os.path.join(D, "live")))
                                  if f.startswith("shadow_") and f.endswith(".db")}}
    settled = []
    for gid, prov, box_s in rdb.execute("SELECT game_id, provider, box FROM alt_boxes").fetchall():
        if gid in off:
            continue                                      # official box exists: the official path settles it
        box = json.loads(box_s)
        rows = [{"player_id": f"P{p['personId']}", "team_id": box[k]["teamId"], "played": int(p["played"] == "1"),
                 "available": int(p["played"] == "1"), "minutes": iso_duration_minutes(p["statistics"]["minutes"]) or 0.0,
                 "pts": p["statistics"]["points"], "reb": p["statistics"]["reboundsTotal"], "ast": p["statistics"]["assists"],
                 "fg3m": p["statistics"]["threePointersMade"]} for k in ("homeTeam", "awayTeam") for p in box[k]["players"]]
        hs, as_ = box["homeTeam"]["score"], box["awayTeam"]["score"]
        for name, dbp in dbs.items():
            if rdb.execute("SELECT 1 FROM alt_settled WHERE game_id=? AND db=?", (gid, name)).fetchone():
                continue
            s = Store(dbp)
            g = s.q("SELECT * FROM games WHERE game_id=?", (gid,))
            snap = pregame_snapshot(s, gid, g[0]["tip_utc"]) if g else None
            if not snap:
                continue
            if s.q("SELECT 1 FROM forecast_publications WHERE snapshot_id=? AND publication='CONDITIONAL'", (snap["snapshot_id"],)):
                # scenario matching needs the official inactive list (dressed vs not), which providers do not give
                st.setdefault("conditional_not_settled", []).append(f"{gid}:{name}")
                continue
            s.upsert_game({**dict(g[0]), "status": 3, "home_score": hs, "away_score": as_})
            r = settle_published(s, gid, rows, hs, as_)
            s.commit()
            rdb.execute("INSERT OR IGNORE INTO alt_settled VALUES (?,?,?,?,?)", (gid, name, prov, NOW.isoformat(), r.get("status")))
            settled.append({"game_id": gid, "db": name, "status": r.get("status")})
            with open(os.path.join(D, "live", "settlement_audit.jsonl"), "a") as f:
                f.write(json.dumps({"at": NOW.isoformat(), "run_id": os.environ.get("GITHUB_RUN_ID"), "game_id": gid, "db": name, "source": prov.upper(),
                                    "validation": status_of(rdb, TAG.get(prov, prov)), "result": r.get("status")}) + "\n")
    rdb.commit()
    st["settled"] = settled
    st["pending_games"] = [g["game_id"] for g in pending if not rdb.execute("SELECT 1 FROM alt_boxes WHERE game_id=?", (g["game_id"],)).fetchone()]
    st["backfill"] = backfill(rdb, keys, off, names, directory, roster_of)
    json.dump(st, open(sp, "w"), indent=1, default=str)
    print(json.dumps(st, indent=1, default=str))


def backfill(rdb, keys, off, names, directory, roster_of):
    """V29 low-priority FTA backfill (see SUPP_FIELDS). Budget: what the shared plan allows for results, minus what this
    run already used, capped at BACKFILL_MAX_CALLS; one matches() call per date + one box() call per game."""
    if not keys.get("highlightly"):
        return {"state": "NO_KEY"}
    done = {r[0] for r in rdb.execute("SELECT game_id FROM alt_box_supplements")}
    need, waiting = [], {}
    for gid, prov, box_s in rdb.execute("SELECT game_id, provider, box FROM alt_boxes"):
        if gid in off or gid in done or prov != "highlightly":
            continue
        box = json.loads(box_s)
        if any(p.get("played") == "1" and (p.get("statistics") or {}).get("freeThrowsAttempted") is None
               for k in ("homeTeam", "awayTeam") for p in box[k]["players"]):
            last = rdb.execute("SELECT MAX(at) FROM alt_backfill_attempts WHERE game_id=?", (gid,)).fetchone()[0]
            if not last or (NOW - datetime.fromisoformat(last)).total_seconds() >= BACKFILL_RETRY_H * 3600:
                need.append((gid, box))
            else:                                    # V30: visible, not silently "nothing to do"
                why = rdb.execute("SELECT outcome FROM alt_backfill_attempts WHERE game_id=? ORDER BY at DESC LIMIT 1", (gid,)).fetchone()
                waiting[gid] = {"last_attempt": last, "reason": why[0] if why else None}
    out = {"missing_fields_games": len(need), "waiting_retry": waiting, "supplemented": [], "failed": {}}
    if not need:
        out["state"] = "NOTHING_TO_DO"
        return out
    from nba_platform.sources.hl_budget import available as _hl_available
    used_day = rdb.execute("SELECT COALESCE(SUM(calls),0) FROM alt_usage WHERE provider='highlightly' AND substr(at,1,10)=?",
                           (NOW.date().isoformat(),)).fetchone()[0]
    budget = min(BACKFILL_MAX_CALLS, HL_DAILY - used_day, _hl_available(D, NOW, "results"))
    if budget < 2:
        out["state"] = "BUDGET"
        return out
    c = sqlite3.connect(f"file:{os.path.join(D, 'live', 'prospective.db')}?mode=ro", uri=True); c.row_factory = sqlite3.Row
    gm = {gid: dict(c.execute("SELECT * FROM games WHERE game_id=?", (gid,)).fetchone() or {}) for gid, _ in need}
    c.close()
    tidx = team_index([{"team_id": t[0], "tricode": t[1], "city": t[2], "name": t[3]} for t in TEAMS])
    by_date = {}
    for gid, box in need:
        g = gm.get(gid)
        if g:
            by_date.setdefault(datetime.fromisoformat(g["tip_utc"].replace("Z", "+00:00")).astimezone(ET).date().isoformat(), []).append((gid, box))
    api = Highlightly(keys["highlightly"])
    for d, lst in sorted(by_date.items(), reverse=True):
        if api.calls >= budget - 1:
            break
        ms, err = api.matches(d)
        if err:
            out["failed"][d] = err
            if err in ("HTTP_401", "HTTP_403", "HTTP_402", "HTTP_429"):
                break
            continue
        gs = [gm[gid] for gid, _ in lst]
        for m in ms:
            eid, hn, an, sa = hl_match_fields(m)
            gid, _ = match_event(hn, an, sa, gs, tidx)
            box = next((b for g_, b in lst if g_ == gid), None)
            if box is None or api.calls >= budget:
                continue
            raw, err = api.box(eid)
            p = Highlightly.parse(m, raw) if not err else None
            if not p:
                rdb.execute("INSERT OR IGNORE INTO alt_backfill_attempts VALUES (?,?,?)", (gid, NOW.isoformat(), err or "UNPARSEABLE"))
                continue
            rdb.execute("INSERT OR IGNORE INTO alt_results VALUES (?,?,?,?,?)", (TAG["highlightly"], p["event_id"], gid, NOW.isoformat(), json.dumps(p)))
            g = gm[gid]
            rows, probs = map_rows(p, roster_of(gid), directory, {"home": g["home_team_id"], "away": g["away_team_id"]})
            sup, why = supplement_from(box, rows) if rows is not None else (None, "identification failed")
            rdb.execute("INSERT OR IGNORE INTO alt_backfill_attempts VALUES (?,?,?)", (gid, NOW.isoformat(), why))
            if sup:
                rdb.execute("INSERT OR IGNORE INTO alt_box_supplements VALUES (?,?,?,?,?,?)",
                            (gid, "highlightly", json.dumps(sup), NOW.isoformat(),
                             json.dumps({"core_fields_identical": True, "fields": sorted({k for v in sup.values() for k in v})}), NOW.isoformat()))
                out["supplemented"].append(gid)
            else:
                out["failed"][gid] = why
    rdb.execute("INSERT OR REPLACE INTO alt_usage VALUES (?,?,?,?)", ("highlightly", NOW.isoformat() + "#backfill", api.calls, api.credits))
    rdb.commit()
    out.update({"state": "OK", "calls": api.calls})
    return out


if __name__ == "__main__":
    main()
