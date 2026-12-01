"""Box-score possession estimate (V25): team possessions = FGA + 0.44*FTA - OREB + TOV, game = mean of both teams.

Only used where official play-by-play possessions do not exist, and only after validation against official
play-by-play possessions (performance report: `possession_estimator_validation`). Returns None when any field is
missing: a missing stat is never treated as zero."""
from __future__ import annotations

KEYS = ("fieldGoalsAttempted", "freeThrowsAttempted", "reboundsOffensive", "turnovers")


def team_possessions(team: dict) -> float | None:
    tot = {k: 0.0 for k in KEYS}
    played = [p for p in team.get("players") or [] if str(p.get("played", "0")) == "1"]
    if not played:
        return None
    for p in played:
        st = p.get("statistics") or {}
        for k in KEYS:
            if st.get(k) is None:
                return None
            tot[k] += float(st[k])
    return tot["fieldGoalsAttempted"] + 0.44 * tot["freeThrowsAttempted"] - tot["reboundsOffensive"] + tot["turnovers"]


def game_possessions(box: dict) -> float | None:
    h, a = team_possessions(box.get("homeTeam") or {}), team_possessions(box.get("awayTeam") or {})
    return None if h is None or a is None else (h + a) / 2
