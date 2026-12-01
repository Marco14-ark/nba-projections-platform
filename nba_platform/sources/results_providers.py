"""Keyed, authorized final-result providers usable from GitHub Actions (cdn.nba.com refuses cloud runners).

Both are official developer APIs used exactly as documented, with the user's own free key (GitHub Secret):
  HIGHLIGHTLY  https://nba.highlightly.net  header x-rapidapi-key (direct key)        Basic plan: 100 requests/day, $0
               terms 6.1: data may be stored and displayed in your own website; it may not be supplied to third parties
               as data, offered as a file/dataset/feed, or mirrored -> raw payloads live only in the encrypted state.
  DUNKAPI      https://mcp.dunkapi.com/v1/<tool> (POST JSON)  header x-api-key           Free: 500 credits/month, $0
               terms 7.3: showing data in your own website is fine; no redistribution as feed/file/dataset/API.

Normalised result (same shape for every provider; the SGO module uses it too):
  {provider, event_id, starts_at, home, away, home_pts, away_pts, final, players: [
     {ext_id, name, side ('home'|'away'), minutes, pts, reb, ast, fg3m, fga, fgm, fg3a, starter (bool|None), dnp (bool|None)}]}
The documented shapes were written from the providers' docs (2026-11-29). They are NOT trusted: nothing from a provider
settles anything until results.alt verified it against official NBA boxes (see scripts/results_cycle.py)."""
from __future__ import annotations

import hashlib
import re

HL_BASE = "https://nba.highlightly.net"
DK_BASE = "https://mcp.dunkapi.com/v1"
HL_STATS = {"minutes": "Total Minutes Played", "pts": "Total Points Scored", "reb": "Total Rebounds", "ast": "Total Assists",
            "fg3m": "Successful 3PT Field Goals", "fg3a": "Total 3PT Field Goals", "fgm": "Successful Field Goals",
            "fga": "Total Field Goals",
            # V25: possession estimate fields (validated estimator); not part of the verification comparison, so the parser
            # version is unchanged and older parses simply lack them (None, never 0)
            "fta": "Total Free Throws", "ftm": "Successful Free Throws", "tov": "Total Turnovers",
            "oreb": "Total Offensive Rebounds", "dreb": "Total Defensive Rebounds",
            # V27: the rest of the box (complete record; not used by the verification comparison)
            "stl": "Total Steals", "blk": "Total Blocks", "pf": "Total Fouls", "plus_minus": "Plus Minus"}
HL_FINAL = {"finished", "final", "ended", "after over time", "after overtime", "ft", "aot"}


def _num(x):
    if x is None or x == "":
        return None
    if isinstance(x, (int, float)):
        return float(x)
    s = str(x).strip()
    m = re.fullmatch(r"(\d+):(\d{1,2})(?:\.\d+)?", s)               # "29:14"
    if m:
        return int(m.group(1)) + int(m.group(2)) / 60
    m = re.fullmatch(r"PT(\d+)M(\d+(?:\.\d+)?)S", s)                 # ISO "PT29M14.00S"
    if m:
        return int(m.group(1)) + float(m.group(2)) / 60
    try:
        return float(s)
    except ValueError:
        return None


def _get(session, url, headers, params=None, json_body=None, timeout=30):
    """-> (http, body|None, error|None, raw bytes). Never raises into the cycle."""
    try:
        if json_body is not None:
            r = session.post(url, headers={**headers, "Content-Type": "application/json"}, json=json_body, timeout=timeout)
        else:
            r = session.get(url, headers=headers, params=params, timeout=timeout)
    except Exception as e:                                    # noqa: BLE001
        return 0, None, f"NETWORK:{type(e).__name__}", b""
    if r.status_code != 200:
        return r.status_code, None, f"HTTP_{r.status_code}", r.content or b""
    try:
        return 200, r.json(), None, r.content
    except ValueError:
        return 200, None, "BAD_JSON", r.content


