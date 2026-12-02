"""V38 schedule verification when cdn.nba.com refuses the runner (stored schedule = degraded mode).

Every upcoming stored game (official NBA gameId) is checked against independent, authorized sources reachable from
GitHub Actions: The Odds API event list (free, 0 credits) and Highlightly /matches (free plan, only spare requests).
Games are matched with the SAME rule the odds capture uses (odds.match.match_event: both teams + tip within 8 h), so a
game verified here carries the identifier the quotes are attached to.

Per game: VERIFIED (every source that lists it agrees on the tip within TOL_MIN), TIME_CHANGED (two independent
sources agree with each other on a different tip -> the stored tip is corrected), TIME_UNCONFIRMED (a single source,
or sources that disagree, differ from the stored tip -> nothing changed, flagged), NOT_LISTED (no source lists it).
Events of NBA teams that match no stored game are reported as UNSCHEDULED: no NBA gameId is ever invented for them."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from ..odds.match import _team_of, match_event, team_index
from .teams import TEAMS

TOL_MIN = 20
HORIZON_H = 72


def _dt(s):
    return datetime.fromisoformat(str(s).replace("Z", "+00:00"))


def verify(stored: list[dict], sources: dict, now: datetime, horizon_h: float = HORIZON_H) -> dict:
    """stored: capture schedule rows {gameId, t, h, a, st}. sources: {name: {"events": [(home, away, commence)], "error": str|None}}."""
    idx = team_index([{"team_id": t[0], "tricode": t[1], "city": t[2], "name": t[3]} for t in TEAMS])
    games = [{"game_id": g["gameId"], "home_team_id": g["h"], "away_team_id": g["a"], "tip_utc": g["t"]} for g in stored]
    up = {g["game_id"]: g for g, s in zip(games, stored)
          if s.get("st") != 3 and now - timedelta(hours=3) < _dt(g["tip_utc"]) <= now + timedelta(hours=horizon_h)}
    seen: dict = {gid: {} for gid in up}
    unscheduled, src_out = [], {}
    for name, s in sources.items():
        evs = s.get("events") or []
        src_out[name] = {"events": len(evs), "error": s.get("error")}
        hits: dict = {}
        for h, a, c in evs:
            try:
                t0 = _dt(c)
            except (ValueError, TypeError):
                continue
            if not (now - timedelta(hours=3) < t0 <= now + timedelta(hours=horizon_h)):
                continue
            gid, ms = match_event(h, a, c, games, idx)
            if ms == "MATCHED" and gid in up:
                hits.setdefault(gid, []).append(t0)
            elif ms in ("UNMATCHED_GAME",) and _team_of(h, idx) and _team_of(a, idx):
                unscheduled.append({"source": name, "home": h, "away": a, "commence": c})
        for gid, ts in hits.items():
            if len(ts) == 1:                                  # two events on one game: ambiguous, not used
                seen[gid][name] = ts[0]
    out, changes = {}, {}
    for gid, g in up.items():
        tip = _dt(g["tip_utc"])
        obs = seen[gid]
        d = {k: round((v - tip).total_seconds() / 60) for k, v in obs.items()}
        if not obs:
            state = "NOT_LISTED"
        elif all(abs(x) <= TOL_MIN for x in d.values()):
            state = "VERIFIED"
        else:
            vals = list(obs.values())
            agree = len(vals) >= 2 and max(vals) - min(vals) <= timedelta(minutes=TOL_MIN)
            if agree:
                state = "TIME_CHANGED"
                new = min(vals)
                changes[gid] = new.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
            else:
                state = "TIME_UNCONFIRMED"
        out[gid] = {"state": state, "sources": sorted(obs), "delta_min": d}
    counts: dict = {}
    for v in out.values():
        counts[v["state"]] = counts.get(v["state"], 0) + 1
    return {"checked_at": now.isoformat(), "horizon_h": horizon_h, "tolerance_min": TOL_MIN, "sources": src_out,
            "games": out, "changes": changes, "unscheduled": unscheduled, "counts": counts}


def apply(stored: list[dict], result: dict) -> list[dict]:
    """Stored schedule with tips corrected only where two independent sources agreed (TIME_CHANGED)."""
    ch = result.get("changes") or {}
    return [{**g, "t": ch[g["gameId"]], "t_stored": g["t"]} if g["gameId"] in ch else g for g in stored]
