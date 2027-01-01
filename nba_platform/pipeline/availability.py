"""V56 availability and team evidence for the main model (V18-B). Official facts the base inputs do not use:

1. LAST_OFFICIAL_ABSENCE  The league's report covers a game from the evening before. Until then a player whose last official
   status was OUT / not with team was projected as fully available. He is now kept out until the league says something new,
   when ALL hold: no status for this game, his team has not submitted this game's report, no official pregame five yet, his
   last official status (for an earlier game of the same team, at most MAX_AGE_DAYS before) was an absence, he has not
   played since, and the reason is not one that usually ends in one game (illness, rest, personal, return to competition).
   Frozen snapshots, Nov / Dec: 12.2% / 12.8% of those players played; minutes MAE 8.46 -> 2.49 / 7.84 -> 2.42.
2. TEAM_CHANGE  The player's team is the one of the newest official evidence: his last official box, a later official injury
   report that lists him under another team, or a trade / waiver whose NBA.com release was read (nba_platform/roster/transactions.py).
   It only fills the days between the move and his first box with the new team; a later box always wins.
   A trade counts from the day AFTER it (on 2026-12-16 Dunn and Hachimura still played for the team that traded them that
   day), and he is not projected to play for the new team until two days after it (both sat out on the 17th).

3. PREGAME_BOX (V60)  Once the league posts the game's box with the five starters, its list IS the team: who is listed and not
   inactive belongs to it (a player signed or traded with no injury-report line was not projected at all: 10 appearances of
   5+ minutes between 2026-12-11 and 2026-12-31), and who is not listed cannot play for it. Kept for the rest of that game.

Every adjustment is returned and stored in the snapshot context with its evidence and timestamps. No post-tip data: only
rows observed at or before `as_of`. Not used by the Champion."""
from __future__ import annotations

import json
from datetime import date, datetime

from ..core.enums import AvailabilityStatus as S
from ..core.timeutil import ET, parse_utc

MAX_AGE_DAYS = 10
ARRIVAL_DAYS = 1          # the day after a trade he is on the new roster but not projected to play yet
SHORT_REASONS = ("Rest", "PersonalReasons", "Injury/Illness-Ill", "ReturntoCompetitio")


def _et_date(ts: str) -> str:
    return parse_utc(ts).astimezone(ET).date().isoformat() if "T" in ts else ts[:10]


def _days(a: str, b: str) -> int:
    return (date.fromisoformat(b) - date.fromisoformat(a)).days


def last_official_absence(store, player_id: str, team_id: int, g, as_of: str) -> dict | None:
    r = store.q("""SELECT i.status, i.reason, i.report_ts, i.observed_at, i.game_id, g.game_date_et FROM injury_status i
                   JOIN games g ON g.game_id=i.game_id WHERE i.player_id=? AND i.team_id=? AND i.origin='OFFICIAL'
                   AND i.observed_at<=? AND g.tip_utc<? ORDER BY g.tip_utc DESC, i.observed_at DESC, i.obs_id DESC LIMIT 1""",
                (player_id, team_id, as_of, g["tip_utc"]))
    if not r:
        return None
    r = dict(r[0])
    if not S(r["status"]).is_definitely_out or S(r["status"]) is S.REST or (r["reason"] or "").startswith(SHORT_REASONS):
        return None
    if _days(r["game_date_et"], g["game_date_et"]) > MAX_AGE_DAYS:
        return None
    if store.q("SELECT 1 FROM player_game_logs WHERE player_id=? AND played=1 AND game_date_et>=? AND game_date_et<? LIMIT 1",
               (player_id, r["game_date_et"], g["game_date_et"])):
        return None
    return r