# ------------------------------------------------------------------ Highlightly
class Highlightly:
    name = "highlightly"
    PARSER_VERSION = 2          # v2: boxScores read beside `team` (live shape); v1 parses are never reused

    def __init__(self, key: str, session=None):
        import requests
        self.key, self.s, self.calls, self.credits, self.sha = key, session or requests, 0, 0, hashlib.sha256()
        self.remaining = None

    def _call(self, path, params=None):
        self.calls += 1
        http, body, err, raw = _get(self.s, HL_BASE + path, {"x-rapidapi-key": self.key}, params=params)
        self.sha.update(raw)
        return http, body, err

    def matches(self, date_et: str) -> tuple[list[dict], str | None]:
        """NBA matches of one ET date (paged). -> (matches, error)."""
        out, off = [], 0
        for _ in range(3):
            http, body, err = self._call("/matches", {"league": "NBA", "date": date_et, "timezone": "America/New_York",
                                                      "limit": 100, "offset": off})
            if err:
                return out, err
            data = body.get("data") if isinstance(body, dict) else body
            out += data or []
            pg = (body or {}).get("pagination") or {} if isinstance(body, dict) else {}
            off += len(data or [])
            if not data or off >= int(pg.get("totalCount") or 0):
                break
        return out, None

    def box(self, match_id) -> tuple[list | None, str | None]:
        http, body, err = self._call(f"/box-score/{match_id}")
        if err:
            return None, err
        return (body.get("data") if isinstance(body, dict) else body), None

    def lineups(self, match_id) -> tuple[dict | None, str | None]:
        """GET /lineups/{matchId} (NBA API; documented 'query up to a few hours before the game starts').
        -> ({'home': [(name, isStarter, position)], 'away': [...], 'teams': {side: name}} | None, error)."""
        http, body, err = self._call(f"/lineups/{match_id}")
        if err:
            return None, err
        return self.parse_lineups(body), None

    @staticmethod
    def parse_lineups(body) -> dict | None:
        b = body.get("data", body) if isinstance(body, dict) else None
        if isinstance(b, list):
            b = b[0] if b else None
        if not isinstance(b, dict):
            return None
        out = {"teams": {}}
        for side in ("home", "away"):
            t = b.get(side) or {}
            team = t.get("team") or {}
            out["teams"][side] = team.get("displayName") or team.get("name") or ""
            rows = []
            for e in t.get("lineup") or []:
                pl = e.get("player")
                name = pl.get("name") or pl.get("fullName") if isinstance(pl, dict) else pl
                st = e.get("isStarter")
                rows.append((str(name or "").strip(), st if isinstance(st, bool) else None, e.get("positionAbbreviation") or e.get("position")))
            out[side] = rows
        return out

    @staticmethod
    def is_final(m: dict) -> bool:
        return str(((m.get("state") or {}).get("description") or "")).strip().lower() in HL_FINAL

    @classmethod
    def parse(cls, m: dict, box: list | None) -> dict | None:
        """match + box-score -> normalised result. Team points come from the box (sum of player points) and must
        agree with the match score when the match carries one; None when the box is missing or unusable."""
        if not box or not isinstance(box, list) or len(box) != 2:
            return None
        ht, at = m.get("homeTeam") or {}, m.get("awayTeam") or {}
        side_of = {ht.get("id"): "home", at.get("id"): "away"}
        players, pts_side = [], {"home": 0.0, "away": 0.0}
        for i, t in enumerate(box):
            team = (t or {}).get("team") or {}
            side = side_of.get(team.get("id")) or ("home" if i == 0 else "away")   # documented: home team first
            # live responses (2026-11-29): boxScores is a sibling of team; the docs example nests it inside team
            for bs in (t or {}).get("boxScores") or team.get("boxScores") or []:
                pl = bs.get("player") or {}
                st = {x.get("name"): x.get("value") for x in bs.get("statistics") or [] if isinstance(x, dict)}
                row = {"ext_id": str(pl.get("id")), "name": pl.get("name") or "", "side": side, "starter": None, "dnp": None}
                for k, lab in HL_STATS.items():
                    row[k] = _num(st.get(lab))
                if not st:
                    row["dnp"] = True
                players.append(row)
                pts_side[side] += row["pts"] or 0
        sc = ((m.get("state") or {}).get("score") or {})
        def total(v):
            if isinstance(v, list) and v and all(isinstance(x, (int, float)) for x in v):
                return int(sum(v))                             # documented as the result of each period
            if isinstance(v, (int, float)):
                return int(v)
            if isinstance(v, str) and v.strip().isdigit():
                return int(v)
            return None
        hp_m, ap_m = total(sc.get("homeTeam")), total(sc.get("awayTeam"))
        if not hp_m and not ap_m:
            hp_m = ap_m = None                                 # no score given: the box is the only source
        hp, ap = int(round(pts_side["home"])), int(round(pts_side["away"]))
        return {"provider": cls.name, "event_id": str(m.get("id")), "starts_at": m.get("date"),
                "home": ht.get("displayName") or ht.get("name") or "", "away": at.get("displayName") or at.get("name") or "",
                "home_pts": hp, "away_pts": ap, "final": cls.is_final(m),
                "score_check": None if hp_m is None or ap_m is None else (hp_m == hp and ap_m == ap), "players": players}


