"""Dated trades, waivers and head-coach changes from the Wikipedia list of the season's NBA transactions.

Why this source: stats.nba.com refuses the cloud runner, so a trade was only seen in the first official box after it. The
page is free, its API allows automated reads, and every row cites the announcement. It is NOT an official source, so:
  * a row that cites nba.com is only `cited`. An event is `official` (the only kind the model applies) when the team release
    itself was opened and read: nba_platform/roster/verified_releases.json. "Reported" trades are kept, never applied;
  * until then the player stays with his team and his projections carry a caution (`pending_trades`); the league's next box or
    injury report moves him without any of this;
  * names must match exactly one player id of the official boxes;
  * the model uses an event only if it leaves from the team the player is officially on (pipeline/availability.py), and the
    next official box always wins.
Text under CC BY-SA 4.0 (attributed on the page); only facts (player, teams, date, NBA.com link) are stored."""
from __future__ import annotations

import json
import os
import re
from datetime import date, timedelta

from ..core.names import name_key_from_full
from ..sources.teams import TEAMS

SEASON_START_YEAR = 2026
MONTHS = {m: i for i, m in enumerate(("January February March April May June July August September October November December").split(), 1)}
VERIFIED = os.path.join(os.path.dirname(os.path.abspath(__file__)), "verified_releases.json")
PENDING_DAYS = 21         # an announced trade the league never reflected stops cautioning the player after this
TEAM_BY_NAME = {f"{t[2]} {t[3]}".lower(): t[0] for t in TEAMS}
TEAM_BY_NAME.setdefault("los angeles clippers", TEAM_BY_NAME.get("la clippers"))
TEAM_BY_NAME.setdefault("la clippers", TEAM_BY_NAME.get("los angeles clippers"))
_DATE = re.compile(r"\b(" + "|".join(MONTHS) + r")\s+(\d{1,2})\b")


def _iso(txt: str) -> str | None:
    m = _DATE.search(txt)
    if not m:
        return None
    mo = MONTHS[m[1]]
    try:
        return date(SEASON_START_YEAR + (mo < 6), mo, int(m[2])).isoformat()
    except ValueError:
        return None


def _noref(t: str) -> str:
    t = re.sub(r"<!--.*?-->", "", t, flags=re.S)
    t = re.sub(r"<ref[^>/]*/>", "", t)
    return re.sub(r"<ref.*?</ref>", "", t, flags=re.S)


def _links(t: str) -> list[str]:
    """[[Page|Text]] targets and {{sortname|First|Last}}; the disambiguation '(basketball)' is dropped"""
    out = [re.sub(r"\s*\(.*?\)$", "", (m[1] or m[0]).strip()) for m in re.findall(r"\[\[([^\]|]+)(?:\|([^\]]+))?\]\]", t)]
    return out + [f"{a.strip()} {b.strip()}" for a, b in re.findall(r"\{\{sortname\|([^|}]+)\|([^|}]+)", t)]


def _section(t: str, title: str) -> str:
    m = re.search(rf"^(=+)\s*{re.escape(title)}\s*\1\s*$", t, flags=re.M)
    if not m:
        return ""
    rest = t[m.end():]
    n = re.search(rf"^={{2,{len(m[1])}}}[^=].*$", rest, flags=re.M)
    return rest[:n.start()] if n else rest


def _nba_ref(row: str) -> str | None:
    m = re.search(r"url\s*=\s*(https?://(?:www\.)?nba\.com/[^\s|}<]+)", row)
    return m[1] if m else None


def _team(txt: str) -> int | None:
    return next((TEAM_BY_NAME[x.lower()] for x in _links(txt) if x.lower() in TEAM_BY_NAME), None)


