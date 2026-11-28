"""Send a browser capture to the cloud cycle (plan B when nba.com blocks the cloud runner).

  python scripts/mac/push_capture.py CAPTURE.json [--no-dispatch]

Writes the capture, gzipped and unchanged, as the only file of a single orphan commit force-pushed to the
`inbox` branch (no history growth), then asks GitHub Actions to run nba-cycle now (needs `gh` logged in).
The cloud cycle uses it only when its own nba.com fetch fails, consumes each capture once, and freezes
snapshots with the real run time (capture time is never back-dated)."""
import gzip
import json
import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import importlib.util  # noqa: E402
_spec = importlib.util.spec_from_file_location("inbox", os.path.join(ROOT, "scripts", "ci", "inbox.py"))
_inbox = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(_inbox)
validate = _inbox.validate

src = sys.argv[1]
c = json.load(open(src))
bad = validate(c)
if bad:
    sys.exit("invalid capture: " + "; ".join(bad))
name = "capture_" + c["captured_at"][:19].replace(":", "").replace("-", "") + ".json.gz"
gz = gzip.compress(open(src, "rb").read(), compresslevel=9, mtime=0)


def git(*a, inp=None):
    r = subprocess.run(["git", "-C", ROOT, *a], input=inp, capture_output=True, check=True)
    return r.stdout.decode().strip()


blob = git("hash-object", "-w", "--stdin", inp=gz)
tree = git("mktree", inp=f"100644 blob {blob}\t{name}\n".encode())
env_msg = f"inbox: browser capture {c['captured_at']}"
commit = git("-c", "user.name=nba-capture", "-c", "user.email=nba-capture@users.noreply.github.com",
             "commit-tree", tree, "-m", env_msg)
git("push", "-f", "origin", f"{commit}:refs/heads/inbox")
print(json.dumps({"pushed": name, "bytes_gz": len(gz), "commit": commit[:7], "captured_at": c["captured_at"],
                  "finals": len(c["finals"]), "pregame": len(c["pregame_box"])}))
gh = shutil.which("gh") or os.path.expanduser("~/.local/bin/gh")
if "--no-dispatch" not in sys.argv and os.path.exists(gh):
    r = subprocess.run([gh, "workflow", "run", "nba-cycle.yml", "--ref", "main"], cwd=ROOT, capture_output=True, text=True)
    print("nba-cycle dispatched" if r.returncode == 0 else "dispatch failed: " + r.stderr.strip()[:200])
