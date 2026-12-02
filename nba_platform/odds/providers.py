"""Odds providers. Each provider turns a real API response into normalised Quotes.

Keys come ONLY from environment variables (GitHub repository secrets). Without a key a provider
reports NO_KEY and nothing is fetched. Nothing here fabricates prices: a quote is produced only from
a price present in the provider's response."""
from __future__ import annotations
import hashlib
import json
import os
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone

from .markets import SGO_PLAYER_STATS, TOA_GAME_MARKETS, TOA_PLAYER_MARKETS
from .model import Quote


def _num(x):
    if x is None or x == "":
        return None
    try:
        return float(str(x).replace("+", ""))
    except ValueError:
        return None


def _price(x):
    v = _num(x)
    if v is None or (-100 < v < 100):
        return None
    return int(round(v))


@dataclass
class FetchResult:
    provider: str
    endpoint: str
    requested_at: str
    http_status: int = 0
    ok: bool = False
    error: str | None = None
    cost_units: int = 0
    n_events: int = 0
    quotes: list = field(default_factory=list)
    raw_sha256: str | None = None
    headers: dict = field(default_factory=dict)
    events: list = field(default_factory=list)    # [(provider_event_id, home, away, commence)]
    markets_checked: list = field(default_factory=list)   # [(provider_event_id, canonical market)] requested


class Provider:
    name = "base"
    env_key = ""
    unit = "requests"
    monthly_limit = 0
    window_days = None        # None = calendar month quota; N = rolling N-day quota

    def __init__(self, key: str | None = None, session=None):
        self.key = key if key is not None else os.environ.get(self.env_key, "").strip()
        self.session = session

    @property
    def configured(self) -> bool:
        return bool(self.key)

    def _get(self, url, params=None, headers=None, timeout=30):
        import requests
        s = self.session or requests
        return s.get(url, params=params or {}, headers=headers or {}, timeout=timeout)


class SportsGameOdds(Provider):
    """https://api.sportsgameodds.com/v2/events — billed per event object returned."""
    name = "sportsgameodds"
    env_key = "SGO_API_KEY"
    unit = "objects"
    monthly_limit = 2500            # free Amateur plan: 2.5k objects per rolling 30 days (verified 2026-11-28)
    window_days = 30
    rate_per_min = 10
    BASE = "https://api.sportsgameodds.com/v2/events"

    def fetch(self, starts_after: str, starts_before: str, max_pages: int = 5) -> FetchResult:
        now = datetime.now(timezone.utc).isoformat()
        res = FetchResult(self.name, "v2/events", now)
        if not self.configured:
            res.error = "NO_KEY"
            return res
        params = {"leagueID": "NBA", "oddsAvailable": "true", "startsAfter": starts_after,
                  "startsBefore": starts_before, "limit": 50}
        events, h = [], hashlib.sha256()
        for _ in range(max_pages):
            try:
                r = self._get(self.BASE, params, {"x-api-key": self.key})
            except Exception as e:                      # network failure: never raise into the cycle
                res.error = f"NETWORK:{type(e).__name__}"
                return res
            res.http_status = r.status_code
            if r.status_code != 200:
                res.error = f"HTTP_{r.status_code}"
                return res
            body = r.json()
            h.update(r.content)
            evs = body.get("data") or []
            events += evs
            res.cost_units += len(evs)
            cur = body.get("nextCursor")
            if not cur or not evs:
                break
            params["cursor"] = cur
        res.raw_sha256 = h.hexdigest()
        res.ok = True
        res.n_events = len(events)
        for ev in events:
            res.quotes += self.parse_event(ev, now)
            t = ev.get("teams") or {}
            res.events.append((ev.get("eventID"), _team_name(t.get("home")), _team_name(t.get("away")),
                               (ev.get("status") or {}).get("startsAt")))
        return res

    @staticmethod
    def parse_event(ev: dict, captured_at: str = "") -> list[Quote]:
        out = []
        eid = str(ev.get("eventID"))
        teams = ev.get("teams") or {}
        home, away = _team_name(teams.get("home")), _team_name(teams.get("away"))
        start = (ev.get("status") or {}).get("startsAt") or ""
        players = ev.get("players") or {}
        for odd_id, o in (ev.get("odds") or {}).items():
            stat, ent, period, bt, side = (o.get("statID"), o.get("statEntityID"), o.get("periodID"),
                                           o.get("betTypeID"), o.get("sideID"))
            if period != "game" or None in (stat, ent, bt, side):
                continue
            kind = market = team_side = pname = pid = None
            if ent in ("home", "away", "all") and stat == "points":
                kind = "GAME"
                if bt == "ml" and side in ("home", "away"):
                    market = "ML"
                elif bt == "sp" and side in ("home", "away"):
                    market = "SPREAD"
                elif bt == "ou" and side in ("over", "under"):
                    market = "TOTAL" if ent == "all" else "TEAM_TOTAL"
                    team_side = None if ent == "all" else ent
            elif ent not in ("home", "away", "all") and stat in SGO_PLAYER_STATS and bt == "ou" \
                    and side in ("over", "under"):
                kind, market, pid = "PLAYER", SGO_PLAYER_STATS[stat], ent
                pl = players.get(ent) or {}
                pname = pl.get("name") or " ".join(x for x in (pl.get("firstName"), pl.get("lastName")) if x) or None
            if market is None:
                continue
            for book, b in (o.get("byBookmaker") or {}).items():
                price = _price(b.get("odds"))
                if price is None:
                    continue
                line = None
                if market == "SPREAD":
                    line = _num(b.get("spread"))
                elif market != "ML":
                    line = _num(b.get("overUnder"))
                if market != "ML" and line is None:
                    continue
                out.append(Quote(SportsGameOdds.name, book, eid, home, away, start, kind, market, side, price, line,
                                 team_side, pname, pid, b.get("lastUpdatedAt"), bool(b.get("available", True))))
        return out


