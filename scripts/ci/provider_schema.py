"""Print the STRUCTURE of one Highlightly match + box-score response (key paths, types, stat names, value shapes).
No values are printed: digits become 9 and letters become a/A, so the public CI log shows formats, not data.
Uses at most 2 requests of the free daily quota."""
import json, os, re, sys
from collections import OrderedDict
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
import requests

KEY = os.environ.get("HIGHLIGHTLY_API_KEY", "").strip()
DATE = sys.argv[1] if len(sys.argv) > 1 else "2026-11-26"
H = {"x-rapidapi-key": KEY}


def shape(v):
    if isinstance(v, bool) or v is None:
        return type(v).__name__
    if isinstance(v, (int, float)):
        return f"{type(v).__name__}:" + re.sub(r"\d", "9", str(v))
    s = str(v)
    return "str:" + re.sub(r"[a-z]", "a", re.sub(r"[A-Z]", "A", re.sub(r"\d", "9", s)))[:40]


def walk(o, path, out, depth=0):
    if depth > 7:
        return
    if isinstance(o, dict):
        for k, v in o.items():
            walk(v, f"{path}.{k}", out, depth + 1)
    elif isinstance(o, list):
        out.setdefault(path + "[]", f"list(len={len(o)})")
        for x in o[:2]:
            walk(x, path + "[]", out, depth + 1)
    else:
        out.setdefault(path, shape(o))


r = requests.get("https://nba.highlightly.net/matches", headers=H, params={"league": "NBA", "date": DATE, "limit": 5}, timeout=30)
print("matches HTTP", r.status_code)
body = r.json()
paths = OrderedDict(); walk(body, "$", paths)
for k, v in paths.items():
    if not k.startswith("$.data[].homeTeam.logo"):
        print(" ", k, v)
data = body.get("data") if isinstance(body, dict) else body
mid = data[0]["id"] if data else None
if mid:
    r = requests.get(f"https://nba.highlightly.net/box-score/{mid}", headers=H, timeout=30)
    print("box HTTP", r.status_code)
    b = r.json()
    paths = OrderedDict(); walk(b, "$", paths)
    for k, v in paths.items():
        print(" ", k, v)
    # every distinct statistic name with the shape of its value (no values)
    names = OrderedDict()
    def stats(o):
        if isinstance(o, dict):
            if "name" in o and "value" in o and len(o) <= 4:
                names.setdefault(str(o["name"]), shape(o["value"]))
            for v in o.values():
                stats(v)
        elif isinstance(o, list):
            for x in o:
                stats(x)
    stats(b)
    print("stat names:")
    for k, v in names.items():
        print("  ", k, "->", v)
