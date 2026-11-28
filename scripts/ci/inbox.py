"""Browser-capture inbox (plan B when nba.com blocks the cloud runner).

  python scripts/ci/inbox.py take INBOX_DIR STATE_DATA_DIR OUT.json [--now ISO]

Picks the newest capture_*.json.gz in INBOX_DIR (checkout of the `inbox` branch) that this state has not
consumed yet, validates it, writes it to OUT.json and records it as consumed (state/data/live/inbox_consumed.json).
Exit codes: 0 = capture ready (prints {"forecast": bool}); 1 = nothing usable.
A capture older than MAX_FORECAST_AGE_H can still archive finals and settle games, but is never used to freeze
new snapshots ("forecast": false): stale inputs must not drive a pregame forecast."""
from __future__ import annotations

import glob
import gzip
import json
import os
import sys
from datetime import datetime, timezone

MAX_FORECAST_AGE_H = 3.0
MAX_AGE_H = 72.0
REQUIRED = ("captured_at", "schedule", "pregame_box", "finals")


def _dt(s: str) -> datetime:
    t = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def validate(c: dict, now: datetime | None = None) -> list[str]:
    bad = [f"missing {k}" for k in REQUIRED if k not in c]
    if bad:
        return bad
    if not c["schedule"]:
        bad.append("empty schedule")
    try:
        t = _dt(c["captured_at"])
    except (TypeError, ValueError):
        return bad + ["bad captured_at"]
    if now is not None and t > now:
        bad.append("captured_at in the future")
    for f in c["finals"]:
        if not isinstance(f, dict) or not {"gameId", "actions", "box"} <= set(f) or str(f["box"].get("gameId")) != str(f["gameId"]):
            bad.append(f"malformed final {f.get('gameId') if isinstance(f, dict) else f}")
    for g in c["schedule"]:
        if not {"gameId", "t", "h", "a", "st"} <= set(g):
            bad.append("malformed schedule row")
            break
    return bad


def take(inbox: str, data: str, out: str, now: datetime) -> dict | None:
    ledger_p = os.path.join(data, "live", "inbox_consumed.json")
    ledger = json.load(open(ledger_p)) if os.path.exists(ledger_p) else {"consumed": []}
    done = set(ledger["consumed"])
    files = sorted(glob.glob(os.path.join(inbox, "capture_*.json.gz")), reverse=True)
    for f in files:
        name = os.path.basename(f)
        if name in done:
            continue
        c = json.loads(gzip.open(f).read())
        bad = validate(c, now)
        age_h = (now - _dt(c["captured_at"])).total_seconds() / 3600 if not bad else None
        if bad or age_h > MAX_AGE_H:
            print(json.dumps({"skipped": name, "problems": bad, "age_h": age_h}))
            continue
        json.dump(c, open(out, "w"))
        ledger["consumed"] = (ledger["consumed"] + [name])[-500:]
        os.makedirs(os.path.dirname(ledger_p), exist_ok=True)
        json.dump(ledger, open(ledger_p, "w"), indent=1)
        json.dump({"state": "BROWSER_CAPTURE", "at": now.isoformat(), "detail": [f"browser capture {c['captured_at']} ({name})"]},
                  open(os.path.join(data, "live", "data_source.json"), "w"))
        return {"capture": name, "captured_at": c["captured_at"], "age_h": round(age_h, 2),
                "forecast": age_h <= MAX_FORECAST_AGE_H, "finals": len(c["finals"]), "pregame": len(c["pregame_box"])}
    return None


if __name__ == "__main__":
    if sys.argv[1] != "take":
        sys.exit("usage: inbox.py take INBOX_DIR STATE_DATA_DIR OUT.json [--now ISO]")
    now = _dt(sys.argv[sys.argv.index("--now") + 1]) if "--now" in sys.argv else datetime.now(timezone.utc)
    r = take(sys.argv[2], sys.argv[3], sys.argv[4], now) if os.path.isdir(sys.argv[2]) else None
    print(json.dumps(r or {"capture": None}))
    gh_out = os.environ.get("GITHUB_OUTPUT")
    if gh_out and r:
        with open(gh_out, "a") as f:
            f.write(f"forecast={'true' if r['forecast'] else 'false'}\n")
    sys.exit(0 if r else 1)
