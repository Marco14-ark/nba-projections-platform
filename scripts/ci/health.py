"""Health monitor (V22): decides whether this cloud run really did its job, independently of GitHub's green tick.

  python scripts/ci/health.py OUT_JSON CYCLE_LOG        (env STEPS_JSON, NBA_DATA_DIR)

Checks (CRITICAL opens/updates the alert issue and turns the run red at the end; WARN is shown only):
  CHAMPION_REFRESH_FAILED    a Champion refresh failed in this run (CRITICAL from the 2nd consecutive failure of a game)
  SHADOWS_OK_CHAMPION_FAILED a shadow evaluated a game the Champion failed on (CRITICAL)
  MONTE_CARLO_ERROR          simulation input/sampling error in any refresh (CRITICAL)
  NO_PREDICTION              a game within 24 h without any pregame snapshot (CRITICAL)
  WINDOW_NOT_EVALUATED       a pregame window opened >35 min ago and was not evaluated (WARN; CRITICAL if tip <= 30 min)
  INJURY_NOT_INCORPORATED    official injury news > 45 min old not evaluated by a successful refresh (CRITICAL)
  PREGAME_WINDOW_MISSED      game started with a window never evaluated: incident recorded; the last authentic
                             snapshot is kept (nothing is rebuilt after tip)
  STEP_FAILED                a step that must succeed failed (cycle, export, settle_evals, ledger_save, persist is checked
                             by the watchdog) (CRITICAL; optional sources WARN)
  CYCLES_MISSED              gap since the previous cycle > 75 min (WARN; CRITICAL > 3 h when a game tips in the gap or the next 6 h)
  SETTLEMENT_STALLED         pregame quotes of games final > 12 h ago still pending (WARN)
  OFFICIAL_STATS_STALE       (V49) finished games whose official box + play-by-play is not in the archive, so the model's
                             rates do not contain them: WARN when the oldest such game finished > 18 h ago, CRITICAL > 48 h
                             (the model must never run on frozen stats for days without an alert)
  PREGAME_LINEUPS_UNAVAILABLE (V54) the data capture is degraded (official pregame box scores unreachable) while a game tips
                             within 45 min: starters and inactives cannot be confirmed, V18-B freezes with EXPECTED starters
                             (WARN); CRITICAL when the capture has been degraded without interruption for > 24 h
                             (production 2026-11-28..12-11: 13 days degraded, starters 88% right instead of 99%)
Incidents are appended to data/live/incidents.jsonl (append-only, deduplicated by key)."""
import json, os, re, sqlite3, sys
from datetime import datetime, timedelta, timezone
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)

D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")
OFFSETS = {"6H": 360, "90M": 90, "30M": 30}
MUST_SUCCEED = ("cycle", "export", "settle_evals", "ledger_save")