def current_team(store, player_id: str, stint_team: int | None, events: list[dict], game_date: str, as_of: str) -> dict:
    """Newest official evidence of the player's team. team None = waived and not signed."""
    b = store.q("""SELECT team_id, game_date_et FROM player_game_logs WHERE player_id=? AND game_date_et<? ORDER BY game_date_et DESC LIMIT 1""",
                (player_id, game_date))
    cur = {"team": stint_team, "source": "BOX", "at": b[0]["game_date_et"] if b else ""}
    i = store.q("""SELECT team_id, report_ts, observed_at FROM injury_status WHERE player_id=? AND source='nba_injury_report' AND team_id IS NOT NULL
                   AND observed_at<=? ORDER BY observed_at DESC, obs_id DESC LIMIT 1""", (player_id, as_of))
    if i:
        d = _et_date(i[0]["report_ts"] or i[0]["observed_at"])
        if i[0]["team_id"] != cur["team"] and d > cur["at"]:
            cur = {"team": i[0]["team_id"], "source": "INJURY_REPORT", "at": d}
    for e in sorted((e for e in events if e["player_id"] == player_id and e.get("official") and e.get("date")), key=lambda e: e["date"]):
        if e["date"] >= game_date or e["date"] > _et_date(as_of) or (e.get("first_seen_at") and e["first_seen_at"] > as_of):
            continue
        # announced on or after the last box (a box after the move already shows the new team), and coherent with where he was
        if e["date"] >= (b[0]["game_date_et"] if b else "") and e["from_team"] == cur["team"]:
            cur = {"team": e.get("to_team"), "source": e["kind"], "at": e["date"], "ref": e.get("ref")}
    return cur


def pregame_lists(boxes: dict | None) -> dict:
    """{game: {team: {"active", "listed"}}} of the official pregame boxes that already carry the five starters"""
    out = {}
    for gid, b in (boxes or {}).items():
        if not isinstance(b, dict):
            continue
        for side in ("homeTeam", "awayTeam"):
            ps = b[side].get("players") or []
            act = {f"P{p['personId']}" for p in ps if p.get("status") != "INACTIVE"}
            if sum(str(p.get("starter")) == "1" for p in ps) == 5 and len(act) >= 8:
                out.setdefault(gid, {})[int(b[side]["teamId"])] = {"active": act, "listed": {f"P{p['personId']}" for p in ps}}
    return out


def _drop(ctx, p):
    ctx.roster.remove(p)
    for d in (ctx.statuses, ctx.uncertain, ctx.minutes_caps):
        d.pop(p, None)
    ctx.out.discard(p)


def _apply_box(store, g, ctxs, lists, out, as_of):
    """official pregame lists; without them (a later capture may fail) what the game's latest snapshot took from them"""
    waiting = {a["player_id"] for a in out if a.get("arrival_out")}        # a trade still waiting: the box says he is active
    need = lambda p, t: t in ctxs and (p not in ctxs[t].roster or (p in waiting and p in ctxs[t].out))  # noqa: E731
    if lists:
        add = [(p, t) for t, x in lists.items() for p in sorted(x["active"]) if need(p, t)]
        gone = [(p, t) for t, x in lists.items() if t in ctxs for p in list(ctxs[t].roster) if p not in x["listed"] and p not in ctxs[t].out]
    else:
        last = store.latest_forecast(g["game_id"])
        old = [a for a in (json.loads(last["context"] or "{}").get("availability_adjustments") or [] if last else []) if a.get("source") == "PREGAME_BOX"]
        add = [(a["player_id"], a["to_team"]) for a in old if need(a["player_id"], a["to_team"])]
        gone = [(a["player_id"], a["from_team"]) for a in old if a["from_team"] in ctxs and a["player_id"] in ctxs[a["from_team"]].roster]
    official = store.injury_state_asof(g["game_id"], as_of)
    for p in sorted({x for x, _ in add + gone}):
        to = next((t for x, t in add if x == p), None)
        frm = next((t for x, t in gone if x == p), None)
        if frm is not None:
            _drop(ctxs[frm], p)
        if to is not None:
            if p not in ctxs[to].roster:
                ctxs[to].roster.append(p)
                ctxs[to].roster.sort()
            ctxs[to].statuses.pop(p, None)
            ctxs[to].out.discard(p)
            if official.get(p) is not None:            # an official status of this game still rules (OUT stays out)
                st = ctxs[to].statuses[p] = S(official[p]["status"])
                if st.is_definitely_out:
                    ctxs[to].out.add(p)
                elif st.is_uncertain and p not in (ctxs[to].confirmed_starters or []):
                    ctxs[to].uncertain[p] = st
        out[:] = [a for a in out if not (a["rule"] == "TEAM_CHANGE" and a["player_id"] == p)]
        out.append({"rule": "TEAM_CHANGE", "player_id": p, "from_team": frm, "to_team": to, "source": "PREGAME_BOX", "at": g["game_date_et"],
                    "ref": None, "arrival_out": False})