def _team_name(t):
    if not t:
        return ""
    n = t.get("names") or {}
    return n.get("long") or t.get("teamID") or ""


class TheOddsAPI(Provider):
    """https://api.the-odds-api.com/v4 — billed in credits = markets x regions per call."""
    name = "the_odds_api"
    env_key = "ODDS_API_KEY"
    unit = "credits"
    monthly_limit = 500              # free Starter plan: 500 credits / month (verified 2026-11-28)
    BASE = "https://api.the-odds-api.com/v4/sports/basketball_nba"
    GAME_MARKETS = ("h2h", "spreads", "totals")

    def list_events(self, starts_after: str, starts_before: str) -> tuple[list, str | None]:
        """Free endpoint (does not count against the quota): [(id, home, away, commence)]."""
        if not self.configured:
            return [], "NO_KEY"
        try:
            r = self._get(f"{self.BASE}/events", {"apiKey": self.key, "dateFormat": "iso",
                                                  "commenceTimeFrom": starts_after[:19] + "Z", "commenceTimeTo": starts_before[:19] + "Z"})
        except Exception as e:                      # noqa: BLE001
            return [], f"NETWORK:{type(e).__name__}"
        if r.status_code != 200:
            return [], f"HTTP_{r.status_code}"
        return [(str(e.get("id")), e.get("home_team"), e.get("away_team"), e.get("commence_time")) for e in r.json()], None

    SCORES_COST = 2                  # /scores with daysFrom: 2 credits per call (documented usage quota cost)

    def scores(self, days_from: int = 3) -> tuple[FetchResult, list]:
        """Final scores of games completed in the last `days_from` days (1-3). -> (FetchResult, events).
        Team totals only (no player stats). Each event: {id, home_team, away_team, commence_time, completed, scores}."""
        now = datetime.now(timezone.utc).isoformat()
        res = FetchResult(self.name, "v4/scores", now)
        if not self.configured:
            res.error = "NO_KEY"
            return res, []
        try:
            r = self._get(f"{self.BASE}/scores", {"apiKey": self.key, "daysFrom": int(days_from), "dateFormat": "iso"})
        except Exception as e:                      # noqa: BLE001
            res.error = f"NETWORK:{type(e).__name__}"
            return res, []
        res.http_status = r.status_code
        res.headers = {k.lower(): v for k, v in r.headers.items() if k.lower().startswith("x-requests")}
        last = r.headers.get("x-requests-last")
        res.cost_units = int(last) if last and str(last).isdigit() else (self.SCORES_COST if r.status_code == 200 else 0)
        res.headers["calls"] = [{"type": "scores", "http": r.status_code, "cost": res.cost_units,
                                 "cost_reported": bool(last and str(last).isdigit())}]
        if r.status_code != 200:
            res.error = f"HTTP_{r.status_code}"
            return res, []
        import hashlib
        res.raw_sha256 = hashlib.sha256(r.content).hexdigest()
        evs = r.json() or []
        res.ok, res.n_events = True, len(evs)
        res.events = [(str(e.get("id")), e.get("home_team"), e.get("away_team"), e.get("commence_time")) for e in evs]
        return res, evs

    def fetch(self, starts_after: str, starts_before: str, prop_event_ids=(), prop_markets=(), game_lines: bool = True) -> FetchResult:
        now = datetime.now(timezone.utc).isoformat()
        res = FetchResult(self.name, "v4/odds", now)
        if not self.configured:
            res.error = "NO_KEY"
            return res
        base = {"apiKey": self.key, "regions": "us", "oddsFormat": "american", "dateFormat": "iso",
                "commenceTimeFrom": starts_after[:19] + "Z", "commenceTimeTo": starts_before[:19] + "Z"}
        h = hashlib.sha256()
        calls = [(f"{self.BASE}/odds", {**base, "markets": ",".join(self.GAME_MARKETS)}, len(self.GAME_MARKETS))] if game_lines else []
        ev_base = {k: v for k, v in base.items() if not k.startswith("commenceTime")}
        for eid in prop_event_ids:
            mks = prop_markets.get(eid, []) if isinstance(prop_markets, dict) else list(prop_markets)   # V32: per-event market list
            if not mks:
                continue
            calls.append((f"{self.BASE}/events/{eid}/odds", {**ev_base, "markets": ",".join(mks)}, len(mks)))
            res.markets_checked += [(str(eid), TOA_PLAYER_MARKETS[m]) for m in mks if m in TOA_PLAYER_MARKETS]
        for url, params, est in calls:
            try:
                r = self._get(url, params)
            except Exception as e:
                res.error = f"NETWORK:{type(e).__name__}"
                break
            res.http_status = r.status_code
            calls_log = (res.headers or {}).get("calls", [])
            res.headers = {k: r.headers.get(k) for k in ("x-requests-remaining", "x-requests-used", "x-requests-last")}
            last = r.headers.get("x-requests-last")
            cost = int(last) if last and str(last).isdigit() else (est if r.status_code == 200 else 0)
            # per-call ledger: the real cost the provider reported, by query type (never assumed constant)
            res.headers["calls"] = calls_log + [{"type": "props" if "/events/" in url else "game_lines", "http": r.status_code,
                                                 "cost": cost, "cost_reported": bool(last and str(last).isdigit()),
                                                 **({"event": url.split("/events/")[1].split("/")[0], "markets": params.get("markets")}
                                                    if "/events/" in url else {})}]
            if r.status_code != 200:
                res.error = f"HTTP_{r.status_code}"
                res.cost_units += cost
                break
            res.cost_units += cost
            h.update(r.content)
            body = r.json()
            for ev in body if isinstance(body, list) else [body]:
                res.quotes += self.parse_event(ev)
                if url.endswith("/odds") and "/events/" not in url:
                    res.markets_checked += [(str(ev.get("id")), TOA_GAME_MARKETS[m]) for m in self.GAME_MARKETS]
                res.events.append((ev.get("id"), ev.get("home_team"), ev.get("away_team"), ev.get("commence_time")))
            time.sleep(0.2)
        res.raw_sha256 = h.hexdigest()
        res.ok = res.error is None
        res.n_events = len({e[0] for e in res.events})
        return res

    @staticmethod
    def parse_event(ev: dict) -> list[Quote]:
        out = []
        eid, home, away, start = str(ev.get("id")), ev.get("home_team") or "", ev.get("away_team") or "", ev.get("commence_time") or ""
        for bk in ev.get("bookmakers") or []:
            book = bk.get("key")
            for mk in bk.get("markets") or []:
                key = mk.get("key")
                upd = mk.get("last_update") or bk.get("last_update")
                for oc in mk.get("outcomes") or []:
                    price = _price(oc.get("price"))
                    if price is None:
                        continue
                    name, desc, pt = oc.get("name"), oc.get("description"), _num(oc.get("point"))
                    if key in TOA_GAME_MARKETS:
                        market = TOA_GAME_MARKETS[key]
                        if market in ("ML", "SPREAD"):
                            side = "home" if name == home else "away" if name == away else None
                            if side is None or (market == "SPREAD" and pt is None):
                                continue
                            out.append(Quote(TheOddsAPI.name, book, eid, home, away, start, "GAME", market, side, price,
                                             pt if market == "SPREAD" else None, None, None, None, upd))
                        else:
                            side = (name or "").lower()
                            if side not in ("over", "under") or pt is None:
                                continue
                            ts = None
                            if market == "TEAM_TOTAL":
                                ts = "home" if desc == home else "away" if desc == away else None
                                if ts is None:
                                    continue
                            out.append(Quote(TheOddsAPI.name, book, eid, home, away, start, "GAME", market, side, price,
                                             pt, ts, None, None, upd))
                    elif key in TOA_PLAYER_MARKETS:
                        side = (name or "").lower()
                        if side not in ("over", "under") or pt is None or not desc:
                            continue
                        q = Quote(TheOddsAPI.name, book, eid, home, away, start, "PLAYER", TOA_PLAYER_MARKETS[key], side,
                                  price, pt, None, desc, None, upd)
                        if key == "player_field_goals":
                            q.notes.append("FGM_ASSUMED_FROM_player_field_goals")
                        out.append(q)
        return out


