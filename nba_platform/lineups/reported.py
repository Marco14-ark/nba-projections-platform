"""Provider-REPORTED starting fives (V23). A reported five is never an official confirmation.

five_from_report: provider rows -> identified starter ids of ONE team (players identified on another team, unknown
or ambiguous names are dropped and counted; a five is `complete` only with exactly 5 identified starters).
usable: a report may feed the lineup shadow only if complete, captured before tip and not after `now` (replays)."""
from __future__ import annotations

from datetime import datetime

from ..sources.identity import identify


def five_from_report(rows, roster: dict, team_of: dict, team_id: int, directory: dict) -> dict:
    names = [n for n, is_st, _ in rows if is_st is True]
    ids, dropped = [], 0
    for n in names:
        pid = identify(n, roster, directory)
        if pid is None or team_of.get(pid, team_id) != team_id or pid in ids:
            dropped += 1
            continue
        ids.append(pid)
    return {"starters": sorted(ids), "n_reported": len(names), "n_unidentified": dropped,
            "complete": len(names) == 5 and dropped == 0 and len(ids) == 5}


def _dt(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def usable(entry: dict, now: datetime, tip_utc: str | None = None) -> bool:
    if not entry or not entry.get("complete"):
        return False
    at = _dt(entry["observed_at"])
    return at <= now and (tip_utc is None or at < _dt(tip_utc))