def make_availability_fn(store, events: list[dict] | None = None, pregame: dict | None = None):
    """pregame: pregame_lists() of this capture"""
    events = events or []
    by_event = {e["player_id"] for e in events if e.get("official") and e.get("date")}

    def fn(g, home, away, as_of: str) -> list[dict]:
        out = []
        ctxs = {home.team_id: home, away.team_id: away}
        listed = {r["player_id"] for r in store.q("""SELECT DISTINCT player_id FROM injury_status WHERE game_id=? AND observed_at<=?
                                                     AND source='nba_injury_report'""", (g["game_id"], as_of))}
        rostered = {p: t for t, c in ctxs.items() for p in c.roster}
        for p in sorted(set(rostered) | listed | by_event):
            stint = rostered.get(p)
            if stint is None:
                r = store.q("""SELECT team_id FROM roster_stints WHERE player_id=? AND start_date<=? AND (end_date IS NULL OR end_date>=?)
                               ORDER BY start_date DESC LIMIT 1""", (p, g["game_date_et"], g["game_date_et"]))
                stint = r[0]["team_id"] if r else None
            cur = current_team(store, p, stint, events, g["game_date_et"], as_of)
            if cur["team"] == stint or (stint is None and cur["source"] == "BOX"):
                continue
            old, new = ctxs.get(stint), ctxs.get(cur["team"])
            if old is None and new is None:
                continue
            if old is not None:
                if old.confirmed_starters and p in old.confirmed_starters:
                    continue                      # the official five of this game is the newest evidence of all
                _drop(old, p)
            waits = cur["source"] == "TRADE" and _days(cur["at"], g["game_date_et"]) <= ARRIVAL_DAYS
            if new is not None and p not in new.roster:
                new.roster.append(p)
                new.roster.sort()
                if waits:
                    new.statuses[p] = S.OUT
                    new.out.add(p)
                st = store.injury_state_asof(g["game_id"], as_of).get(p)
                if st is not None:
                    new.statuses[p] = S(st["status"])
                    if new.statuses[p].is_definitely_out:
                        new.out.add(p)
                    elif new.statuses[p].is_uncertain:
                        new.uncertain[p] = new.statuses[p]
            out.append({"rule": "TEAM_CHANGE", "player_id": p, "from_team": stint, "to_team": cur["team"],
                        "source": cur["source"], "at": cur["at"], "ref": cur.get("ref"),
                        "arrival_out": bool(waits)})
        _apply_box(store, g, ctxs, (pregame or {}).get(g["game_id"]), out, as_of)
        out.sort(key=lambda a: a["player_id"])
        for t, c in ctxs.items():
            if c.confirmed_starters:
                continue
            sub = store.q("SELECT 1 FROM injury_report_coverage WHERE game_id=? AND team_id=? AND submitted=1 AND observed_at<=? LIMIT 1",
                          (g["game_id"], t, as_of))
            if sub:
                continue
            for p in c.roster:
                if p in c.statuses:
                    continue
                a = last_official_absence(store, p, t, g, as_of)
                if a:
                    c.statuses[p] = S.OUT
                    c.out.add(p)
                    out.append({"rule": "LAST_OFFICIAL_ABSENCE", "player_id": p, "team_id": t, "status": a["status"], "reason": a["reason"],
                                "report_ts": a["report_ts"], "observed_at": a["observed_at"], "from_game": a["game_id"]})
        return out
    return fn