class Bovada(Provider):
    """Public sportsbook JSON (no key). Bovada's terms (9.3) forbid including its content in other websites without
    written consent: used at the owner's explicit choice as a secondary source / book comparison, at low frequency,
    with an honest User-Agent, never retried when refused. Main lines only (alternates would collide per side)."""
    name = "bovada"
    env_key = ""
    unit = "requests"
    monthly_limit = 0
    free_feed = True
    COUPON = "https://www.bovada.lv/services/sports/event/coupon/events/A/description/basketball/nba"
    EVENT = "https://www.bovada.lv/services/sports/event/v2/events/A/description"
    UA = {"User-Agent": "nba-projections-platform/1.0 (+https://github.com/Marco14-ark/nba-projections-platform)",
          "Accept": "application/json"}
    PLAYER_MARKETS = {"Total Points": "PTS", "Total Rebounds": "REB", "Total Assists": "AST", "Total Made 3 Points Shots": "3PM",
                      "Total Points and Rebounds": "PR", "Total Points and Assists": "PA", "Total Rebounds and Assists": "RA",
                      "Total Points, Rebounds and Assists": "PRA"}

    # DISABLED (V15): the owner's rule is "only authorized sources"; Bovada's terms 9.3 forbid including its content
    # in other websites without written consent. Re-enable only with that consent: BOVADA_ENABLED=1.
    @property
    def configured(self) -> bool:
        return os.environ.get("BOVADA_ENABLED", "") == "1"

    def fetch(self, starts_after: str, starts_before: str, max_events: int = 15, pause_s: float = 1.0) -> FetchResult:
        now = datetime.now(timezone.utc).isoformat()
        res = FetchResult(self.name, "coupon+events", now)
        h = hashlib.sha256()
        try:
            r = self._get(self.COUPON, {"marketFilterId": "def", "lang": "en"}, self.UA)
        except Exception as e:                      # noqa: BLE001
            res.error = f"NETWORK:{type(e).__name__}"
            return res
        res.http_status = r.status_code
        res.cost_units += 1
        if r.status_code != 200:
            res.error = f"HTTP_{r.status_code}"
            return res
        lo, hi = datetime.fromisoformat(starts_after), datetime.fromisoformat(starts_before)
        evs, listed = [], []
        for grp in r.json() or []:
            listed += [datetime.fromtimestamp(e.get("startTime", 0) / 1000, tz=timezone.utc).isoformat()[:16] for e in grp.get("events") or []]
            for ev in grp.get("events") or []:
                t = datetime.fromtimestamp(ev.get("startTime", 0) / 1000, tz=timezone.utc)
                if lo <= t <= hi and not ev.get("live"):
                    evs.append(ev)
        res.headers = {"listed": len(listed), "listed_starts": sorted(set(listed))[:12], "window": [starts_after[:16], starts_before[:16]]}
        for ev in evs[:max_events]:
            time.sleep(pause_s)
            try:
                rr = self._get(self.EVENT + ev["link"], {"lang": "en"}, self.UA)
            except Exception as e:                  # noqa: BLE001
                res.error = f"NETWORK:{type(e).__name__}"
                break
            res.cost_units += 1
            if rr.status_code != 200:
                res.error = f"HTTP_{rr.status_code}"
                res.http_status = rr.status_code
                break
            h.update(rr.content)
            body = rr.json() or []
            full = next((e for g in body for e in (g.get("events") or [])), None)
            if not full:
                continue
            qs = self.parse_event(full)
            res.quotes += qs
            home, away = _bov_teams(full)
            start = datetime.fromtimestamp(full.get("startTime", 0) / 1000, tz=timezone.utc).isoformat()
            res.events.append((str(full.get("id")), home, away, start))
            res.markets_checked += [(str(full.get("id")), m) for m in ("ML", "SPREAD", "TOTAL", "TEAM_TOTAL", *self.PLAYER_MARKETS.values())]
        res.raw_sha256 = h.hexdigest()
        res.ok = res.error is None
        res.n_events = len(res.events)
        return res

    @staticmethod
    def parse_event(ev: dict) -> list[Quote]:
        out = []
        eid = str(ev.get("id"))
        home, away = _bov_teams(ev)
        comp = {c.get("id"): ("home" if c.get("home") else "away") for c in ev.get("competitors") or []}
        names = {c.get("name"): ("home" if c.get("home") else "away") for c in ev.get("competitors") or []}
        start = datetime.fromtimestamp(ev.get("startTime", 0) / 1000, tz=timezone.utc).isoformat()
        for g in ev.get("displayGroups") or []:
            gname = g.get("description")
            for m in g.get("markets") or []:
                if (m.get("period") or {}).get("description") != "Game" or m.get("status") != "O":
                    continue
                desc = m.get("description") or ""
                ocs = [o for o in m.get("outcomes") or [] if o.get("status") == "O"]

                def px(o):
                    a = str((o.get("price") or {}).get("american") or "")
                    return 100 if a.upper() == "EVEN" else _price(a)

                def add(kind, market, side, price, line=None, ts=None, pname=None):
                    if price is not None:
                        out.append(Quote(Bovada.name, "bovada", eid, home, away, start, kind, market, side, price, line, ts, pname))
                if gname == "Game Lines" and desc in ("Moneyline", "Point Spread", "Total"):
                    for o in ocs:
                        side = {"H": "home", "A": "away"}.get(o.get("type"))
                        hc = _num((o.get("price") or {}).get("handicap"))
                        if desc == "Moneyline" and side:
                            add("GAME", "ML", side, px(o))
                        elif desc == "Point Spread" and side and hc is not None:
                            add("GAME", "SPREAD", side, px(o), hc)
                        elif desc == "Total" and o.get("type") in ("O", "U") and hc is not None:
                            add("GAME", "TOTAL", "over" if o["type"] == "O" else "under", px(o), hc)
                elif desc.startswith("Total Points - ") and "(" not in desc and desc[len("Total Points - "):] in names:
                    ts = names[desc[len("Total Points - "):]]
                    for o in ocs:
                        hc = _num((o.get("price") or {}).get("handicap"))
                        if o.get("type") in ("O", "U") and hc is not None:
                            add("GAME", "TEAM_TOTAL", "over" if o["type"] == "O" else "under", px(o), hc, ts)
                elif " - " in desc and desc.endswith(")") and m.get("key") == "2W-OU":
                    mname, rest = desc.split(" - ", 1)
                    mk = Bovada.PLAYER_MARKETS.get(mname)
                    pname = rest.rsplit(" (", 1)[0].strip()
                    if not mk or not pname:
                        continue
                    for o in ocs:
                        hc = _num((o.get("price") or {}).get("handicap"))
                        if o.get("type") in ("O", "U") and hc is not None:
                            add("PLAYER", mk, "over" if o["type"] == "O" else "under", px(o), hc, None, pname)
        return _main_lines(out)


def _main_lines(qs: list) -> list:
    """Bovada lists alternate player lines; keep, per player and market, only the two-sided line whose Over/Under
    prices are closest to each other (the book's main line). Both sides always come from that same line."""
    from .pricing import implied_prob
    keep, groups = [], {}
    for q in qs:
        if q.kind != "PLAYER":
            keep.append(q)
            continue
        groups.setdefault((q.player_name, q.market), {}).setdefault(q.line, {})[q.side] = q
    for lines in groups.values():
        two = {ln: d for ln, d in lines.items() if "over" in d and "under" in d}
        if not two:
            continue
        ln = min(two, key=lambda x: (abs(implied_prob(two[x]["over"].price) - implied_prob(two[x]["under"].price)), x))
        keep += [two[ln]["over"], two[ln]["under"]]
    return keep


def _bov_teams(ev):
    h = next((c.get("name") for c in ev.get("competitors") or [] if c.get("home")), "")
    a = next((c.get("name") for c in ev.get("competitors") or [] if not c.get("home")), "")
    return h or "", a or ""


PROVIDERS = {p.name: p for p in (SportsGameOdds, TheOddsAPI, Bovada)}
