"""Odds capture step (runs inside the cloud cycle, AFTER projections; never blocks them).

Decides by itself whether each provider should be queried now (own frequency + free-plan budget),
fetches real odds, matches events/players to the platform's games, and appends them to the odds
history DB. Without a key (repository secret) it records NO_KEY status and fetches nothing.
  python scripts/odds_cycle.py            (data dir from NBA_DATA_DIR)
Writes: <data>/odds/odds.db (append-only) and <data>/odds/odds_status.json (public, no secrets)."""
import json, os, sqlite3, sys, traceback
from collections import defaultdict
from datetime import datetime, timedelta, timezone
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from nba_platform.odds.budget import allowance, can_spend, day_plan, results_reserve, rolling_allowance, slate_allowance, window_plan
from nba_platform.odds.match import match_event, match_player, player_key_from_provider, team_index
from nba_platform.odds.providers import PROVIDERS
from nba_platform.odds.store import OddsStore
from nba_platform.sources.teams import TEAMS

D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")
NOW = datetime.fromisoformat(os.environ["ODDS_NOW"]) if os.environ.get("ODDS_NOW") else datetime.now(timezone.utc)
HORIZON_H = 24           # V37: games tipping within the next 24 h (player lines are looked for from 24 h before tip)
MIN_GAP_MIN = 45         # never query a provider more often than this
CLOSE_WINDOW_MIN = 75    # near-close capture (for CLV) allowed once inside this window


def platform():
    c = sqlite3.connect(f"file:{os.path.join(D, 'live', 'prospective.db')}?mode=ro", uri=True)
    c.row_factory = sqlite3.Row
    games = [dict(g) for g in c.execute("SELECT * FROM games WHERE tip_utc >= ? AND tip_utc <= ?",
                                        ((NOW - timedelta(hours=8)).isoformat(), (NOW + timedelta(hours=40)).isoformat()))]
    pkeys = {r["player_id"]: r["name_key"] for r in c.execute("SELECT player_id, name_key FROM players")}
    rosters = {}
    for g in games:
        s = c.execute("SELECT snapshot_id FROM forecast_snapshots WHERE game_id=? ORDER BY created_at DESC LIMIT 1",
                      (g["game_id"],)).fetchone()
        if s:
            pids = {r[0] for r in c.execute("SELECT DISTINCT player_id FROM prop_forecasts WHERE snapshot_id=?", (s[0],))}
            rosters[g["game_id"]] = {pkeys[p]: p for p in pids if pkeys.get(p)}
    return games, rosters


def game_days_remaining(now):
    """ET game dates left in this calendar month (from the stored schedule), today included."""
    try:
        c = sqlite3.connect(f"file:{os.path.join(D, 'live', 'prospective.db')}?mode=ro", uri=True)
        d0 = (now - timedelta(hours=5)).date().isoformat()
        n = c.execute("SELECT COUNT(DISTINCT game_date_et) FROM games WHERE game_date_et >= ? AND substr(game_date_et,1,7)=?",
                      (d0, d0[:7])).fetchone()[0]
        c.close()
        return int(n)
    except sqlite3.Error:
        return 0


