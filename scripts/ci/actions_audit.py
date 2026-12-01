"""GitHub Actions reliability of the nba-cycle (V24). Uses the gh CLI (GH_TOKEN with actions:read).

  python scripts/ci/actions_audit.py OUT_JSON [DAYS=30] [REPO]

Per UTC day: scheduled cron slots (cron "7,37 * * * *" = 48/day), scheduled runs that actually started, dispatched runs
(window timer / watchdog / manual), technical failures (conclusion failure), cancelled runs, recoveries (a failure
followed by a success), the longest gap between consecutive cycle starts and minutes without any successful cycle.
Data-source limitations (cloud-only DEGRADED mode: cdn.nba.com refuses the runner) are counted separately from
technical failures, from data/live/data_quality_log.jsonl."""
import json, os, subprocess, sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone

D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")


def runs(repo, since):
    out, page = [], 1
    while page <= 20:
        r = subprocess.run(["gh", "api", f"repos/{repo}/actions/workflows/nba-cycle.yml/runs?per_page=100&page={page}&created=>={since}",
                            "-q", ".workflow_runs[] | [.created_at, .run_started_at, .updated_at, .event, .status, .conclusion, .id] | @json"],
                           capture_output=True, text=True)
        if r.returncode != 0:
            return out, r.stderr.strip()[:200]
        rows = [json.loads(x) for x in r.stdout.splitlines() if x.strip()]
        out += rows
        if len(rows) < 100:
            break
        page += 1
    return out, None


def main(path, days=30, repo=None):
    repo = repo or os.environ.get("GITHUB_REPOSITORY", "Marco14-ark/nba-projections-platform")
    now = datetime.now(timezone.utc)
    since = (now - timedelta(days=days)).date().isoformat()
    rs, err = runs(repo, since)
    dt = lambda s: datetime.fromisoformat(s.replace("Z", "+00:00"))
    rs = sorted(rs, key=lambda r: r[0])
    by = defaultdict(lambda: {"cron_slots": 48, "scheduled_started": 0, "dispatched": 0, "failures": 0, "cancelled": 0,
                              "successes": 0, "recoveries": 0, "longest_gap_min": 0, "minutes_without_success": 0})
    last_ok, prev_fail, prev_start = None, False, None
    for created, started, updated, event, status, concl, rid in rs:
        d = by[created[:10]]
        if event == "schedule":
            d["scheduled_started"] += 1
        else:
            d["dispatched"] += 1
        if concl == "failure":
            d["failures"] += 1
            prev_fail = True
        elif concl == "cancelled":
            d["cancelled"] += 1
        elif concl == "success":
            d["successes"] += 1
            if prev_fail:
                d["recoveries"] += 1
                prev_fail = False
            t = dt(updated)
            if last_ok:
                gap = (t - last_ok).total_seconds() / 60
                if gap > 60:
                    by[updated[:10]]["minutes_without_success"] += round(gap - 30)
            last_ok = t
        t0 = dt(started or created)
        if prev_start:
            g = (t0 - prev_start).total_seconds() / 60
            d["longest_gap_min"] = max(d["longest_gap_min"], round(g))
        prev_start = t0
    for k, d in by.items():
        d["scheduled_missed"] = max(0, d["cron_slots"] - d["scheduled_started"])
    degraded = defaultdict(int)
    dq = os.path.join(D, "live", "data_quality_log.jsonl")
    if os.path.exists(dq):
        for l in open(dq):
            if l.strip():
                x = json.loads(l)
                if x.get("state") == "DEGRADED" and (x.get("cycle_at") or "")[:10] >= since:
                    degraded[x["cycle_at"][:10]] += 1
    tot = lambda k: sum(d[k] for d in by.values())
    rep = {"generated_at": now.isoformat(timespec="seconds"), "days": days, "error": err,
           "by_day": dict(sorted(by.items())), "degraded_cycles_by_day": dict(sorted(degraded.items())),
           "totals": {k: tot(k) for k in ("cron_slots", "scheduled_started", "scheduled_missed", "dispatched", "failures", "cancelled", "successes",
                                          "recoveries", "minutes_without_success")},
           "note": "GitHub starts scheduled runs late or skips them under load; the window timer and the watchdog dispatch cycles to "
                   "compensate. DEGRADED cycles are a data-source limitation (official NBA site refuses cloud runners), not a failure."}
    t = rep["totals"]
    rep["totals"]["success_rate"] = round(t["successes"] / max(1, t["successes"] + t["failures"]), 4)
    json.dump(rep, open(path, "w"), indent=1)
    return rep


if __name__ == "__main__":
    r = main(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 30, sys.argv[3] if len(sys.argv) > 3 else None)
    print(json.dumps(r["totals"], indent=1))
