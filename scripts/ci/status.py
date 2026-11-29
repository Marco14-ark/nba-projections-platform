"""Write the public system-status file shown on the page (no secrets, no paths)."""
import json, os, re, sys
from datetime import datetime, timezone
out, probe_f, cycle_log = sys.argv[1], sys.argv[2], sys.argv[3]
steps = json.loads(os.environ.get("STEPS_JSON", "{}"))
probe = json.load(open(probe_f)) if os.path.exists(probe_f) else {}
cyc, frozen, settled, errors = {}, 0, 0, []
if os.path.exists(cycle_log):
    txt = open(cycle_log).read()
    i = txt.find("{")
    try:
        cyc = json.loads(txt[i:]) if i >= 0 else {}
    except json.JSONDecodeError:
        errors.append("cycle output not parseable")
    for cat, v in (cyc.get("forecast") or {}).items():
        frozen += len(re.findall(r'"status": "COMPUTED"', v))
        if v.startswith("FAILED"):
            errors.append(f"forecast {cat} failed")
    for cat, v in (cyc.get("settle") or {}).items():
        settled += len(re.findall(r'"status": "SETTLED"', v))
        if v.startswith("FAILED"):
            errors.append(f"settlement {cat} failed")
OPTIONAL = ("team roster (stats.nba.com)", "results: balldontlie games (free key required)", "results: stats.nba.com boxscore")   # enhancement only: names/current team also come from boxscores
bad_sources = [k for k, v in probe.items() if isinstance(v, dict) and v.get("http") != 200]
# where this cycle's inputs came from (written by fetch_capture.py / inbox.py): FULL | BROWSER_CAPTURE | DEGRADED | UNAVAILABLE
ds_f = os.path.join(os.environ.get("NBA_DATA_DIR", ""), "live", "data_source.json")
data_source = json.load(open(ds_f)) if os.path.exists(ds_f) else None
# plan B: nba.com blocked the runner but a browser capture from the inbox branch was used instead
fallback = steps.get("fetch") not in ("success", None) and steps.get("inbox") == "success"
if fallback and not data_source:
    data_source = {"state": "BROWSER_CAPTURE", "detail": []}
state = (data_source or {}).get("state", "FULL")
CDN = tuple(k for k in bad_sources if "cdn.nba.com" in k)
handled = state in ("BROWSER_CAPTURE", "DEGRADED")
errors += [f"source unavailable: {k}" for k in bad_sources if k not in OPTIONAL and not (handled and k in CDN)]
warnings = [f"optional source unavailable: {k}" for k in bad_sources if k in OPTIONAL]
if handled and CDN:
    warnings.append(f"cdn.nba.com refused the cloud runner ({', '.join(CDN)})")
if state == "BROWSER_CAPTURE":
    warnings.append("nba.com blocked the cloud runner; data from a browser capture (inbox) was used")
    steps = {**steps, "fetch": "fallback"}
elif state == "DEGRADED":
    warnings.append("STALE DATA: cloud-only degraded mode — " + "; ".join((data_source or {}).get("detail") or []))
    steps = {**steps, "fetch": "degraded"}
elif state == "UNAVAILABLE":
    errors.append("DATA UNAVAILABLE: " + "; ".join([(data_source or {}).get("detail") or ""] if isinstance((data_source or {}).get("detail"), str) else (data_source or {}).get("detail") or []))
OPTIONAL_STEPS = ("odds", "market_gate", "inbox", "alt_results", "results_api", "scores", "credits", "odds_audit", "ledger", "photos", "props_audit", "settle_evals")      # sportsbook capture never blocks projections
# the inbox is an optional backup: "nothing new to use" (exit 1) is normal, not a failure
steps = {k: v for k, v in steps.items() if not (k == "inbox" and v in ("skipped", "failure"))}
errors += [f"step failed: {k}" for k, v in steps.items() if v not in ("success", "skipped", "fallback", "degraded") and k not in OPTIONAL_STEPS]
warnings += [f"optional step failed: {k}" for k, v in steps.items() if v not in ("success", "skipped") and k in OPTIONAL_STEPS]
odds_f = os.path.join(os.environ.get("NBA_DATA_DIR", ""), "odds", "odds_status.json")
odds = None
if os.path.exists(odds_f):
    o = json.load(open(odds_f))
    odds = {"checked_at": o.get("generated_at"), "pending_games": o.get("pending_games"),
            "providers": {k: {x: v.get(x) for x in ("configured", "state", "decision", "http", "error", "events", "quotes",
                                                     "unmatched_players", "last_fetch")} for k, v in (o.get("providers") or {}).items()}}
# settlement audit trail: which cloud run settled which games against which frozen snapshots (append-only file)
import glob, sqlite3
settled_now, D_ = [], os.environ.get("NBA_DATA_DIR", "")
since = os.environ.get("RUN_STARTED_AT")
if since and D_:
    for db in sorted(glob.glob(os.path.join(D_, "live", "*.db"))):
        try:
            c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
            rows = c.execute("""SELECT game_id, snapshot_id, category, stack, settle_method, COUNT(*), MIN(settled_at)
                                FROM settlements WHERE settled_at >= ? GROUP BY game_id, snapshot_id, category""", (since,)).fetchall()
        except sqlite3.Error:
            continue
        for g_, sid, cat, stack, meth, n, at in rows:
            settled_now.append({"db": os.path.basename(db), "game_id": g_, "snapshot_id": sid, "category": cat, "stack": stack,
                                "settle_method": meth, "rows": n, "settled_at": at})
    if settled_now:
        with open(os.path.join(D_, "live", "settlement_audit.jsonl"), "a") as fh:
            for x in settled_now:
                fh.write(json.dumps({**x, "run_id": os.environ.get("GITHUB_RUN_ID"), "run_started_at": since}) + "\n")
audit_f = os.path.join(D_, "live", "settlement_audit.jsonl") if D_ else ""
audit = [json.loads(l) for l in open(audit_f) if l.strip()] if audit_f and os.path.exists(audit_f) else []
audit = [a for a in audit if a.get("game_id")]
status = {"run_finished_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
          "run_url": f"{os.environ.get('GITHUB_SERVER_URL','')}/{os.environ.get('GITHUB_REPOSITORY','')}/actions/runs/{os.environ.get('GITHUB_RUN_ID','')}",
          "runner": "GitHub Actions (ubuntu-latest)", "steps": steps,
          "sources": {k: {"ok": v.get("http") == 200, "http": v.get("http")} for k, v in probe.items() if isinstance(v, dict)},
          "archive": cyc.get("archive"), "snapshots_frozen_this_run": frozen, "games_settled_this_run": settled,
          "odds": odds,
          "settlement_this_run": settled_now,
          "cloud_settlements_total": {"runs": len({a.get("run_id") or a.get("at", "")[:16] for a in audit}), "games": len({a["game_id"] for a in audit}),
                                      "first": min((a.get("settled_at") or a.get("at") for a in audit if a.get("settled_at") or a.get("at")), default=None)},
          "data_state": state, "data_source": data_source,
          "ok": not errors, "errors": errors, "warnings": warnings}
json.dump(status, open(out, "w"), indent=1)
print(json.dumps(status, indent=1))