def policy(prov, store, pending, now):
    """-> (should_fetch: bool, reason, est_cost, budget)"""
    month, day = now.strftime("%Y-%m"), now.strftime("%Y-%m-%d")
    if getattr(prov, "free_feed", False):
        # no quota: own politeness rule — at most every 60 min, plus one near-close capture (<= 75 min to tip)
        b = {"limit": None, "remaining_today": None}
        if not pending:
            return False, "NO_PENDING_GAMES", 0, b
        last = store.last_fetch(prov.name)
        if last and last.get("http_status") in (401, 403, 429):
            since_block = (now - datetime.fromisoformat(last["requested_at"])).total_seconds() / 3600
            if since_block < 12:
                return False, f"REFUSED_HTTP_{last['http_status']}(pause 12h)", 0, b
        since = None if not last else (now - datetime.fromisoformat(last["requested_at"])).total_seconds() / 60
        first_tip = min(datetime.fromisoformat(g["tip_utc"].replace("Z", "+00:00")) for g in pending)
        mins_to_tip = (first_tip - now).total_seconds() / 60
        if since is None or since >= 60 or os.environ.get("ODDS_FORCE_FREE_FEED"):
            return True, "SCHEDULED(60m)", 1 + len(pending), b
        if mins_to_tip <= CLOSE_WINDOW_MIN and since >= 30:
            return True, "NEAR_CLOSE", 1 + len(pending), b
        return False, f"WAIT(since={since:.0f}m)", 0, b
    if getattr(prov, "window_days", None):
        b = rolling_allowance(prov.monthly_limit, store.usage_since(prov.name, (now - timedelta(days=prov.window_days)).isoformat()),
                              store.usage(prov.name, month, day), prov.window_days)
    else:
        # pregame odds may use the monthly limit minus what the nightly results call still needs this month
        reserve = getattr(prov, "results_reserve", 0)
        b = allowance(prov.monthly_limit - reserve, store.usage(prov.name, month), store.usage(prov.name, month, day), now)
        b["results_reserve"] = reserve
    if not pending:
        return False, "NO_PENDING_GAMES", 0, b
    est = len(pending) if prov.unit == "objects" else len(prov.GAME_MARKETS)
    if not can_spend(b, est):
        return False, "BUDGET", est, b
    last = store.last_fetch(prov.name, game_lines=True)
    first_tip = min(datetime.fromisoformat(g["tip_utc"].replace("Z", "+00:00")) for g in pending)
    mins_to_tip = (first_tip - now).total_seconds() / 60
    since = None if not last else (now - datetime.fromisoformat(last["requested_at"])).total_seconds() / 60
    sweeps = max(1, int(b["remaining_today"] // est))
    gap = min(240.0, max(MIN_GAP_MIN, mins_to_tip / sweeps))
    if since is None or since >= gap:
        return True, f"SCHEDULED(gap={gap:.0f}m)", est, b
    if mins_to_tip <= CLOSE_WINDOW_MIN and since >= 30:
        return True, "NEAR_CLOSE", est, b
    return False, f"WAIT(gap={gap:.0f}m,since={since:.0f}m)", est, b


# priority order; each extra market costs 1 credit per game, so the cycle buys as many as today's share allows
TOA_PROP_MARKETS = [m for m in os.environ.get("TOA_PROP_MARKETS", "player_points,player_rebounds,player_assists,player_threes,"
                    "player_points_rebounds_assists,player_points_rebounds,player_points_assists,player_rebounds_assists,team_totals").split(",") if m]
LINES_DUE_MIN = 240       # the day's single game-lines sweep: once the slate's first tip is within 4 h


def et_day_bounds(now):
    """[start, end) in UTC of the ET calendar day containing now (the game day the slate belongs to)."""
    from nba_platform.core.timeutil import ET
    d = now.astimezone(ET).date()
    start = datetime(d.year, d.month, d.day, tzinfo=ET)
    return d.isoformat(), start.astimezone(timezone.utc).isoformat(), (start + timedelta(days=1)).astimezone(timezone.utc).isoformat()


def month_games_left(day_et):
    try:
        c = sqlite3.connect(f"file:{os.path.join(D, 'live', 'prospective.db')}?mode=ro", uri=True)
        n = c.execute("SELECT COUNT(*) FROM games WHERE game_date_et >= ? AND substr(game_date_et,1,7)=?", (day_et, day_et[:7])).fetchone()[0]
        c.close()
        return int(n)
    except sqlite3.Error:
        return 0


EARLY_H = 24              # V37: player lines are looked for from 24 h before tip (an empty answer costs nothing)


def toa_decide(prov, store, pending, games, tidx, now):
    """V37 The Odds API plan: every game tipping within EARLY_H gets PTS as soon as the books post it (checked every
    2 h until found; empty checks are free), one game-lines sweep per ET day, then REB/AST/3PM/PRA, then a PTS refresh
    near tip, all inside a per-game share of the month's credits. -> (game_lines, prop_calls, reason, budget)"""
    import calendar
    from nba_platform.odds.markets import TOA_PLAYER_MARKETS
    day, d0, d1 = et_day_bounds(now)
    tipdt = lambda g: datetime.fromisoformat(g["tip_utc"].replace("Z", "+00:00"))
    window = sorted([g for g in pending if (tipdt(g) - now).total_seconds() / 3600 <= EARLY_H], key=tipdt)
    month = day[:7]
    used_month = store.usage_between(prov.name, f"{month}-01T05:00:00+00:00", now.isoformat(), odds_only=True)
    days_left = calendar.monthrange(int(day[:4]), int(day[5:7]))[1] - int(day[8:]) + 1
    reserve = getattr(prov, "results_reserve", 0)
    eff = int((prov.monthly_limit - reserve) * 0.9)
    games_left = max(month_games_left(day), 6.5 * days_left, 1)
    lines_reserve = len(prov.GAME_MARKETS) * days_left           # one game-lines sweep per remaining day, funded apart
    per_game = max(0.0, eff - used_month - lines_reserve) / games_left
    b = {"limit": prov.monthly_limit, "effective_limit": eff, "results_reserve": reserve, "used_month": used_month,
         "lines_reserve": len(prov.GAME_MARKETS) * days_left,
         "games_left_month": month_games_left(day), "per_game": round(per_game, 2), "et_day": day, "window_games": len(window)}
    if not window:
        return False, {}, "NO_GAMES_WITHIN_24H", b
    evs, err = prov.list_events((tipdt(window[0]) - timedelta(minutes=WINDOW_PAD_MIN)).isoformat(),
                                (tipdt(window[-1]) + timedelta(minutes=WINDOW_PAD_MIN)).isoformat())
    eid_of = {}
    for eid, h, a, start in evs:
        gid, ms = match_event(h, a, start, games, tidx)
        if ms == "MATCHED":
            eid_of[gid] = str(eid)
    canon = {v: k for k, v in TOA_PLAYER_MARKETS.items()}
    rows, spent = [], 0
    for g in window:
        eid = eid_of.get(g["game_id"])
        if not eid:
            continue
        have = {canon[m] for (m,) in store.q("""SELECT DISTINCT market FROM odds_quotes WHERE provider=? AND game_id=? AND kind='PLAYER'
                                                AND available=1 AND captured_at < ?""", (prov.name, g["game_id"], g["tip_utc"])) if m in canon}
        tried = {}
        for k, m in TOA_PLAYER_MARKETS.items():
            t = store.last_checked(prov.name, eid, m)
            if t:
                tried[k] = (now - datetime.fromisoformat(t.replace("Z", "+00:00"))).total_seconds() / 60
        spent += store.event_spend(prov.name, eid)
        rows.append({"eid": eid, "gid": g["game_id"], "tip_min": (tipdt(g) - now).total_seconds() / 60, "have": have, "tried": tried})
    budget = per_game * len(rows) - spent
    rem = store.last_remaining(prov.name)
    if rem is not None:
        b["provider_remaining"] = rem
        budget = min(budget, max(0, rem - reserve))
    lines_done = store.game_lines_between(prov.name, d0, d1)
    plan = window_plan(rows, budget, True, len(prov.GAME_MARKETS), TOA_PROP_MARKETS[1:5])     # props budget only
    # the day's single game-lines sweep has its own reserve; it never takes a credit from player lines
    plan["game_lines"] = bool(rows) and not lines_done and (rem is None or rem - reserve >= len(prov.GAME_MARKETS))
    b.update({"window_budget": round(budget, 2), "spent_on_window_games": spent, "lines_done_today": lines_done,
              "plan": {"calls": len(plan["calls"]), "game_lines": plan["game_lines"], "reserved_pts": plan["reserved_pts"], "spare": plan["spare"]}})
    why = (f"PLAN24H(games={len(rows)}, per_game={per_game:.2f}, budget={budget:.1f}); "
           + "; ".join(f"{r['gid']}:{','.join(plan['calls'][r['eid']])}" for r in rows if r["eid"] in plan["calls"])
           + ("; game lines" if plan["game_lines"] else "") + (f"; events: {err}" if err else ""))
    return plan["game_lines"], plan["calls"], why, b


COVER_BACK_H, COVER_AHEAD_H = 8, HORIZON_H + 6
WINDOW_PAD_MIN = 90       # commence window padding: a provider listing the game a few minutes off our tip must still match


def coverage(prov, games, tidx, now):
    """Free /events list (0 credits): for every platform game around now, is the event listed, at what time, and does
    it match? -> {game_id: {status, provider_commence, delta_min, provider_teams}} (event metadata only, no prices)."""
    evs, err = prov.list_events((now - timedelta(hours=COVER_BACK_H)).isoformat(), (now + timedelta(hours=COVER_AHEAD_H)).isoformat())
    out = {"error": err, "n_events": len(evs), "games": {}, "unmatched_events": []}
    if err:
        return out
    by_gid = defaultdict(list)
    for eid, h, a, start in evs:
        gid, ms = match_event(h, a, start, games, tidx)
        if gid:
            by_gid[gid].append((eid, h, a, start, ms))
        else:
            out["unmatched_events"].append({"home": h, "away": a, "commence": start, "status": ms})
    for g in games:
        tip = datetime.fromisoformat(g["tip_utc"].replace("Z", "+00:00"))
        if not (now - timedelta(hours=COVER_BACK_H) <= tip <= now + timedelta(hours=COVER_AHEAD_H)):
            continue
        hit = by_gid.get(g["game_id"])
        if not hit:
            out["games"][g["game_id"]] = {"status": "NOT_LISTED_BY_PROVIDER", "tip_utc": g["tip_utc"]}
            continue
        eid, h, a, start, ms = hit[0]
        dt = (datetime.fromisoformat(start.replace("Z", "+00:00")) - tip).total_seconds() / 60
        out["games"][g["game_id"]] = {"status": ms if len(hit) == 1 else "DUPLICATE_EVENTS", "tip_utc": g["tip_utc"],
                                      "provider_commence": start, "delta_min": round(dt), "provider_teams": f"{a} @ {h}"}
    return out


def main():
    os.makedirs(os.path.join(D, "odds"), exist_ok=True)
    status = {"generated_at": NOW.isoformat(timespec="seconds"), "providers": {}}
    try:
        games, rosters = platform()
    except Exception as e:
        status["error"] = f"PLATFORM_DB:{type(e).__name__}"
        json.dump(status, open(os.path.join(D, "odds", "odds_status.json"), "w"), indent=1)
        print(json.dumps(status))
        return
    tidx = team_index([{"team_id": t[0], "tricode": t[1], "city": t[2], "name": t[3]} for t in TEAMS])
    pending = [g for g in games if g["status"] == 1 and
               NOW + timedelta(minutes=10) <= datetime.fromisoformat(g["tip_utc"].replace("Z", "+00:00")) <= NOW + timedelta(hours=HORIZON_H)]
    store = OddsStore(os.path.join(D, "odds", "odds.db"))
    game_days_left = game_days_remaining(NOW)
    for name, cls in PROVIDERS.items():
        prov = cls()
        if name == "the_odds_api":
            prov.results_reserve = results_reserve(game_days_left)
        st = {"configured": prov.configured, "unit": prov.unit, "monthly_limit": prov.monthly_limit}
        if not prov.configured:
            st["state"] = "DISABLED_TERMS" if name == "bovada" else "NO_KEY"
            status["providers"][name] = st
            continue
        if not os.environ.get("ODDS_STATE_KEY", "").strip() and not os.environ.get("ODDS_ALLOW_CLEAR_STATE"):
            # the state branch is public: licensed quotes may only be persisted encrypted
            st["state"] = "NO_STATE_KEY"
            status["providers"][name] = st
            continue
        try:
            if name == "the_odds_api":
                st["coverage"] = coverage(prov, games, tidx, NOW)
            prop_ids, prop_mk = [], []
            if name == "the_odds_api":
                go, prop_mk, why, b = toa_decide(prov, store, pending, games, tidx, NOW)
                prop_ids = list(prop_mk)
            else:
                go, why, est, b = policy(prov, store, pending, NOW)
            st.update({"decision": why, "budget": {k: round(v, 1) if isinstance(v, float) else v for k, v in b.items() if v is not None}})
            st["props_priority"] = TOA_PROP_MARKETS if name == "the_odds_api" else None
            if (go or prop_ids) and os.environ.get("ODDS_DRY_RUN"):
                st.update({"state": "DRY_RUN", "fetched": False, "would_buy": {"game_lines": bool(go), "prop_games": len(prop_ids),
                                                                                 "markets": prop_mk}})
            elif go or prop_ids:
                tips = [datetime.fromisoformat(g["tip_utc"].replace("Z", "+00:00")) for g in pending]
                kw = {"prop_event_ids": prop_ids, "prop_markets": prop_mk, "game_lines": go} if name == "the_odds_api" else {}
                res = prov.fetch((min(tips) - timedelta(minutes=WINDOW_PAD_MIN)).isoformat(),
                                 (max(tips) + timedelta(minutes=WINDOW_PAD_MIN)).isoformat(), **kw)
                events, ev_game = [], {}
                for eid, h, a, start in res.events:
                    gid, ms = match_event(h, a, start, games, tidx)
                    ev_game[str(eid)] = (gid, ms)
                    events.append({"provider_event_id": str(eid), "home_name": h, "away_name": a, "commence_utc": start,
                                   "game_id": gid, "match_status": ms})
                rows = []
                for q in res.quotes:
                    gid, ms = ev_game.get(q.provider_event_id, (None, "UNMATCHED_GAME"))
                    d = {**q.dict(), "game_id": gid, "match_status": ms, "player_key": None, "player_id": None}
                    if q.kind == "PLAYER":
                        d["player_key"] = q.provider_player_id or player_key_from_provider(q.player_name, None)
                        pk = player_key_from_provider(q.player_name, q.provider_player_id)
                        pid, pms = match_player(pk, rosters.get(gid, {})) if gid else (None, "UNMATCHED_GAME")
                        d["player_id"] = pid
                        if ms == "MATCHED":
                            d["match_status"] = pms
                    rows.append(d)
                rec = store.record(res, rows, events)
                st.update({"state": "OK" if res.ok else "ERROR", "fetched": True, "http": res.http_status,
                           "error": res.error, "cost": res.cost_units, "events": res.n_events, "quotes": len(rows),
                           "changes": rec["n_changes"], "diag": res.headers if name == "bovada" else None,
                           "unmatched_players": sum(1 for r in rows if r["kind"] == "PLAYER" and r["player_id"] is None)})
            else:
                st.update({"state": "SKIPPED", "fetched": False})
        except Exception as e:      # an odds failure never propagates
            st.update({"state": "ERROR", "error": f"{type(e).__name__}: {str(e)[:120]}"})
            traceback.print_exc()
        last = store.last_fetch(name)
        st["last_fetch"] = {k: last[k] for k in ("requested_at", "ok", "http_status", "error", "n_events", "n_quotes")} if last else None
        status["providers"][name] = st
    status["pending_games"] = len(pending)
    json.dump(status, open(os.path.join(D, "odds", "odds_status.json"), "w"), indent=1)
    print(json.dumps(status, indent=1))


if __name__ == "__main__":
    main()
