"""Server-side equivalent of scripts/mac/capture_bundle.js (for a free CI runner such as GitHub Actions).
  python scripts/fetch_capture.py OUT.json [--archive ARCHIVE.jsonl.gz]
Same sources (public nba.com JSON + official injury-report PDF), same gentle pacing, same output format.
On any non-200 the item is recorded as missing; nothing is invented. NOT VERIFIED until a real CI run succeeds."""
import base64, glob, gzip, json, os, sys, time, urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
H = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15",
     "Origin": "https://www.nba.com", "Referer": "https://www.nba.com/", "Accept": "application/json, text/plain, */*"}


def get(url, binary=False, pause=0.4, timeout=30):
    time.sleep(pause)
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=H), timeout=timeout) as r:
            body = r.read()
            return r.status, body if binary else json.loads(body)
    except Exception as e:                       # noqa: BLE001
        return getattr(e, "code", 0), None


out_path = sys.argv[1]
known = set()
if "--archive" in sys.argv:
    for line in gzip.open(sys.argv[sys.argv.index("--archive") + 1], "rt"):
        if line.strip():
            known.add(json.loads(line)["gameId"])
now = datetime.now(timezone.utc)
D = os.environ.get("NBA_DATA_DIR", "")


def mark(state, detail):
    """Public record of where this cycle's inputs came from (read by export/status; no secrets)."""
    if D:
        os.makedirs(os.path.join(D, "live"), exist_ok=True)
        json.dump({"state": state, "at": now.isoformat(), "detail": detail}, open(os.path.join(D, "live", "data_source.json"), "w"))
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            f.write(f"capture={state.lower()}\n")


def schedule_check(stored_games):
    """V38: verify the stored schedule against The Odds API event list (free) and Highlightly (spare requests only)."""
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from nba_platform.sources.schedule_verify import apply as _apply, verify as _verify
    srcs = {}
    try:
        from nba_platform.odds.providers import TheOddsAPI
        toa = TheOddsAPI()
        if toa.configured:
            evs, err = toa.list_events((now - timedelta(hours=3)).isoformat(), (now + timedelta(hours=72)).isoformat())
            srcs["the_odds_api_events"] = {"events": [(h, a, c) for _, h, a, c in evs], "error": err}
        else:
            srcs["the_odds_api_events"] = {"events": [], "error": "NO_KEY"}
    except Exception as e:                       # noqa: BLE001
        srcs["the_odds_api_events"] = {"events": [], "error": f"{type(e).__name__}"}
    srcs["highlightly"] = _hl_schedule()
    res = _verify(stored_games, srcs, now)
    res["_games"] = _apply(stored_games, res)
    if D:
        prev = {}
        try:
            prev = json.load(open(os.path.join(D, "live", "schedule_check.json")))
        except (OSError, ValueError):
            pass
        res["highlightly_at"] = srcs["highlightly"].get("at") or prev.get("highlightly_at")
        res["highlightly_events"] = srcs["highlightly"]["events"] if srcs["highlightly"].get("at") else prev.get("highlightly_events")
        json.dump({k: v for k, v in res.items() if k != "_games"}, open(os.path.join(D, "live", "schedule_check.json"), "w"), indent=1)
    return res


def _hl_schedule():
    """Highlightly /matches for today and tomorrow (ET), at most every 6 h and only with spare free-plan requests."""
    key = os.environ.get("HIGHLIGHTLY_API_KEY", "").strip()
    if not key or not D:
        return {"events": [], "error": "NO_KEY"}
    p = os.path.join(D, "live", "schedule_check.json")
    try:
        prev = json.load(open(p)) if os.path.exists(p) else {}
    except ValueError:
        prev = {}
    last = prev.get("highlightly_at")
    if last and now - datetime.fromisoformat(last) < timedelta(hours=6):          # reuse the last answer (<= 6 h old)
        return {"events": [tuple(x) for x in prev.get("highlightly_events") or []], "error": None, "reused_from": last}
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from nba_platform.sources.hl_budget import available
    from nba_platform.sources.results_providers import Highlightly, hl_match_fields
    if available(D, now, "secondary") < 3:
        return {"events": [], "error": "BUDGET"}
    api, evs, err = Highlightly(key), [], None
    et_ = now.astimezone(ZoneInfo("America/New_York")).date()
    for k in (0, 1):
        ms, err = api.matches((et_ + timedelta(days=k)).isoformat())
        evs += [(h, a, d) for _, h, a, d in (hl_match_fields(m) for m in ms)]
        if err:
            break
    try:                                          # shared free-plan accounting (results + lineups + this check)
        import sqlite3
        c = sqlite3.connect(os.path.join(D, "odds", "alt_results.db"))
        c.execute("CREATE TABLE IF NOT EXISTS alt_usage (provider TEXT, at TEXT, calls INTEGER, credits INTEGER, PRIMARY KEY (provider, at))")
        c.execute("INSERT OR REPLACE INTO alt_usage VALUES (?,?,?,?)", ("highlightly", now.isoformat() + "#schedule", api.calls, api.credits))
        c.commit(); c.close()
    except Exception:                             # noqa: BLE001
        pass
    return {"events": evs, "error": err, "calls": api.calls, "at": now.isoformat()}


