"""SportsGameOdds final results (box-score level) — cloud-reachable, $0 (Amateur plan: "Results", "Player Stats",
"Box Scores"), same key as the odds integration (SGO_API_KEY).

What it gives: final team points and per-player minutes, points, rebounds, assists, threes made, FGA, FGM, 3PA.
What it does NOT give: play-by-play, stints, starters. So it can settle results, but it cannot rebuild the model's
input history (rotations, usage), which still needs the official NBA play-by-play.

Event layout (docs, 2026-11-28): results.<periodID>.<statEntityID>.<statID>, statEntityID = 'home' | 'away' | player
id ('FIRST_LAST_1_NBA'); players.<id> = {name, teamID}; getEvents filters finalized=true, expandResults=true.
The exact player-level shape is VERIFIED ONLY by the cross-validation against official NBA boxes (validate()):
nothing from this source settles a game until it has matched official boxes exactly on enough games."""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone

BASE = "https://api.sportsgameodds.com/v2/events"
STATS = {"minutes": ("minutesPlayed",), "pts": ("points",), "reb": ("rebounds",), "ast": ("assists",),
         "fg3m": ("threePointersMade",), "fga": ("fieldGoalsAttempted",), "fgm": ("fieldGoalsMade",),
         "fg3a": ("threePointersAttempted",)}
COMPARE = ("pts", "reb", "ast", "fg3m")          # settlement stats: must match the official box exactly
MIN_VERIFIED_GAMES = 10


def _num(x):
    try:
        return None if x is None or x == "" else float(x)
    except (TypeError, ValueError):
        return None


def fetch_finalized(key: str, starts_after: str, starts_before: str, session=None, max_pages: int = 3) -> dict:
    """-> {ok, http, error, events, cost, sha256}. Never raises into the cycle."""
    import requests
    s = session or requests
    params = {"leagueID": "NBA", "finalized": "true", "expandResults": "true", "startsAfter": starts_after,
              "startsBefore": starts_before, "limit": 50}
    out = {"ok": False, "http": 0, "error": None, "events": [], "cost": 0, "sha256": None}
    h = hashlib.sha256()
    for _ in range(max_pages):
        try:
            r = s.get(BASE, params=params, headers={"x-api-key": key}, timeout=30)
        except Exception as e:                       # noqa: BLE001
            out["error"] = f"NETWORK:{type(e).__name__}"
            return out
        out["http"] = r.status_code
        if r.status_code != 200:
            out["error"] = f"HTTP_{r.status_code}"
            return out
        h.update(r.content)
        body = r.json()
        evs = body.get("data") or []
        out["events"] += evs
        out["cost"] += len(evs)
        if not body.get("nextCursor") or not evs:
            break
        params["cursor"] = body["nextCursor"]
    out["ok"], out["sha256"] = True, h.hexdigest()
    return out


def parse(ev: dict) -> dict | None:
    """Normalise one finalized event. None if it is not final or has no team points."""
    st = ev.get("status") or {}
    res = (ev.get("results") or {}).get("game") or {}
    hp, ap = _num((res.get("home") or {}).get("points")), _num((res.get("away") or {}).get("points"))
    if not (st.get("finalized") or st.get("completed") or st.get("ended")) or hp is None or ap is None:
        return None
    teams = ev.get("teams") or {}
    tid = {(teams.get(s) or {}).get("teamID"): s for s in ("home", "away")}
    players = []
    for pid, stats in res.items():
        if pid in ("home", "away", "all") or not isinstance(stats, dict):
            continue
        info = (ev.get("players") or {}).get(pid) or {}
        side = tid.get(info.get("teamID"))
        row = {"sgo_id": pid, "name": info.get("name") or " ".join(x for x in (info.get("firstName"), info.get("lastName")) if x),
               "side": side}
        for k, ids in STATS.items():
            v = next((_num(stats.get(i)) for i in ids if stats.get(i) is not None), None)
            row[k] = v
        players.append(row)
    return {"event_id": str(ev.get("eventID")), "starts_at": st.get("startsAt"),
            "home": ((teams.get("home") or {}).get("names") or {}).get("long") or (teams.get("home") or {}).get("teamID") or "",
            "away": ((teams.get("away") or {}).get("names") or {}).get("long") or (teams.get("away") or {}).get("teamID") or "",
            "home_pts": int(hp), "away_pts": int(ap), "players": players}


def settle_rows(parsed: dict, pid_of: dict, team_ids: dict) -> tuple[list[dict] | None, list[str]]:
    """Rows for pipeline.settle.settle_published. pid_of: sgo_id -> internal player id (None = unmatched).
    Refuses (None, problems) when any player who logged minutes cannot be identified, or a side is unknown:
    a missing row would silently settle that player as a non-participant."""
    rows, problems = [], []
    for p in parsed["players"]:
        played = (p["minutes"] or 0) > 0
        if p["side"] not in ("home", "away"):
            problems.append(f"unknown team for {p['name']}")
            continue
        pid = pid_of.get(p["sgo_id"])
        if pid is None:
            if played:
                problems.append(f"unmatched player with minutes: {p['name']}")
            continue
        if played and any(p[k] is None for k in COMPARE):
            problems.append(f"missing stats for {p['name']}")
        rows.append({"player_id": pid, "team_id": team_ids[p["side"]], "played": int(played),
                     "available": int(played),   # SGO has no dressed/inactive flag; conditional games are not settled
                     "minutes": p["minutes"] or 0.0, "pts": p["pts"] or 0, "reb": p["reb"] or 0, "ast": p["ast"] or 0,
                     "fg3m": p["fg3m"] or 0})
    return (None, problems) if problems else (rows, [])


def compare(official_rows: list[dict], alt_rows: list[dict], official_score: tuple, alt_score: tuple) -> list[str]:
    """Exact agreement on team points and on pts/reb/ast/fg3m of every player who played (minutes within 1)."""
    bad = []
    if tuple(official_score) != tuple(alt_score):
        bad.append(f"score {official_score} vs {alt_score}")
    a = {r["player_id"]: r for r in alt_rows}
    for o in official_rows:
        if not o["played"]:
            continue
        r = a.get(o["player_id"])
        if r is None or not r["played"]:
            bad.append(f"{o['player_id']} missing in alternate source")
            continue
        for k in COMPARE:
            if float(o[k]) != float(r[k]):
                bad.append(f"{o['player_id']} {k} {o[k]} vs {r[k]}")
        if abs(float(o["minutes"]) - float(r["minutes"])) > 1.0:
            bad.append(f"{o['player_id']} minutes {o['minutes']:.1f} vs {r['minutes']:.1f}")
    extra = {p for p, r in a.items() if r["played"]} - {o["player_id"] for o in official_rows if o["played"]}
    bad += [f"{p} played only in alternate source" for p in sorted(extra)]
    return bad


def verification_status(report: dict) -> str:
    """VERIFIED only after MIN_VERIFIED_GAMES games compared and every one matched exactly."""
    n, ok = report.get("games_compared", 0), report.get("games_exact", 0)
    if n >= MIN_VERIFIED_GAMES and ok == n:
        return "VERIFIED"
    return "FAILED" if ok < n else "PENDING"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()