def _dt(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def _cycle(path):
    if not path or not os.path.exists(path):
        return {}
    t = open(path).read()
    i = t.find("{")
    try:
        return json.loads(t[i:]) if i >= 0 else {}
    except json.JSONDecodeError:
        return {}


def check(D=D, cycle_log=None, steps=None, now=None):
    now = now or datetime.now(timezone.utc)
    steps = steps or {}
    issues, incidents = [], []
    add = lambda code, sev, detail, key=None: issues.append({"code": code, "severity": sev, "detail": detail, **({"key": key} if key else {})})
    cyc = _cycle(cycle_log)
    # ------------------------------------------------ refresh outcomes of this run (champion vs shadows)
    per = {}
    for cat, txt in (cyc.get("forecast") or {}).items():
        if txt.startswith("FAILED"):
            add("STEP_FAILED", "CRITICAL", f"forecast {cat} crashed")
            continue
        try:
            res = json.loads(txt[txt.find("{"):]).get("results", [])
        except (json.JSONDecodeError, ValueError):
            res = [{"game_id": m[0], "status": m[1]} for m in re.findall(r'"game_id": "(\w+)",\s*"window": "\w+",\s*"status": "(\w+)"', txt)]
        for r in res:
            per.setdefault(r["game_id"], {})[cat] = r["status"]
    errs = json.dumps(cyc.get("refresh_errors") or {})
    if re.search(r"SimInputError|pvals|usage weights invalid|nan", errs, re.I):
        add("MONTE_CARLO_ERROR", "CRITICAL", "simulation error in a refresh (see refresh_errors in the cycle log)")
    pp = os.path.join(D, "live", "prospective.db")
    P = sqlite3.connect(f"file:{pp}?mode=ro", uri=True) if os.path.exists(pp) else None
    for gid, st in per.items():
        if st.get("PROSPECTIVE") == "FAILED":
            consec = 0
            if P is not None:
                for (s,) in P.execute("SELECT status FROM job_runs WHERE job=? ORDER BY started_at DESC LIMIT 5", (f"refresh:{gid}",)):
                    if s != "FAILED":
                        break
                    consec += 1
            add("CHAMPION_REFRESH_FAILED", "CRITICAL" if consec >= 2 else "WARN", f"{gid}: {consec} consecutive failure(s)", gid)
            ok_sh = [k for k, v in st.items() if k != "PROSPECTIVE" and v in ("COMPUTED", "SKIPPED_NO_CHANGE")]
            if ok_sh:
                add("SHADOWS_OK_CHAMPION_FAILED", "CRITICAL", f"{gid}: champion failed, shadows ok ({', '.join(ok_sh)})", gid)
    # ------------------------------------------------ snapshots, windows, injuries (champion DB)
    if P is not None:
        P.row_factory = sqlite3.Row
        games = [dict(g) for g in P.execute("SELECT game_id, tip_utc FROM games WHERE status=1 AND tip_utc > ? AND tip_utc < ?",
                                            ((now - timedelta(hours=6)).isoformat(), (now + timedelta(hours=24)).isoformat()))]
        for g in games:
            gid, tip = g["game_id"], _dt(g["tip_utc"])
            snaps = [dict(r) for r in P.execute("SELECT refresh_window, created_at FROM forecast_snapshots WHERE game_id=? ORDER BY created_at", (gid,))]
            jobs = [dict(r) for r in P.execute("SELECT job_id, started_at, status, detail FROM job_runs WHERE job=? ORDER BY started_at", (f"refresh:{gid}",))]
            ok_jobs = [j for j in jobs if j["status"] in ("OK", "SKIPPED")]
            evaluated = [_dt(s["created_at"]) for s in snaps] + [_dt(j["started_at"]) for j in ok_jobs]
            if tip > now and not snaps:
                add("NO_PREDICTION", "CRITICAL", f"{gid} tips {g['tip_utc']} without any pregame snapshot", gid)
                continue
            for w, off in OFFSETS.items():
                opened = tip - timedelta(minutes=off)
                if opened > now or opened < now - timedelta(hours=8):
                    continue
                done = any(e >= opened for e in evaluated)
                if done:
                    continue
                if tip <= now:
                    incidents.append({"key": f"{gid}:{w}", "code": "PREGAME_WINDOW_MISSED", "game_id": gid, "window": w,
                                      "tip_utc": g["tip_utc"], "kept": snaps[-1]["created_at"] if snaps else None})
                elif now - opened > timedelta(minutes=35):
                    add("WINDOW_NOT_EVALUATED", "CRITICAL" if tip - now <= timedelta(minutes=30) else "WARN",
                        f"{gid} window {w} opened {opened.isoformat(timespec='minutes')} not evaluated", f"{gid}:{w}")
            if tip > now:
                last_obs = P.execute("SELECT MAX(observed_at) FROM injury_status WHERE game_id=? AND origin='OFFICIAL'", (gid,)).fetchone()[0]
                last_eval = max(evaluated) if evaluated else None
                if last_obs and (last_eval is None or _dt(last_obs) > last_eval) and now - _dt(last_obs) > timedelta(minutes=45):
                    # only material if the status set changed after the last evaluation (re-published reports are not news)
                    def sts(at):
                        cur = {}
                        for r in P.execute("SELECT player_id, status FROM injury_status WHERE game_id=? AND origin='OFFICIAL' AND observed_at <= ? ORDER BY observed_at",
                                           (gid, at)):
                            cur[r[0]] = r[1]
                        return cur
                    if last_eval is None or sts(now.isoformat()) != sts(last_eval.isoformat()):
                        add("INJURY_NOT_INCORPORATED", "CRITICAL", f"{gid}: official injury news since {last_obs[:16]} not evaluated", gid)
        # cycles missed: gap between consecutive cycles (data-quality log, one line per cycle)
        dq = os.path.join(D, "live", "data_quality_log.jsonl")
        if os.path.exists(dq):
            ts = [json.loads(l).get("cycle_at") for l in open(dq).read().splitlines()[-2:] if l.strip()]
            ts = [t for t in ts if t]
            if len(ts) == 2:
                gap = (_dt(ts[1]) - _dt(ts[0])).total_seconds() / 60
                if gap > 75:
                    # V56: an overnight gap with no game around it loses nothing (it opened an alert almost every night)
                    near = P.execute("SELECT 1 FROM games WHERE status<3 AND tip_utc > ? AND tip_utc < ? LIMIT 1",
                                     (_dt(ts[0]).isoformat(), (now + timedelta(hours=6)).isoformat())).fetchone()
                    add("CYCLES_MISSED", "CRITICAL" if gap > 180 and near else "WARN", f"{gap:.0f} min since the previous cycle (expected 30)")
        P.close()
    # ------------------------------------------------ V32: every compared model frozen before tip (Champion + V14 + V15)
    try:
        cmp_ = {"STACK_V14_USAGE": "V14", "STACK_V17_BOX_VOLUME": "V17", "STACK_V18B_ROLE": "V18B"}     # V56: the active models
        if os.path.exists(pp):
            P2 = sqlite3.connect(f"file:{pp}?mode=ro", uri=True)
            soon = P2.execute("SELECT game_id, tip_utc FROM games WHERE tip_utc > ? AND tip_utc < ?",
                              ((now - timedelta(hours=6)).isoformat(), (now + timedelta(minutes=60)).isoformat())).fetchall()
            champ = {g for g, in P2.execute("SELECT DISTINCT game_id FROM forecast_snapshots")}
            P2.close()
            for stack, lab in cmp_.items():
                sp = os.path.join(D, "live", f"shadow_{stack}.db")
                if not os.path.exists(sp):
                    continue
                S2 = sqlite3.connect(f"file:{sp}?mode=ro", uri=True)
                for gid, tip in soon:
                    if gid not in champ:
                        continue
                    pre = S2.execute("SELECT 1 FROM forecast_snapshots WHERE game_id=? AND created_at < ? LIMIT 1", (gid, tip)).fetchone()
                    if pre:
                        continue
                    if _dt(tip) <= now:
                        incidents.append({"key": f"{gid}:{lab}:NO_PREGAME", "code": "SHADOW_NO_PREGAME_SNAPSHOT", "game_id": gid,
                                          "model": lab, "tip_utc": tip})
                    else:
                        add("SHADOW_NO_PREGAME_SNAPSHOT", "WARN", f"{lab} has no snapshot for {gid} (tip {tip[:16]})", f"{gid}:{lab}")
                S2.close()
    except (OSError, sqlite3.Error):
        pass
    # ------------------------------------------------ data parity: every stack must hold the same verified recent games
    try:
        def _alt(p_):
            c_ = sqlite3.connect(f"file:{p_}?mode=ro", uri=True)
            try:
                return {r[0] for r in c_.execute("SELECT DISTINCT game_id FROM player_game_logs WHERE source IS NOT NULL")}
            except sqlite3.Error:
                return set()
            finally:
                c_.close()
        champ_alt = _alt(pp) if os.path.exists(pp) else set()
        for f_ in sorted(os.listdir(os.path.join(D, "live"))):
            if f_.startswith("shadow_") and f_.endswith(".db"):
                c_ = sqlite3.connect(f"file:{os.path.join(D, 'live', f_)}?mode=ro", uri=True)
                try:
                    recent = c_.execute("SELECT MAX(created_at) FROM forecast_snapshots").fetchone()[0] or ""
                except sqlite3.Error:
                    recent = ""
                c_.close()
                if recent < (now - timedelta(days=2)).isoformat():
                    continue                                  # retired shadow (no snapshot in 2 days): not compared
                diff = champ_alt ^ _alt(os.path.join(D, "live", f_))
                if diff:
                    add("DATA_PARITY", "WARN", f"{f_[7:-3]} differs from the Champion on {len(diff)} verified recent game(s)")
    except OSError:
        pass
    # ------------------------------------------------ settlement stalled
    ep, lp = os.path.join(D, "odds", "pregame_evals.db"), os.path.join(D, "odds", "settlement_ledger.db")
    if os.path.exists(ep):
        E = sqlite3.connect(f"file:{ep}?mode=ro", uri=True)
        old = {r[0] for r in E.execute("SELECT DISTINCT game_id FROM evals WHERE tip_utc < ?", ((now - timedelta(hours=15)).isoformat(),))}
        E.close()
        done = set()
        if os.path.exists(lp):
            L = sqlite3.connect(f"file:{lp}?mode=ro", uri=True)
            try:
                done = {r[0] for r in L.execute("SELECT DISTINCT game_id FROM ledger")}
            except sqlite3.Error:
                pass
            L.close()
        from nba_platform.results.finals import final_scores
        fin = set(final_scores(D))
        stalled = sorted((old & fin) - done)
        if stalled:
            add("SETTLEMENT_STALLED", "WARN", f"{len(stalled)} final game(s) with quotes not settled: {','.join(stalled[:6])}")
    # ------------------------------------------------ official stats freshness (V49)
    st = official_stats_lag(D, now)
    if st and st["missing_games"]:
        age = st["oldest_missing_age_h"]
        sev = "CRITICAL" if age > 48 else ("WARN" if age > 18 else None)
        if sev:
            add("OFFICIAL_STATS_STALE", sev, f"official box/play-by-play through {st['official_through_utc'][:16]}Z; "
                f"{st['missing_games']} finished game(s) missing, oldest finished {age:.0f} h ago. Recover with a browser "
                f"capture to the inbox branch (scripts/mac/receive_capture.py + push_capture.py) or when nba.com unblocks")
    # ------------------------------------------------ V54 pregame lineups / inactives reachable
    lu = lineup_capture_state(D, now)
    if lu and lu["degraded"] and (lu["games_within_45m"] or lu["degraded_hours"] > 24):
        add("PREGAME_LINEUPS_UNAVAILABLE", "CRITICAL" if lu["degraded_hours"] > 24 else "WARN",
            f"data capture degraded for {lu['degraded_hours']:.0f} h (official pregame box scores unreachable); "
            f"{len(lu['games_within_45m'])} game(s) tip within 45 min with EXPECTED (unconfirmed) starters")
    # ------------------------------------------------ V59 T-10 published before tip?
    t = t10_lost(D, now)
    if t:
        incidents += [{"key": f"{g}:T10", "code": "T10_NOT_PUBLISHED", "game_id": g, "tip_utc": tip, "live_at": live} for g, tip, live in t]
        recent = [x for x in t if _dt(x[1]) > now - timedelta(hours=24)]
        if recent:
            add("T10_NOT_PUBLISHED", "CRITICAL" if len(recent) >= 3 else "WARN",
                f"{len(recent)} game(s) of the last 24 h started without their T-10 evaluation on the page: {','.join(x[0] for x in recent[:8])}")
    # ------------------------------------------------ steps
    for k in MUST_SUCCEED:
        if steps.get(k) not in (None, "success", "skipped"):
            add("STEP_FAILED", "CRITICAL", f"step {k}: {steps.get(k)}")
    crit = [i for i in issues if i["severity"] == "CRITICAL"]
    return {"checked_at": now.isoformat(timespec="seconds"), "status": "CRITICAL" if crit else ("WARN" if issues else "OK"),
            "n_critical": len(crit), "issues": issues, "incidents_new": incidents, "official_stats": st}


T10_SINCE = "2027-01-01T00:30:00+00:00"          # first tips after the deployment of the whole V59 path


def t10_lost(D, now):
    """V59: games already started whose T-10 evaluation was not measured on the public page before tip: [(id, tip, live_at)].
    A game the fast lane never wrote about counts as lost too."""
    lp, pp = os.path.join(D, "live", "t10.json"), os.path.join(D, "live", "prospective.db")
    if not (os.path.exists(lp) and os.path.exists(pp)):
        return []
    seen = {x["game_id"]: x for x in json.load(open(lp))["games"]}
    c = sqlite3.connect(f"file:{pp}?mode=ro", uri=True)
    try:
        rows = c.execute("SELECT game_id, tip_utc FROM games WHERE home_team_id > 0 AND away_team_id > 0").fetchall()
    finally:
        c.close()
    lo = max(_dt(T10_SINCE), now - timedelta(hours=72))
    return [(g, t, (seen.get(g) or {}).get("live_at")) for g, t in sorted(rows, key=lambda r: r[1] or "")
            if t and lo <= _dt(t) < now - timedelta(minutes=10) and (seen.get(g) or {}).get("state") != "ON_TIME"]


def lineup_capture_state(D, now):
    """V54: is the official pregame box (starters, inactives) reachable, and for how long has it not been?"""
    dq = os.path.join(D, "live", "data_quality_log.jsonl")
    if not os.path.exists(dq):
        return None
    L = [json.loads(l) for l in open(dq).read().splitlines() if l.strip()]
    if not L:
        return None
    degraded = L[-1].get("state") not in ("FULL", "BROWSER_CAPTURE")
    since = None
    for x in reversed(L):
        if x.get("state") in ("FULL", "BROWSER_CAPTURE"):
            break
        since = x.get("at")
    hours = (now - _dt(since)).total_seconds() / 3600 if (degraded and since) else 0.0
    soon = []
    pp = os.path.join(D, "live", "prospective.db")
    if degraded and os.path.exists(pp):
        c = sqlite3.connect(f"file:{pp}?mode=ro", uri=True)
        soon = [g for g, t in c.execute("SELECT game_id, tip_utc FROM games WHERE status < 3") if t and now < _dt(t) <= now + timedelta(minutes=45)]
        c.close()
    return {"degraded": degraded, "degraded_hours": hours, "games_within_45m": soon}


def official_stats_lag(D, now):
    """Newest official final in the archive (data_quality_log, written by every cycle) vs finished games in the schedule."""
    lp, pp = os.path.join(D, "live", "data_quality_log.jsonl"), os.path.join(D, "live", "prospective.db")
    if not (os.path.exists(lp) and os.path.exists(pp)):
        return None
    last = None
    with open(lp) as f:
        for line in f:
            if line.strip():
                last = line
    through = (json.loads(last) if last else {}).get("stats_through_utc") or ""
    if not through:
        return None                       # no archive record yet: unknown, never a false alarm
    c = sqlite3.connect(f"file:{pp}?mode=ro", uri=True)
    try:
        rows = c.execute("""SELECT tip_utc FROM games WHERE tip_utc > ? AND tip_utc < ? AND home_team_id > 0 AND away_team_id > 0
                            AND (game_id LIKE '002%' OR game_id LIKE '006%')""",
                         (through.replace("Z", "+00:00")[:19], (now - timedelta(hours=3)).isoformat())).fetchall()
    finally:
        c.close()
    rows = [r[0] for r in rows if _dt(r[0]) > _dt(through)]
    oldest = min(rows) if rows else None
    return {"official_through_utc": through, "missing_games": len(rows),
            "oldest_missing_age_h": ((now - _dt(oldest)).total_seconds() / 3600 - 3) if oldest else 0.0}


def record_incidents(D, incidents):
    p = os.path.join(D, "live", "incidents.jsonl")
    seen = set()
    if os.path.exists(p):
        seen = {json.loads(l).get("key") for l in open(p) if l.strip()}
    new = [i for i in incidents if i["key"] not in seen]
    with open(p, "a") as f:
        for i in new:
            f.write(json.dumps({**i, "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}) + "\n")
    return len(new)


if __name__ == "__main__":
    out, log = sys.argv[1], sys.argv[2]
    h = check(cycle_log=log, steps=json.loads(os.environ.get("STEPS_JSON", "{}")))
    h["incidents_recorded"] = record_incidents(D, h.pop("incidents_new"))
    os.makedirs(os.path.dirname(out), exist_ok=True)
    json.dump(h, open(out, "w"), indent=1)
    print(json.dumps(h, indent=1))
