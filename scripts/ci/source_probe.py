"""Which candidate data sources really answer from a GitHub-hosted runner (V27). Prints HTTP status and SHAPE only
(no data is stored). One request per source; Highlightly uses 2 of its daily quota (match list + one lineup).
ESPN is not probed: its terms do not grant automated access to its undocumented API."""
import json, os, sys
from datetime import datetime, timedelta, timezone
import requests

UA = {"User-Agent": "nba-projections-platform source probe (+https://github.com/Marco14-ark/nba-projections-platform)"}
out = {}


def probe(name, url, headers=None, params=None, note=""):
    try:
        r = requests.get(url, headers={**UA, **(headers or {})}, params=params, timeout=20)
        body = r.text[:200].replace("\n", " ")
        out[name] = {"http": r.status_code, "bytes": len(r.content), "note": note,
                     "shape": (list(r.json().keys())[:8] if r.headers.get("content-type", "").startswith("application/json") and isinstance(r.json(), dict) else body[:80])}
    except Exception as e:  # noqa: BLE001
        out[name] = {"http": None, "error": type(e).__name__, "note": note}


probe("cdn.nba.com scoreboard (official)", "https://cdn.nba.com/static/json/liveData/scoreboard/todaysScoreboard_00.json", note="official live data")
probe("stats.nba.com boxscore (official)", "https://stats.nba.com/stats/scoreboardv2", params={"GameDate": "11/30/2026", "LeagueID": "00", "DayOffset": 0},
      headers={"Referer": "https://www.nba.com/"}, note="official stats API")
probe("balldontlie v1 games (no key)", "https://api.balldontlie.io/v1/games", note="free tier needs a key; box stats are a paid tier")
probe("API-Sports NBA status (no key)", "https://v2.nba.api-sports.io/status", note="free plan 100/day needs an account key")
key = os.environ.get("HIGHLIGHTLY_API_KEY", "").strip()
if key:
    H = {"x-rapidapi-key": key}
    d = (datetime.now(timezone.utc) - timedelta(hours=5)).date().isoformat()
    r = requests.get("https://nba.highlightly.net/matches", headers=H, params={"league": "NBA", "date": d, "timezone": "America/New_York", "limit": 20}, timeout=20)
    ms = (r.json().get("data") if r.status_code == 200 else None) or []
    out["Highlightly /matches"] = {"http": r.status_code, "matches": len(ms)}
    upcoming = [m for m in ms if str(((m.get("state") or {}).get("description") or "")).lower() in ("not started", "scheduled", "")]
    if upcoming:
        m = upcoming[0]
        r2 = requests.get(f"https://nba.highlightly.net/lineups/{m['id']}", headers=H, timeout=20)
        b = r2.json() if r2.status_code == 200 else {}
        b = b.get("data", b) if isinstance(b, dict) else {}
        if isinstance(b, list):
            b = b[0] if b else {}
        st = {s: sum(1 for e in ((b.get(s) or {}).get("lineup") or []) if e.get("isStarter") is True) for s in ("home", "away")}
        n = {s: len((b.get(s) or {}).get("lineup") or []) for s in ("home", "away")}
        out["Highlightly /lineups (pregame, now)"] = {"http": r2.status_code, "match_start": m.get("date"), "players_listed": n, "isStarter_true": st,
                                                      "probed_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
print(json.dumps(out, indent=1))
