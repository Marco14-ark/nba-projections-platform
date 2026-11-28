"""Audit every stored sportsbook quote against the platform's games, snapshots and players (read-only).

Checks, per quote row (latest row per key and every historical row):
  game      the provider event's home/away names re-match to the SAME game (home/away not swapped), start within 15 min
  player    the matched player is in that game's frozen snapshot, on one of its two teams; the provider name's key
            equals the player's name key (exact) or is a documented short-form match (flagged), never ambiguous
  market    canonical market, kind consistent (player markets have a player, game markets do not)
  line      plausible range per market; spreads mirror (home = -away) within one book and capture
  side      over/under (home/away) pairs exist with the SAME line, same book, same capture
  price     valid American odds; the pair's overround in [0, 30%]
  time      captured before tip whenever used pregame; no duplicate (key, capture) rows
  changes   how often lines/prices moved (information)
Writes data/odds/odds_audit.json with counts and identifiers only (no prices: licensed data stays encrypted)."""
import json, os, sqlite3, sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from nba_platform.core.names import name_key_from_full
from nba_platform.odds.markets import GAME_MARKETS, PLAYER_MARKETS
from nba_platform.odds.match import match_event, team_index
from nba_platform.odds.pricing import implied_prob
from nba_platform.sources.teams import TEAMS

D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")
RANGE = {"TOTAL": (150, 300), "TEAM_TOTAL": (70, 170), "SPREAD": (-30, 30), "PTS": (0, 60), "REB": (0, 25), "AST": (0, 20),
         "3PM": (0, 10), "PRA": (0, 80), "PR": (0, 70), "PA": (0, 65), "RA": (0, 35), "FGA": (0, 40), "FGM": (0, 25), "3PA": (0, 20)}