FAST = {x for x in os.environ.get("FAST_GAMES", "").split(",") if x}   # V59 fast lane: schedule, injury report and these pregame boxes only
st, sched = get("https://cdn.nba.com/static/json/staticData/scheduleLeagueV2.json")
degraded = []
if st == 200:
    # regular season (002, incl. NBA Cup group / QF / SF) + the NBA Cup Championship (006); Cup label/phase/neutral kept
    games = [{"gameId": g["gameId"], "t": g["gameDateTimeUTC"], "h": g["homeTeam"]["teamId"], "a": g["awayTeam"]["teamId"],
              "ht": g["homeTeam"]["teamTricode"], "at": g["awayTeam"]["teamTricode"], "st": g["gameStatus"],
              **({"cl": g.get("gameLabel"), "csl": g.get("gameSubLabel"), "cst": g.get("gameSubtype"), "neu": bool(g.get("isNeutral"))}
                 if "cup" in str(g.get("gameLabel") or "").lower() else {})}
             for d in sched["leagueSchedule"]["gameDates"] for g in d["games"] if g["gameId"][:3] in ("002", "006")]
else:
    # cdn.nba.com refuses this runner (e.g. Akamai 403). Degraded, honest mode: the season schedule from the last
    # stored capture (only games still in the future or already final, so no status is ever regressed) plus the
    # official injury report, which stays reachable. Blocked endpoints are not requested again in this run.
    stored = sorted(glob.glob(os.path.join(D, "live", "bundle_*.json"))) if D else []
    if not stored:
        mark("UNAVAILABLE", f"cdn.nba.com HTTP {st}; no stored schedule")
        sys.exit(f"schedule HTTP {st} and no stored schedule")
    B0 = json.load(open(stored[-1]))
    games = [g for g in B0["schedule"] if g["st"] == 3 or datetime.fromisoformat(g["t"].replace("Z", "+00:00")) > now]
    # V47 NBA Cup: official Cup games the stored copy lacks (e.g. the Championship, gameId 006, published after the
    # copy was taken) are added from the official reference (models/nba_cup_<season>.json) as placeholders: teams only
    # when that reference has them, otherwise 0 until two independent sources agree (schedule_verify.fill_placeholders)
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from nba_platform.sources.cup import reference as _cup_ref
    from nba_platform.sources.teams import TEAMS as _TEAMS
    _tid = {t[1]: t[0] for t in _TEAMS}
    _have = {g["gameId"] for g in B0["schedule"]}
    for _gid, _r in (_cup_ref().get("games") or {}).items():
        if _gid not in _have and _r.get("subtype") == "in-season-knockout" and datetime.fromisoformat(_r["tip_utc"].replace("Z", "+00:00")) > now:
            games.append({"gameId": _gid, "t": _r["tip_utc"], "h": _tid.get(_r.get("home"), 0), "a": _tid.get(_r.get("away"), 0),
                          "ht": _r.get("home"), "at": _r.get("away"), "st": 1, "cl": "Emirates NBA Cup", "csl": _r.get("sub_label"),
                          "cst": _r.get("subtype"), "neu": _r.get("neutral"), "from_reference": True})
    sched_at = B0.get("schedule_captured_at")                          # origin of the schedule, carried across degraded runs
    if not sched_at:
        for f_ in reversed(stored):                                    # older bundles without the field: first full capture
            b_ = json.load(open(f_))
            if b_.get("source") != "CLOUD_DEGRADED":
                sched_at = b_["captured_at"]
                break
        else:
            sched_at = json.load(open(stored[0]))["captured_at"] + " or earlier"
    sched_check, sched_verified_at = schedule_check(games), None
    games = sched_check.pop("_games")
    if sched_check.get("counts", {}).get("VERIFIED") or sched_check.get("counts", {}).get("TIME_CHANGED"):
        sched_verified_at = now.isoformat()
    degraded = [f"schedule: stored copy captured {sched_at} (cdn.nba.com HTTP {st}); verified against "
                f"{', '.join(k for k, v in sched_check['sources'].items() if not v['error']) or 'no source'} {sched_check.get('counts')}",
                "no new final box scores / play-by-play (results and player history stay at their last update)",
                "no pregame starters (lineups are the model's expected starters)"]