# ------------------------------------------------------------------ DunkAPI
class DunkAPI:
    name = "dunkapi"
    PARSER_VERSION = 1
    COST = {"list_games": 2, "get_game": 5}

    def __init__(self, key: str, session=None):
        import requests
        self.key, self.s, self.calls, self.credits, self.sha = key, session or requests, 0, 0, hashlib.sha256()

    def _call(self, tool, body):
        self.calls += 1
        self.credits += self.COST.get(tool, 5)
        http, b, err, raw = _get(self.s, f"{DK_BASE}/{tool}", {"x-api-key": self.key}, json_body=body)
        self.sha.update(raw)
        if isinstance(b, dict) and set(b) == {"data"}:
            b = b["data"]
        return http, b, err

    def matches(self, date_et: str) -> tuple[list[dict], str | None]:
        http, b, err = self._call("list_games", {"date": date_et, "league": "nba", "limit": 50})
        if err:
            return [], err
        return (b or {}).get("games") or [], None

    def box(self, game_id) -> tuple[dict | None, str | None]:
        http, b, err = self._call("get_game", {"game_id": str(game_id)})
        return (None, err) if err else (b, None)

    @staticmethod
    def is_final(m: dict) -> bool:
        g = m.get("game", m)
        return str(g.get("status") or "").lower() in ("final", "finished", "completed")

    @classmethod
    def parse(cls, m: dict, full: dict | None) -> dict | None:
        if not full:
            return None
        g = full.get("game") or {}
        h, a = g.get("home") or {}, g.get("away") or {}
        side_of = {str(h.get("team_id")): "home", str(a.get("team_id")): "away"}
        players = []
        for p in full.get("players") or []:
            side = side_of.get(str(p.get("team_id")))
            players.append({"ext_id": str(p.get("player_id")), "name": p.get("name") or "", "side": side,
                            "minutes": _num(p.get("minutes")), "pts": _num(p.get("pts")), "reb": _num(p.get("reb")),
                            "ast": _num(p.get("ast")), "fg3m": _num(p.get("tpm")), "fga": _num(p.get("fga")),
                            "fgm": _num(p.get("fgm")), "fg3a": _num(p.get("tpa")),
                            "starter": bool(p.get("starter")) if p.get("starter") is not None else None,
                            "dnp": bool(p.get("did_not_play")) if p.get("did_not_play") is not None else None})
        hp, ap = _num(h.get("score")), _num(a.get("score"))
        if hp is None or ap is None:
            return None
        return {"provider": cls.name, "event_id": str(g.get("game_id")), "starts_at": g.get("starts_at") or g.get("date"),
                "home": h.get("name") or h.get("abbrev") or "", "away": a.get("name") or a.get("abbrev") or "",
                "home_pts": int(hp), "away_pts": int(ap), "final": cls.is_final(full),
                "score_check": int(sum(p["pts"] or 0 for p in players if p["side"] == "home")) == int(hp)
                and int(sum(p["pts"] or 0 for p in players if p["side"] == "away")) == int(ap), "players": players}

    @staticmethod
    def match_fields(m: dict) -> tuple[str, str, str, str]:
        """(event_id, home, away, starts_at) of a list_games row."""
        g = m.get("game", m)
        h, a = g.get("home") or {}, g.get("away") or {}
        return (str(g.get("game_id")), h.get("name") or h.get("abbrev") or "", a.get("name") or a.get("abbrev") or "",
                g.get("starts_at") or g.get("date") or "")


def hl_match_fields(m: dict) -> tuple[str, str, str, str]:
    ht, at = m.get("homeTeam") or {}, m.get("awayTeam") or {}
    return (str(m.get("id")), ht.get("displayName") or ht.get("name") or "", at.get("displayName") or at.get("name") or "",
            m.get("date") or "")
