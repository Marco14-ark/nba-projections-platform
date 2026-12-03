"""Audit of STACK_V16_A2_STARTERS vs the Champion and STACK_V11_STARTERS (read-only; research-audit workflow).

Part 1 (prospective, frozen): each model's own last snapshot before tip, only games where the three exist and the real
starters are known (official box, or verified post-game five written into the logs). Starters, fives, minutes and
points of the players who played, paired per game (game-clustered bootstrap: the ten starters of a game are ONE unit).

Part 2 (replay, same inputs): for every team-game since 2026-11-14 the SAME pregame inputs (logs strictly before the game
date; availability from the Champion's last pregame snapshot) are fed to the minutes engine under the three starter
configs; no confirmed five is used (projected-only question). A leakage guard asserts that no log on/after the date is
read. Also measured: how often A2's scores tie at the cut (the engine then keeps list order, while the pre-registered
offline rule broke ties by projected minutes) - reported, nothing changed.

Error classes (each wrong starter, per model):
  RETURN_VS_TEMP   a real starter coming back (not active in the team's previous game) was left out, or the false
                   starter was a temporary starter displaced by that return
  INJURY_INFO      the false starter did not play (absent / late scratch), or the player's own status was doubtful
  SIXTH_MAN        false starter who started <= 1 of their last 10 active games but averaged >= 24 minutes
  ROLE_CHANGE      real starter who started <= 1 of their last 5 active games (new role), or false starter who started
                   >= 4 of their last 5 and was benched with no returning teammate (demotion)
  OTHER            anything else (coach decision not visible in the data)"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from nba_platform.db.store import Store  # noqa: E402
from nba_platform.lineups.resolve import expected_starters  # noqa: E402
from nba_platform.minutes.engine import MinutesConfig, MinutesEngine  # noqa: E402
from nba_platform.pipeline.autopilot import load_frames  # noqa: E402
from nba_platform.results.finals import final_boxes  # noqa: E402
from nba_platform.results.three_way import Model, _actual, _boot  # noqa: E402

D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")
FROM = "2026-11-14"
CFG = {"CHAMPION": MinutesConfig(), "V11": MinutesConfig(start_recent_games=5),
       "A2": MinutesConfig(start_recent_games=5, start_recent_weight=1.0, start_recent_decay=0.8)}
DBS = {"CHAMPION": "prospective.db", "V11": "shadow_STACK_V11_STARTERS.db", "A2": "shadow_STACK_V16_A2_STARTERS.db"}


def _r(x, k=4):
    return None if x is None else round(float(x), k)


def main_five(ctx, side):
    sc = (ctx.get("scenarios") or {}).get(side) or []
    if not sc:
        return None
    with_p = [s for s in sc if s.get("prob") is not None]
    s = max(with_p, key=lambda s: s["prob"]) if with_p else sc[0]
    return set(s.get("starters") or [])


class History:
    """Per-player game log rows (strictly earlier dates are selected at use time)."""

    def __init__(self, P):
        self.rows = defaultdict(list)
        for r in P.execute("SELECT player_id, team_id, game_id, game_date_et, started, played, minutes, not_playing_reason "
                           "FROM player_game_logs WHERE game_date_et >= '2026-09-01' ORDER BY game_date_et"):
            self.rows[r[0]].append(r)
        self.team_games = defaultdict(list)
        for r in P.execute("SELECT DISTINCT team_id, game_id, game_date_et FROM player_game_logs ORDER BY game_date_et"):
            self.team_games[r[0]].append((r[2], r[1]))

    def active_before(self, pid, d, n):
        a = [r for r in self.rows.get(pid, []) if r[3] < d and not str(r[7] or "").startswith("INACTIVE")]
        return a[-n:]

    def prev_team_game(self, tid, d):
        g = [x for x in self.team_games.get(tid, []) if x[0] < d]
        return g[-1][1] if g else None

    def played_in(self, pid, gid):
        return any(r[2] == gid and r[5] for r in self.rows.get(pid, []))


def classify(pred, real, avail, tid, d, H, box_played, doubtful):
    out = []
    prev = H.prev_team_game(tid, d)
    returning = {p for p in real if prev and not H.played_in(p, prev)}
    for p in pred - real:
        a10 = H.active_before(p, d, 10)
        a5 = a10[-5:]
        if p not in box_played or p in doubtful:
            k = "INJURY_INFO"
        elif returning - pred:
            k = "RETURN_VS_TEMP"
        elif sum(r[4] or 0 for r in a10) <= 1 and a10 and np.mean([r[6] or 0 for r in a10]) >= 24:
            k = "SIXTH_MAN"
        elif sum(r[4] or 0 for r in a5) >= 4:
            k = "ROLE_CHANGE"
        else:
            k = "OTHER"
        out.append(("FALSE_STARTER", p, k))
    for p in real - pred:
        a5 = H.active_before(p, d, 5)
        if p in returning:
            k = "RETURN_VS_TEMP"
        elif p in doubtful:
            k = "INJURY_INFO"
        elif sum(r[4] or 0 for r in a5) <= 1:
            k = "ROLE_CHANGE"
        else:
            k = "OTHER"
        out.append(("MISSED_STARTER", p, k))
    return out


def real_starters(P):
    """game -> team -> set of real starters (official or verified five; written as started=1 in the logs)."""
    out = defaultdict(lambda: defaultdict(set))
    played = defaultdict(set)
    for gid, tid, pid, st, pl in P.execute("SELECT game_id, team_id, player_id, started, played FROM player_game_logs WHERE game_date_et >= ?", (FROM,)):
        if st and pl:
            out[gid][tid].add(pid)
        if pl:
            played[gid].add(pid)
    return out, played


def part2(P, H, real, played, games):
    st = Store(os.path.join(D, "live", "prospective.db"))
    Mc = Model(P)
    pos = dict(P.execute("SELECT player_id, position FROM players"))
    rows, ties, errors, leak = [], Counter(), {k: Counter() for k in CFG}, 0
    examples = {k: [] for k in CFG}
    for d in sorted({g["game_date_et"] for g in games}):
        logs, gms = load_frames(st, d)
        if len(logs) and str(logs["game_date_et"].max()) >= d:
            leak += 1
            continue
        eng = {k: MinutesEngine(logs, gms, d, c, pos) for k, c in CFG.items()}
        for g in [x for x in games if x["game_date_et"] == d]:
            sid = Mc.snapshot_before(g["game_id"], g["tip_utc"])
            if not sid:
                continue
            ctx = json.loads(P.execute("SELECT context FROM forecast_snapshots WHERE snapshot_id=?", (sid,)).fetchone()[0])
            doubtful = {p for s in ("home", "away") for p, v in (((ctx.get("statuses") or {}).get(s)) or {}).items()
                        if v in ("QUESTIONABLE", "DOUBTFUL", "GAME_TIME_DECISION", "GTD")}
            for side, tid in (("home", g["home_team_id"]), ("away", g["away_team_id"])):
                r5 = real.get(g["game_id"], {}).get(tid)
                avail = list((ctx.get("available") or {}).get(side) or [])
                if not r5 or len(r5) != 5 or len(avail) < 5:
                    continue
                row = {"gid": g["game_id"], "date": d, "team": tid}
                for k, e in eng.items():
                    sc = e.start_scores(tid, avail)
                    five = set(expected_starters(avail, sc))
                    if k == "A2":
                        cut = sorted(sc.values(), reverse=True)
                        if len(cut) > 5 and abs(cut[4] - cut[5]) < 1e-12:
                            ties["A2_tie_at_cut"] += 1
                    row[k] = len(five & r5)
                    for kind, p, cls in classify(five, r5, avail, tid, d, H, played[g["game_id"]], doubtful):
                        errors[k][f"{kind}:{cls}"] += 1
                        if len(examples[k]) < 12:
                            examples[k].append({"game_id": g["game_id"], "date": d, "player_id": p, "kind": kind, "class": cls})
                rows.append(row)
                ties["team_games"] += 1
    return rows, ties, errors, examples, leak


def summarize(rows, models, base="CHAMPION"):
    n = len(rows)
    out = {"team_games": n, "games": len({r["gid"] for r in rows})}
    if not n:
        return out
    for k in models:
        out[k] = {"accuracy": _r(sum(r[k] for r in rows) / (5 * n)), "perfect": sum(r[k] == 5 for r in rows)}
        if k != base:
            d = defaultdict(list)
            for r in rows:
                d[r["gid"]].append((r[k] - r[base]) / 5)
            out[k]["diff_vs_champion"] = _r(np.mean([x for v in d.values() for x in v]))
            out[k]["ci95_game_clustered"] = _boot(d)
    return out


def part1(P, real, games):
    M = {}
    for k, f in DBS.items():
        p = os.path.join(D, "live", f)
        if not os.path.exists(p):
            return {"status": "PENDING", "reason": f"sin base de datos {k}"}
        M[k] = Model(sqlite3.connect(f"file:{p}?mode=ro", uri=True))
    boxes = final_boxes(D)
    first = min((s[0][0] for s in M["A2"].snaps.values() if s), default=None)
    rows, pair = [], {"MIN": {k: defaultdict(list) for k in ("V11", "A2")}, "PTS": {k: defaultdict(list) for k in ("V11", "A2")}}
    for g in games:
        gid = g["game_id"]
        sids = {k: m.snapshot_before(gid, g["tip_utc"]) for k, m in M.items()}
        if not all(sids.values()) or gid not in real or gid not in boxes:
            continue
        ctxs = {k: json.loads(M[k].c.execute("SELECT context FROM forecast_snapshots WHERE snapshot_id=?", (s,)).fetchone()[0]) for k, s in sids.items()}
        for side, tid in (("home", g["home_team_id"]), ("away", g["away_team_id"])):
            r5 = real[gid].get(tid)
            if not r5 or len(r5) != 5:
                continue
            row = {"gid": gid, "team": tid, "confirmed": bool(((ctxs["CHAMPION"].get("confirmed_starters") or {}).get(side)))}
            ok = True
            for k in M:
                f5 = main_five(ctxs[k], side)
                if not f5:
                    ok = False
                    break
                row[k] = len(f5 & r5)
            if ok:
                rows.append(row)
        pj = {k: M[k].proj(s)[0] for k, s in sids.items()}
        b = boxes[gid]
        for sd in ("homeTeam", "awayTeam"):
            for p in b[sd]["players"]:
                pid, stt = f"P{p['personId']}", p.get("statistics") or {}
                if str(p.get("played")) != "1":
                    continue
                for mk in ("MIN", "PTS"):
                    a = _actual(stt, mk)
                    if a is None or not all((pid, mk) in pj[k] for k in M):
                        continue
                    for k in ("V11", "A2"):
                        pair[mk][k][gid].append(abs(pj[k][(pid, mk)][0] - a) - abs(pj["CHAMPION"][(pid, mk)][0] - a))
    out = {"a2_first_snapshot": first, "all": summarize(rows, list(M)),
           "projected_only": summarize([r for r in rows if not r["confirmed"]], list(M))}
    out["paired_abs_error_vs_champion"] = {mk: {k: {"diff": _r(np.mean([x for v in dd.values() for x in v])) if dd else None,
                                                    "ci95_game_clustered": _boot(dd), "n": sum(len(v) for v in dd.values())}
                                                for k, dd in v.items()} for mk, v in pair.items()}
    return out


def main(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    P = sqlite3.connect(f"file:{os.path.join(D, 'live', 'prospective.db')}?mode=ro", uri=True)
    games = [dict(zip(("game_id", "game_date_et", "tip_utc", "home_team_id", "away_team_id"), r)) for r in P.execute(
        "SELECT game_id, game_date_et, tip_utc, home_team_id, away_team_id FROM games WHERE game_date_et >= ? AND tip_utc < ? ORDER BY tip_utc",
        (FROM, datetime.now(timezone.utc).isoformat()))]
    real, played = real_starters(P)
    H = History(P)
    rows, ties, errors, examples, leak = part2(P, H, real, played, games)
    names = dict(P.execute("SELECT player_id, full_name FROM players"))
    for k in examples:
        for e in examples[k]:
            e["player"] = names.get(e["player_id"], e["player_id"])
    res = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "unit": "ver 'games' (partidos NBA) y 'team_games' (equipo-partido); los IC agrupan por partido NBA",
           "part1_prospective_frozen": part1(P, real, games),
           "part2_replay_projected_only": {**summarize(rows, list(CFG)), "leakage_dates_skipped": leak,
                                           "a2_ties_at_cut": dict(ties), "errors_by_class": {k: dict(v) for k, v in errors.items()},
                                           "examples": examples}}
    json.dump(res, open(path, "w"), indent=1, default=str)
    print(json.dumps(res, indent=1, default=str)[:8000])


if __name__ == "__main__":
    main(sys.argv[1])
