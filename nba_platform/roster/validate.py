"""Roster validation from OFFICIAL evidence only, keyed by NBA personId (player_id 'P<personId>'), never by name.

Evidence per player (each with its own timestamp):
  ROSTER   official team roster (stats.nba.com commonteamroster) from the latest capture that had one
  INJURY   official NBA injury report: the team the league lists the player under
  BOX      the player's latest official box score this season
The NEWEST official evidence decides the current team. A forecast that projects a player for a different team than
that evidence, or a projected rotation player with no official evidence at all, makes the game ROSTER_UNCERTAIN.
Movements (trades, signings, waivers, two-way call-ups) are detected as a change between the player's last box team
and a newer roster/injury team."""
from __future__ import annotations

from dataclasses import dataclass, field

MIN_RELEVANT = 12.0      # projected minutes that make a roster error material for the game


@dataclass
class Evidence:
    team_id: int
    at: str           # ISO timestamp (UTC or offset)
    source: str       # ROSTER | INJURY | BOX


@dataclass
class RosterBook:
    evidence: dict = field(default_factory=dict)          # player_id -> [Evidence]

    def add(self, pid: str, team_id, at: str | None, source: str):
        if pid and team_id and at:
            self.evidence.setdefault(pid, []).append(Evidence(int(team_id), str(at), source))

    def current(self, pid: str) -> Evidence | None:
        ev = self.evidence.get(pid)
        return max(ev, key=lambda e: _key(e.at)) if ev else None

    def movement(self, pid: str) -> dict | None:
        """Last box team differs from a newer ROSTER/INJURY team -> the player moved."""
        ev = self.evidence.get(pid) or []
        box = [e for e in ev if e.source == "BOX"]
        if not box:
            return None
        lb = max(box, key=lambda e: _key(e.at))
        newer = [e for e in ev if e.source != "BOX" and _key(e.at) > _key(lb.at) and e.team_id != lb.team_id]
        if not newer:
            return None
        n = max(newer, key=lambda e: _key(e.at))
        return {"from_team": lb.team_id, "to_team": n.team_id, "evidence": n.source, "since": n.at, "last_box": lb.at}


def _key(ts: str) -> str:
    """Comparable UTC-ish key: normalise 'Z' and drop sub-seconds; offsets are converted when present."""
    from datetime import datetime, timezone
    try:
        t = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        if t.tzinfo is None:
            t = t.replace(tzinfo=timezone.utc)
        return t.astimezone(timezone.utc).isoformat()[:19]
    except ValueError:
        return str(ts)[:19]


def check_game(book: RosterBook, projected: list[dict], home_id: int, away_id: int) -> dict:
    """projected: [{player_id, player, team_id, minutes}] from the frozen snapshot.
    -> {status: OK | ROSTER_UNCERTAIN, conflicts:[...], unverified:[...]}"""
    conflicts, unverified = [], []
    for p in projected:
        if (p.get("minutes") or 0) < MIN_RELEVANT:
            continue
        cur = book.current(p["player_id"])
        if cur is None:
            unverified.append({"player_id": p["player_id"], "player": p.get("player"), "team_id": p["team_id"]})
        elif cur.team_id != p["team_id"]:
            conflicts.append({"player_id": p["player_id"], "player": p.get("player"), "forecast_team": p["team_id"],
                              "official_team": cur.team_id, "source": cur.source, "at": cur.at,
                              "in_this_game": cur.team_id in (home_id, away_id)})
    return {"status": "ROSTER_UNCERTAIN" if conflicts or unverified else "OK", "conflicts": conflicts, "unverified": unverified}
