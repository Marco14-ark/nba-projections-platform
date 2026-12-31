"""Trades, waivers and coach changes of the season -> live/transactions.json (free; one request, at most every 3 h).
  python scripts/transactions_cycle.py [--force]
Source and rules: nba_platform/roster/transactions.py. On any failure the previous file is kept with its own date."""
import gzip, json, os, sys, urllib.request
from datetime import datetime, timezone
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from nba_platform.roster.transactions import parse, resolve, verify  # noqa: E402
D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")
OUT = os.path.join(D, "live", "transactions.json")
PAGE = "List_of_2026%E2%80%9327_NBA_season_transactions"
URL = f"https://en.wikipedia.org/w/api.php?action=parse&page={PAGE}&prop=wikitext%7Crevid&format=json&redirects=1"


def players_from_boxes(path):
    last = {}
    with gzip.open(path, "rt") as f:
        for line in f:
            if not line.strip():
                continue
            b = json.loads(line)["box"]
            for s in ("homeTeam", "awayTeam"):
                for p in b[s]["players"]:
                    k = f"P{p['personId']}"
                    if k not in last or last[k][0] < b["gameTimeUTC"]:
                        last[k] = (b["gameTimeUTC"], f"{p.get('firstName', '')} {p.get('familyName', '')}".strip(), b[s]["teamId"])
    return [{"player_id": k, "name": v[1], "team": v[2]} for k, v in last.items()]


def main():
    now = datetime.now(timezone.utc)
    old = json.load(open(OUT)) if os.path.exists(OUT) else None
    if old:                                     # the list of releases read may have changed since the file was written
        old["events"] = verify(old["events"])
        json.dump(old, open(OUT + ".tmp", "w"), ensure_ascii=False)
        os.replace(OUT + ".tmp", OUT)
    if old and "--force" not in sys.argv and (now - datetime.fromisoformat(old["captured_at"])).total_seconds() < 3 * 3600:
        print(json.dumps({"kept": old["captured_at"], "events": len(old["events"])}))
        return
    req = urllib.request.Request(URL, headers={"User-Agent": "sports-research-bot/1.0", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        j = json.loads(r.read())["parse"]
    parsed = parse(j["wikitext"]["*"])
    if not parsed["trades"]:
        raise SystemExit("transactions page changed format: previous file kept")
    res = resolve(parsed, players_from_boxes(os.path.join(D, "s2627", "nba_2026_27_pbp_box.jsonl.gz")))
    # events already recorded are kept (history), a new reading only adds or completes them
    key = lambda e: (e["kind"], e["player_id"], e["from_team"], e["to_team"])
    seen = {key(e): e.get("first_seen_at") for e in (old or {}).get("events", [])}
    for e in res["events"]:
        e["first_seen_at"] = seen.get(key(e)) or now.isoformat(timespec="seconds")
    out = {"captured_at": now.isoformat(timespec="seconds"), "source": "Wikipedia, List of 2026–27 NBA season transactions (CC BY-SA 4.0)",
           "revision": j.get("revid"), "official_source": False, **res}
    json.dump(out, open(OUT + ".tmp", "w"), ensure_ascii=False)
    os.replace(OUT + ".tmp", OUT)
    print(json.dumps({"events": len(res["events"]), "release_read": sum(e["official"] for e in res["events"]), "cited_only": sum(e["cited"] and not e["official"] for e in res["events"]),
                      "reported_only": sum(e["reported"] for e in res["events"]), "unresolved": len(res["unresolved"])}))


if __name__ == "__main__":
    main()