pdf = url = None
et = now.astimezone(ZoneInfo("America/New_York"))
for k in range(20):
    t = et - timedelta(minutes=15 * k); t = t.replace(minute=(t.minute // 15) * 15)
    u = f"https://ak-static.cms.nba.com/referee/injury/Injury-Report_{t:%Y-%m-%d}_{t:%I}_{t:%M}{t:%p}.pdf"
    st, body = get(u, binary=True, pause=0.5)
    if st == 200:
        pdf, url = base64.b64encode(body).decode(), u
        break
pre, finals, missing, live = {}, [], [], {}
for g in ([] if degraded else games):
    if FAST and g["gameId"] not in FAST:
        continue
    dt = (datetime.fromisoformat(g["t"].replace("Z", "+00:00")) - now).total_seconds() / 3600
    if g["st"] == 1 and 0 < dt <= 2.5:
        st, b = get(f"https://cdn.nba.com/static/json/liveData/boxscore/boxscore_{g['gameId']}.json")
        pre[g["gameId"]] = b["game"] if st == 200 else "NOT_POSTED"
    if g["st"] == 2:
        st, b = get(f"https://cdn.nba.com/static/json/liveData/boxscore/boxscore_{g['gameId']}.json")
        if st == 200:
            b = b["game"]
            live[g["gameId"]] = {"status": b["gameStatusText"], "period": b["period"], "clock": b["gameClock"],
                                 "home": b["homeTeam"]["score"], "away": b["awayTeam"]["score"], "captured_at": now.isoformat()}
    if g["st"] == 3 and g["gameId"] not in known:
        sb, b = get(f"https://cdn.nba.com/static/json/liveData/boxscore/boxscore_{g['gameId']}.json")
        sp, p = get(f"https://cdn.nba.com/static/json/liveData/playbyplay/playbyplay_{g['gameId']}.json")
        if sb == 200 and sp == 200:
            finals.append({"gameId": g["gameId"], "actions": p["game"]["actions"], "box": b["game"]})
        else:
            missing.append(g["gameId"])
rosters, roster_status = [], None
def _real_roster_time(b):
    """A roster time is trustworthy unless it is the V16 bug signature (degraded copy stamped with its own time)."""
    t = b.get("rosters_captured_at")
    if t and not (b.get("source") == "CLOUD_DEGRADED" and t == b.get("captured_at")):
        return t
    return b["captured_at"] if b.get("rosters") and b.get("source") != "CLOUD_DEGRADED" else None


def _last_full_capture_time():
    """Newest non-degraded cycle input time from the data-quality log (browser capture or full cloud fetch)."""
    p_ = os.path.join(D, "live", "data_quality_log.jsonl") if D else ""
    if not os.path.exists(p_):
        return None
    full = [json.loads(l) for l in open(p_) if l.strip()]
    full = [x for x in full if x.get("state") in ("FULL", "BROWSER_CAPTURE")]
    return max((x["at"] for x in full), default=None)


rosters_at = None
if degraded:
    rosters = B0.get("rosters") or []      # official rosters from the stored capture (clearly older)
    rosters_at = _real_roster_time(B0)
for tid in ([] if degraded or FAST else sorted({x for g in games for x in (g["h"], g["a"]) if x})):
    st, j = get(f"https://stats.nba.com/stats/commonteamroster?LeagueID=00&Season=2026-27&TeamID={tid}", timeout=12)
    if roster_status is None:
        roster_status = st
        if st != 200:          # stats.nba.com unreachable from this runner: stop instead of 30 timeouts
            break
    if st == 200:
        rs = j["resultSets"][0]
        for row in rs["rowSet"]:
            o = dict(zip(rs["headers"], row))
            rosters.append({k: o[k] for k in ("TeamID", "PLAYER_ID", "PLAYER", "POSITION")})
if degraded and not pdf:
    degraded.append("no official injury report reachable")
# official rosters: keep the newest capture that had them (stats.nba.com often refuses the runner), with ITS date
if not degraded:
    rosters_at = now.isoformat() if rosters else None
if (not rosters or not rosters_at) and D:
    for f_ in sorted(glob.glob(os.path.join(D, "live", "bundle_*.json")), reverse=True):
        b_ = json.load(open(f_))
        at_ = _real_roster_time(b_)
        if b_.get("rosters") and at_:
            rosters, rosters_at = b_["rosters"], at_
            break
    if rosters and not rosters_at:
        rosters_at = _last_full_capture_time()      # rosters were carried from the last full/browser capture
out = {"captured_at": now.isoformat(), "source": "CLOUD_DEGRADED" if degraded else "CLOUD", "degraded": degraded,
       "rosters_captured_at": rosters_at,
       "schedule_captured_at": sched_at if degraded else now.isoformat(),
       "schedule_verified_at": (sched_verified_at if degraded else now.isoformat()), "schedule_check": (sched_check if degraded else None), "rosters": rosters, "injury_pdf_url": url, "injury_pdf_b64": pdf, "schedule": games,
       "pregame_box": pre, "finals": finals, "missing_finals": missing, "live": live}
json.dump(out, open(out_path, "w"))
mark("DEGRADED" if degraded else "FULL", degraded)
print(json.dumps({"degraded": degraded, "games": len(games), "pdf": url, "pregame": len(pre), "finals": len(finals), "missing": missing,
                  "live": len(live), "rosters": len(rosters), "roster_http": roster_status}))
