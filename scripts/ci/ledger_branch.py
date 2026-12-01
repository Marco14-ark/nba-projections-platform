"""Permanent copy of the settlement ledger in the append-only `ledger` git branch (never force-pushed).

  python scripts/ci/ledger_branch.py sync LEDGER_CHECKOUT RUN_ID

Two-way and idempotent, keyed by (settlement_id, revision):
  * rows in the branch but missing from the state DB (state lost / restored from an older backup) are re-inserted;
  * rows in the state DB but not yet in the branch are written to ONE new file entries/<YYYY-MM-DD>/<run_id>.jsonl.gz.enc
    (existing files are never modified). Files are AES-256 encrypted with ODDS_STATE_KEY: rows contain licensed prices.
Prints a JSON summary; the workflow commits and pushes the new file (plain push; the cycle's concurrency group
serialises writers)."""
import glob, gzip, json, os, subprocess, sys, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from nba_platform.results.ledger import COLS, open_ledger

D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")


def _ssl(args, src, dst):
    subprocess.run(["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-iter", "200000", "-salt", *args,
                    "-pass", "env:ODDS_STATE_KEY", "-in", src, "-out", dst], check=True)


def read_branch(root):
    rows = []
    for f in sorted(glob.glob(os.path.join(root, "entries", "*", "*.jsonl.gz.enc"))):
        with tempfile.NamedTemporaryFile(suffix=".gz") as t:
            _ssl(["-d"], f, t.name)
            with gzip.open(t.name, "rt") as g:
                rows += [json.loads(l) for l in g if l.strip()]
    return rows


def sync(root, run_id, D=D):
    if not os.environ.get("ODDS_STATE_KEY", "").strip():
        return {"state": "NO_STATE_KEY"}
    os.makedirs(os.path.join(root, "entries"), exist_ok=True)
    branch = read_branch(root)
    have_b = {(r["settlement_id"], r["revision"]) for r in branch}
    L = open_ledger(D)
    have_s = {(r[0], r[1]) for r in L.execute("SELECT settlement_id, revision FROM ledger")}
    restore = [r for r in branch if (r["settlement_id"], r["revision"]) not in have_s]
    with L:
        L.executemany(f"INSERT OR IGNORE INTO ledger ({','.join(COLS)}) VALUES ({','.join('?' * len(COLS))})",
                      [tuple(r.get(k) for k in COLS) for r in restore])
    new = [dict(r) for r in L.execute("SELECT * FROM ledger ORDER BY settled_at, settlement_id, revision")
           if (r["settlement_id"], r["revision"]) not in have_b]
    out = {"state": "OK", "branch_rows": len(branch), "restored_into_state": len(restore), "exported": len(new), "file": None}
    if new:
        day = new[-1]["settled_at"][:10]
        os.makedirs(os.path.join(root, "entries", day), exist_ok=True)
        dst = os.path.join(root, "entries", day, f"{run_id}.jsonl.gz.enc")
        if os.path.exists(dst):
            raise SystemExit(f"refusing to overwrite {dst}")
        with tempfile.NamedTemporaryFile(suffix=".gz") as t:
            with gzip.open(t.name, "wt") as g:
                for r in new:
                    g.write(json.dumps(r, sort_keys=True) + "\n")
            _ssl([], t.name, dst)
        out["file"] = os.path.relpath(dst, root)
    out["total_rows"] = L.execute("SELECT COUNT(*) FROM ledger").fetchone()[0]
    L.close()
    with open(os.path.join(root, "README.md"), "w") as f:
        f.write("# Settlement ledger (append-only)\n\nEncrypted settlement records (licensed prices). One file per cloud run, "
                "never modified. Restored automatically into the state DB by scripts/ci/ledger_branch.py.\n")
    return out


if __name__ == "__main__":
    if len(sys.argv) != 4 or sys.argv[1] != "sync":
        raise SystemExit(__doc__)
    print(json.dumps(sync(sys.argv[2], sys.argv[3])))
