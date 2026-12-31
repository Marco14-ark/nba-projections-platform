"""exit 0 when every pre-registered verdict in the given JSON is final (nothing left to recompute), 1 otherwise.
  python scripts/ci/concluded.py REPORT.json || python scripts/eval/<compare>.py REPORT.json
A concluded test keeps its published result: it is never re-run on more games, nor overwritten because its shadow stopped."""
import json, sys

FINAL = {"MEETS_CRITERIA", "DOES_NOT_MEET_CRITERIA", "PASS", "FAIL", "NOT_PASS"}


def verdicts(x):
    out = []
    if isinstance(x, dict):
        for k, v in x.items():
            if k in ("status", "verdict") and isinstance(v, (str, dict)):
                out += [v] if isinstance(v, str) else [z for z in v.values() if isinstance(z, str)]
            else:
                out += verdicts(v)
    return out


def concluded(path) -> bool:
    try:
        d = json.load(open(path))
    except (OSError, ValueError):
        return False
    v = [x for x in verdicts(d) if x in FINAL or x == "PENDING"]
    return bool(v) and all(x in FINAL for x in v)


if __name__ == "__main__":
    ok = all(concluded(p) for p in sys.argv[1:])
    print("concluded" if ok else "open", *sys.argv[1:])
    sys.exit(0 if ok else 1)