def parse(wikitext: str) -> dict:
    trades, waived, coaches = [], [], []
    d, left = None, 0
    for row in re.split(r"^\|-.*$", _section(wikitext, "Trades"), flags=re.M):
        clean = _noref(row)
        sides = re.split(r"\bTo\s+(?=\[\[)", clean)
        if len(sides) < 3:
            continue
        head = sides[0]
        reported = "Reported" in head
        if reported:
            when = None
        elif _iso(head):
            d = when = _iso(head)
            m = re.search(r"rowspan\s*=\s*\"?(\d+)", head)
            left = int(m[1]) - 1 if m else 0
        elif left > 0:
            when, left = d, left - 1
        else:
            when = None
        got = [(_team(x), [n for n in _links(x) if n.lower() not in TEAM_BY_NAME]) for x in sides[1:]]
        if any(t is None for t, _ in got):
            continue
        ref = _nba_ref(row)
        for t, ns in got:
            for n in ns:
                trades.append({"kind": "TRADE", "date": when, "name": n, "to_team": t, "teams": [x for x, _ in got],
                               "ref": ref, "cited": bool(when and ref and not reported), "reported": reported})
    sec = _section(wikitext, "Waived")
    d, left = None, 0
    for row in re.split(r"^\|-.*$", sec, flags=re.M):
        clean = _noref(row)
        who = re.findall(r"\{\{sortname\|([^|}]+)\|([^|}]+)", clean)
        if len(who) != 1:
            continue
        if _iso(clean):
            d = when = _iso(clean)
            line = next((x for x in clean.splitlines() if _DATE.search(x)), "")
            m = re.search(r"rowspan\s*=\s*\"?(\d+)", line)
            left = int(m[1]) - 1 if m else 0
        elif left > 0:
            when, left = d, left - 1
        else:
            when = None
        t, ref = _team(clean), _nba_ref(row)
        if t:
            waived.append({"kind": "WAIVED", "date": when, "name": " ".join(x.strip() for x in who[0]), "from_team": t, "to_team": None,
                           "ref": ref, "cited": bool(when and ref)})
    sec = _section(wikitext, "Head coaching changes")
    k = max(sec.find(";In-season"), sec.find("In-season"))
    for row in re.split(r"^\|-.*$", sec[k:], flags=re.M) if k >= 0 else []:
        clean = _noref(row)
        cells = [x.strip() for x in clean.replace("\n|", "||").split("||")]
        t = _team(clean)
        ppl = re.findall(r"\{\{sortname\|([^|}]+)\|([^|}]+)", clean)
        if t and ppl and _iso(clean):
            coaches.append({"date": _iso(clean), "team": t, "out": " ".join(ppl[0]), "in": " ".join(ppl[1]) if len(ppl) > 1 else None,
                            "ref": _nba_ref(row), "cells": len(cells)})
    return {"trades": trades, "waived": waived, "coaches": coaches}


def resolve(parsed: dict, players: list[dict], since: str = "2026-10-15") -> dict:
    """players: [{player_id, name, team}] from official boxes (team = last box team). Adds player ids and the origin team;
    an ambiguous or unknown name is reported in `unresolved`, never guessed."""
    idx: dict[str, list[dict]] = {}
    for p in players:
        idx.setdefault(name_key_from_full(p["name"]), []).append(p)
    events, unresolved = [], []
    for e in parsed["trades"] + parsed["waived"]:
        if e.get("date") is not None and e["date"] < since:
            continue
        if e.get("date") is None and not e.get("reported"):
            continue
        c = idx.get(name_key_from_full(e["name"])) or []
        if len(c) != 1:
            unresolved.append({"name": e["name"], "kind": e["kind"], "date": e["date"], "candidates": len(c)})
            continue
        frm = e.get("from_team")
        if e["kind"] == "TRADE":
            others = [t for t in e["teams"] if t != e["to_team"]]
            frm = others[0] if len(others) == 1 else (c[0]["team"] if c[0]["team"] in others else None)
        if frm is None:
            unresolved.append({"name": e["name"], "kind": e["kind"], "date": e["date"], "candidates": 1, "why": "origin team unknown"})
            continue
        events.append({"kind": e["kind"], "date": e["date"], "player_id": c[0]["player_id"], "player": c[0]["name"], "from_team": frm,
                       "to_team": e["to_team"], "cited": e["cited"], "reported": bool(e.get("reported")), "ref": e["ref"]})
    return {"events": verify(sorted(events, key=lambda x: (x["date"] or "9999", x["player_id"]))), "unresolved": unresolved, "coaches": parsed["coaches"]}


def verify(events: list[dict], path: str = VERIFIED) -> list[dict]:
    """Sets `official` from the releases that were read (player, teams and kind must match; the release gives the date)."""
    tri = {t[1]: t[0] for t in TEAMS}
    ok = {(r["kind"], name_key_from_full(n), tri[a], tri[b] if b else None): r
          for r in json.load(open(path))["releases"] for n, a, b in r["moves"]}
    out = []
    for e in events:
        r = ok.get((e["kind"], name_key_from_full(e["player"]), e["from_team"], e["to_team"]))
        if r and e.get("date") and abs((date.fromisoformat(e["date"]) - date.fromisoformat(r["date"])).days) > 3:
            r = None                                        # another move of the same player between the same teams
        out.append({**e, "official": bool(r), **({"date": r["date"], "ref": r["url"], "reported": False} if r else {})})
    return out


def pending_trades(events: list[dict], team_now: dict, today: str) -> dict[str, dict]:
    """player_id -> trade reported or announced that no official source read here confirms, while he is still with the old team."""
    out = {}
    for e in events:
        if e["kind"] != "TRADE" or e.get("official") or team_now.get(e["player_id"], e["from_team"]) != e["from_team"]:
            continue
        seen = e.get("date") or (e.get("first_seen_at") or "")[:10]
        if seen and seen >= (date.fromisoformat(today) - timedelta(days=PENDING_DAYS)).isoformat():
            out[e["player_id"]] = e
    return out
