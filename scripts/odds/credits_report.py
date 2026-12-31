"""The Odds API credit ledger (aggregates only, publishable): data/odds/credits.json.

- consumed: sum of the REAL per-call cost the provider reported (x-requests-last) for this calendar month, by query type
  (game_lines, props, scores; the /events list is free). Calls whose cost header was missing are counted with the
  documented estimate and flagged.
- provider_reported: the newest x-requests-used / x-requests-remaining headers (the provider's own count, which may
  include usage outside this platform).
- reservations: credits kept for the nightly results call (2 per remaining game day) and what is left for pregame odds."""
import calendar, json, os, sqlite3, sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from nba_platform.odds.budget import month_pool, results_reserve
from nba_platform.odds.providers import TheOddsAPI

D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")


def report(D=D, now=None):
    now = now or datetime.now(timezone.utc)
    month = now.strftime("%Y-%m")
    out = {"generated_at": now.isoformat(timespec="seconds"), "provider": "the_odds_api", "month": month,
           "monthly_limit": TheOddsAPI.monthly_limit}
    op = os.path.join(D, "odds", "odds.db")
    by_type, n_calls, est_calls, days = defaultdict(int), defaultdict(int), 0, defaultdict(int)
    newest = None
    if os.path.exists(op):
        c = sqlite3.connect(f"file:{op}?mode=ro", uri=True)
        for endpoint, at, cost, headers in c.execute("""SELECT endpoint, requested_at, cost_units, headers FROM odds_fetches
                                                       WHERE provider='the_odds_api' AND synthetic=0 ORDER BY requested_at"""):
            h = json.loads(headers or "{}") if headers else {}
            if h.get("x-requests-remaining") is not None:
                newest = (at, h.get("x-requests-used"), h.get("x-requests-remaining"))
            if not at.startswith(month):
                continue
            days[at[:10]] += cost or 0
            calls = h.get("calls")
            if calls:
                for x in calls:
                    by_type[x["type"]] += x.get("cost") or 0
                    n_calls[x["type"]] += 1
                    est_calls += 0 if x.get("cost_reported") else 1
            else:                                   # fetches recorded before the per-call ledger existed
                t = "scores" if endpoint == "v4/scores" else "odds (game lines + props, before V21 split)"
                by_type[t] += cost or 0
                n_calls[t] += 1
        c.close()
    used = sum(by_type.values())
    out["consumed"] = {"total": used, "by_type": dict(by_type), "calls": dict(n_calls), "calls_with_estimated_cost": est_calls,
                       "by_day": dict(sorted(days.items()))}
    if newest:
        out["provider_reported"] = {"at": newest[0], "used": _int(newest[1]), "remaining": _int(newest[2])}
    gd = 0
    pp = os.path.join(D, "live", "prospective.db")
    if os.path.exists(pp):
        c = sqlite3.connect(f"file:{pp}?mode=ro", uri=True)
        d0 = (now - timedelta(hours=5)).date().isoformat()
        gd = c.execute("SELECT COUNT(DISTINCT game_date_et) FROM games WHERE game_date_et >= ? AND substr(game_date_et,1,7)=?",
                       (d0, d0[:7])).fetchone()[0]
        c.close()
    left_days = calendar.monthrange(now.year, now.month)[1] - now.day + 1
    rem = _int(newest[2]) if newest and newest[0].startswith(month) else None
    rr = results_reserve(gd)
    out["reservations"] = {**{k: v for k, v in month_pool(TheOddsAPI.monthly_limit, used, rem, rr, left_days).items() if k == "margin"}, "game_days_left": gd, "results_reserve": rr,
                           "pregame_odds_available": month_pool(TheOddsAPI.monthly_limit, used, rem, rr, left_days)["pool"],
                           "days_left_in_month": left_days}
    return out


def _int(x):
    try:
        return int(float(x))
    except (TypeError, ValueError):
        return None


if __name__ == "__main__":
    r = report()
    os.makedirs(os.path.join(D, "odds"), exist_ok=True)
    json.dump(r, open(os.path.join(D, "odds", "credits.json"), "w"), indent=1)
    print(json.dumps(r, indent=1))
