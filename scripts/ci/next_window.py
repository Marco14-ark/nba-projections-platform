"""Next refresh-window target for the precision timer (GitHub cron is best-effort and was observed to
drift 30-200 min; a workflow that sleeps on a runner is exact to the second and free on public repos).

Targets per upcoming game: tip-355m (6H), tip-87m (90M), tip-28m (30M), tip-10m (15M; V42: was 13, moved later with the
urgent fast path of scripts/ci/urgent.py) — each a few
minutes after the window opens so the cycle (≈3 min) freezes inside the window. Nearby targets
(< 6 min apart) are merged.  V60 heartbeat: with no target in the next HEARTBEAT_S + QUIET_S the timer still fires HEARTBEAT_S
after the last publication (GitHub skips most scheduled runs: 385 min without a cycle on 2027-01-01).  Usage: next_window.py SLATE_JSON [NOW_ISO] -> JSON {target, wait_s, game_ids}"""
from __future__ import annotations

import json, sys
from datetime import datetime, timedelta, timezone

OFFSETS = (355, 87, 28, 10)
HEARTBEAT_S = 50 * 60        # the health alert is 75 min between cycles
QUIET_S = 12 * 60            # no heartbeat this close to a real target
HEARTBEAT_MIN_S = 15 * 60    # never sooner than this (a publication that fails must not become a loop)
MAX_WAIT_S = 5 * 3600 + 40 * 60      # stay under the 6 h job limit
MIN_LEAD_S = -120    # V59: a timer re-armed just before or after a target still fires it at once (it used to be skipped)


def targets(slate: dict, now: datetime):
    out = []
    for g in slate.get("games", []):
        if g.get("status") not in (None, "SCHEDULED", "PREGAME"):
            continue
        tip = datetime.fromisoformat(g["tip_utc"].replace("Z", "+00:00"))
        for off in OFFSETS:
            t = tip - timedelta(minutes=off)
            if t > now + timedelta(seconds=MIN_LEAD_S):
                out.append((t, g["game_id"]))
    out.sort()
    merged = []
    for t, gid in out:
        if merged and (t - merged[-1][0]).total_seconds() < 360:
            merged[-1][1].append(gid)
        else:
            merged.append((t, [gid]))
    return merged


def heartbeat(slate: dict, now: datetime, first: datetime | None) -> datetime | None:
    """when to fire without a window target; None = the next target comes soon enough"""
    last = now
    if slate.get("generated_at"):
        last = min(now, datetime.fromisoformat(slate["generated_at"].replace("Z", "+00:00")))
    t = max(last + timedelta(seconds=HEARTBEAT_S), now + timedelta(seconds=HEARTBEAT_MIN_S))
    return None if first is not None and (first - t).total_seconds() < QUIET_S else t


def main():
    slate = json.load(open(sys.argv[1]))
    now = datetime.fromisoformat(sys.argv[2]) if len(sys.argv) > 2 else datetime.now(timezone.utc)
    m = targets(slate, now)
    hb = heartbeat(slate, now, m[0][0] if m else None)
    if hb is not None:
        print(json.dumps({"target": hb.isoformat(), "wait_s": int((hb - now).total_seconds()), "game_ids": [], "heartbeat": True}))
        return
    t, gids = m[0]
    wait = int((t - now).total_seconds())
    print(json.dumps({"target": t.isoformat(), "wait_s": wait if wait <= MAX_WAIT_S else None,
                      "game_ids": gids, "beyond_limit": wait > MAX_WAIT_S}))


if __name__ == "__main__":
    main()
