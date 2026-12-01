"""Free alerting through a GitHub issue (GitHub e-mails the repository owner on new issues/comments).

  python scripts/ci/alert_issue.py HEALTH_JSON RUN_URL      (needs GH_TOKEN with issues:write; uses the gh CLI)

CRITICAL -> open the alert issue (label nba-alert) or comment on it when the set of problems changed or 3 h passed.
Healthy (OK/WARN) -> comment 'resolved' and close an open alert issue. Never fails the job."""
import json, subprocess, sys
from datetime import datetime, timezone

LABEL = "nba-alert"


def gh(*args, inp=None):
    r = subprocess.run(["gh", *args], capture_output=True, text=True, input=inp)
    return r.stdout.strip() if r.returncode == 0 else None


def main(path, run_url):
    h = json.load(open(path))
    crit = [i for i in h["issues"] if i["severity"] == "CRITICAL"]
    codes = sorted({i["code"] for i in crit})
    gh("label", "create", LABEL, "--color", "B60205", "--description", "Automatic NBA platform health alert", "--force")
    cur = json.loads(gh("issue", "list", "--label", LABEL, "--state", "open", "--json", "number,title,updatedAt", "--limit", "1") or "[]")
    lines = "\n".join(f"- **{i['code']}** ({i['severity']}): {i['detail']}" for i in h["issues"])
    if crit:
        body = (f"Health check {h['checked_at']}: **{h['status']}**\n\n{lines}\n\nRun: {run_url}\n\n"
                f"<!-- codes:{','.join(codes)} -->")
        if not cur:
            gh("issue", "create", "--title", f"NBA platform alert: {', '.join(codes)}", "--label", LABEL, "--body", body)
            return "opened"
        num = str(cur[0]["number"])
        last = json.loads(gh("issue", "view", num, "--json", "comments,body") or "{}")
        texts = [last.get("body", "")] + [c.get("body", "") for c in last.get("comments", [])]
        prev = next((t for t in reversed(texts) if "<!-- codes:" in t), "")
        age_h = (datetime.now(timezone.utc) - datetime.fromisoformat(cur[0]["updatedAt"].replace("Z", "+00:00"))).total_seconds() / 3600
        if f"<!-- codes:{','.join(codes)} -->" not in prev or age_h >= 3:
            gh("issue", "comment", num, "--body", body)
            return "commented"
        return "unchanged"
    if cur:
        num = str(cur[0]["number"])
        gh("issue", "comment", num, "--body", f"Resolved: health {h['status']} at {h['checked_at']}.\n\n{lines or 'No issues.'}\n\nRun: {run_url}")
        gh("issue", "close", num)
        return "closed"
    return "healthy"


if __name__ == "__main__":
    try:
        print(main(sys.argv[1], sys.argv[2]))
    except Exception as e:                    # noqa: BLE001 - alerting must never break the cycle
        print(f"alert failed: {type(e).__name__}: {e}")