def _dt(s):
    t = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def main():
    odb = os.path.join(D, "odds", "odds.db")
    rep = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "checks": {}, "examples": defaultdict(list)}
    if not os.path.exists(odb):
        rep["state"] = "NO_ODDS_DB"
        json.dump(rep, open(os.path.join(D, "odds", "odds_audit.json"), "w"), indent=1)
        print(json.dumps(rep)); return
    o = sqlite3.connect(f"file:{odb}?mode=ro", uri=True); o.row_factory = sqlite3.Row
    c = sqlite3.connect(f"file:{os.path.join(D, 'live', 'prospective.db')}?mode=ro", uri=True); c.row_factory = sqlite3.Row
    games = {g["game_id"]: dict(g) for g in c.execute("SELECT * FROM games")}
    pkey = {r["player_id"]: r["name_key"] for r in c.execute("SELECT player_id, name_key FROM players")}
    tidx = team_index([{"team_id": t[0], "tricode": t[1], "city": t[2], "name": t[3]} for t in TEAMS])
    rows = [dict(r) for r in o.execute("SELECT * FROM odds_quotes ORDER BY captured_at, rowid")]
    ev = {(r["provider"], r["provider_event_id"]): dict(r) for r in o.execute("SELECT * FROM odds_events")}
    roster_cache = {}

    def roster(gid, before):
        k = (gid, before)
        if k not in roster_cache:
            s = c.execute("SELECT snapshot_id FROM forecast_snapshots WHERE game_id=? AND created_at < ? ORDER BY created_at DESC LIMIT 1",
                          (gid, before)).fetchone()
            roster_cache[k] = {r["player_id"]: r["team_id"] for r in c.execute(
                "SELECT DISTINCT player_id, team_id FROM prop_forecasts WHERE snapshot_id=?", (s[0],))} if s else {}
        return roster_cache[k]

    C = Counter()

    def bad(check, ex):
        C[check + ":fail"] += 1
        if len(rep["examples"][check]) < 8:
            rep["examples"][check].append(ex)

    live = [r for r in rows if r["available"]]
    C["rows_total"], C["rows_offered"] = len(rows), len(live)
    C.update({f"provider:{p}": n for p, n in Counter(r["provider"] for r in live).items()})
    for r in live:
        gid = r["game_id"]
        tag = f"{r['provider']}|{r['provider_event_id']}|{r['market']}|{r['side']}|{r['player_name'] or r['team_side'] or ''}"
        if not gid:
            C["unmatched_game"] += 1
            continue
        g = games.get(gid)
        e = ev.get((r["provider"], r["provider_event_id"]))
        C["game:checked"] += 1
        if not g or not e:
            bad("game", tag + " (missing game/event)")
        else:
            gid2, ms = match_event(e["home_name"], e["away_name"], e["commence_utc"], list(games.values()), tidx)
            if gid2 != gid:
                bad("game", tag + f" re-match {gid2} != {gid}")
            if e["commence_utc"] and abs((_dt(e["commence_utc"]) - _dt(g["tip_utc"])).total_seconds()) > 15 * 60:
                bad("game_time", tag + f" start {e['commence_utc']} vs tip {g['tip_utc']}")
        C["market:checked"] += 1
        if r["market"] not in PLAYER_MARKETS + GAME_MARKETS or (r["kind"] == "PLAYER") != (r["market"] in PLAYER_MARKETS):
            bad("market", tag)
        if r["kind"] == "PLAYER":
            C["player:checked"] += 1
            pid = r["player_id"]
            ro = roster(gid, g["tip_utc"]) if g else {}
            if not pid:
                bad("player_unmatched", tag)
            elif pid not in ro:
                bad("player_not_in_snapshot", tag + f" {pid}")
            elif g and ro[pid] not in (g["home_team_id"], g["away_team_id"]):
                bad("player_team", tag + f" {pid}")
            elif name_key_from_full(r["player_name"] or "") != pkey.get(pid):
                C["player:fuzzy_name"] += 1
                if len(rep["examples"]["player_fuzzy_name"]) < 8:
                    rep["examples"]["player_fuzzy_name"].append(f"{r['player_name']} -> {pkey.get(pid)}")
        lo, hi = RANGE.get(r["market"], (None, None))
        C["line:checked"] += 1
        if r["market"] != "ML":
            if r["line"] is None or (lo is not None and not (lo <= r["line"] <= hi)) or abs(r["line"] * 2 - round(r["line"] * 2)) > 1e-9:
                bad("line", tag + f" line={r['line']}")
        C["price:checked"] += 1
        if r["price"] is None or -100 < r["price"] < 100:
            bad("price", tag)
        if g and _dt(r["captured_at"]) >= _dt(g["tip_utc"]):
            C["captured_after_tip"] += 1           # allowed in history, never used pregame (export/market gate use before=tip)
    # pairs: same provider/book/event/market/player-or-team/capture
    grp = defaultdict(dict)
    for r in live:
        if r["game_id"]:
            grp[(r["provider"], r["book"], r["provider_event_id"], r["market"], r["team_side"] or "", r["player_key"] or "", r["captured_at"])][r["side"]] = r
    for k, sd in grp.items():
        a, b = ("home", "away") if k[3] in ("ML", "SPREAD") else ("over", "under")
        C["pairs:checked"] += 1
        if a not in sd or b not in sd:
            C["pairs:one_sided"] += 1
            continue
        if k[3] == "SPREAD":
            if sd[a]["line"] is None or sd[b]["line"] is None or sd[a]["line"] != -sd[b]["line"]:
                bad("pair_line", f"{k[0]}|{k[2]}|SPREAD not mirrored")
        elif k[3] != "ML" and sd[a]["line"] != sd[b]["line"]:
            bad("pair_line", f"{k[0]}|{k[2]}|{k[3]}|{k[5]} over/under lines differ")
        try:
            ovr = implied_prob(sd[a]["price"]) + implied_prob(sd[b]["price"]) - 1
            if not (0 <= ovr <= 0.30):
                bad("pair_overround", f"{k[0]}|{k[2]}|{k[3]}|{k[5]} overround={ovr:.3f}")
        except (TypeError, ValueError):
            bad("pair_overround", f"{k[0]}|{k[2]}|{k[3]} invalid price")
    KEY = ("provider", "book", "provider_event_id", "kind", "market", "team_side", "player_key", "side")
    dup = Counter(tuple(r[x] for x in KEY) + (r["captured_at"],) for r in rows)
    C["duplicates"] = sum(n - 1 for n in dup.values() if n > 1)
    hist = defaultdict(list)
    for r in rows:
        hist[tuple(r[x] for x in KEY)].append((r["line"], r["price"]))
    C["line_changes"] = sum(sum(1 for i in range(1, len(v)) if v[i][0] != v[i - 1][0]) for v in hist.values())
    C["price_changes"] = sum(sum(1 for i in range(1, len(v)) if v[i][1] != v[i - 1][1] and v[i][0] == v[i - 1][0]) for v in hist.values())
    names = Counter(pkey.values())
    C["ambiguous_name_keys_in_directory"] = sum(1 for n in names.values() if n > 1)
    rep["checks"] = dict(sorted(C.items()))
    fails = {k: v for k, v in C.items() if k.endswith(":fail")}
    rep["state"] = "PASS" if not fails and not C["unmatched_game"] else "ISSUES"
    rep["examples"] = dict(rep["examples"])
    json.dump(rep, open(os.path.join(D, "odds", "odds_audit.json"), "w"), indent=1)
    print(json.dumps(rep, indent=1))


if __name__ == "__main__":
    main()
