"""V41 independent research on A2's list-order fill (read-only; research-audit 'a2_tiebreak'). Changes nothing: not A2,
not its pre-registered test, not the Champion, V11 or any snapshot; creates no shadow.

Mechanism. A2 uses start_recent_weight 1.0, so its score is ONLY the decayed start share of the last 5 active games. The
Champion's conditioning on which regulars are missing today and its positional fallback are discarded, every available
player without a recent start scores exactly 0, and expected_starters() sorts with a stable sort: tied players keep the
order of the roster list. Players on that list are only filtered for OUT (questionable, doubtful and two-way players stay).

Part 1, replay with the same pregame inputs (logs strictly before the date, availability from the Champion's last pregame
snapshot, no confirmed five), alternatives written down BEFORE running:
  A2            as the shadow (reference)
  TB_CHAMP      A2's score, ties broken by the Champion's start score          <- primary candidate (pre-declared)
  TB_MIN        A2's score, ties broken by the Champion's frozen projected minutes (the V41 offline rule)
  BLEND_w       (1-w)*Champion score + w*A2 score, w in 0.5, 0.7, 0.9
  A candidate is only "worth a future pre-registered shadow" if, on games from 2026-12-02 on (not used to find A2), it
  beats A2 by >= 1 pp with a game-clustered CI above 0 on >= 30 NBA games. Fewer games: INSUFFICIENT. The discovery
  period (before 2026-12-02) is reported but is in-sample for A2.
  Also: how often A2 fills a slot with a zero-score player, and how often a tie at the cut is at zero or above zero.

Part 2, availability of every projected starter in the frozen prospective snapshots (Champion, V11, A2): status in the
snapshot, official status published before tip, whether they played, minutes in the last 10 active games.

Part 3, impact of starter errors on projections (Champion frozen snapshots since 2026-11-14; and the three models on the
prospective games). Every projected player of a scored team-game is in one group: correct starter, correct bench, false
starter, missed starter. Per market (MIN, FGA, 3PA, FTA, PTS, REB, AST): MAE, bias, and the share of the total absolute
error; for each non-MIN market the error is split into a minutes part (proj - proj*real_min/proj_min) and a per-minute
part (the rest), which separates starter errors from minute-distribution and rate errors."""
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
sys.path.insert(0, os.path.join(ROOT, "scripts", "eval"))
from a2_audit import CFG, History  # noqa: E402
from a2_followup import DBS, main_five, real_fives  # noqa: E402
from nba_platform.db.store import Store  # noqa: E402
from nba_platform.lineups.resolve import expected_starters  # noqa: E402
from nba_platform.minutes.engine import MinutesEngine  # noqa: E402
from nba_platform.pipeline.autopilot import load_frames  # noqa: E402
from nba_platform.results.finals import final_boxes  # noqa: E402
from nba_platform.results.three_way import Model, _actual, _boot  # noqa: E402

D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")
FROM, OOS = "2026-11-14", "2026-12-02"
NOW = datetime.now(timezone.utc)
MK = ("MIN", "FGA", "3PA", "FTA", "PTS", "REB", "AST")
RULES = ["CHAMPION", "V11", "A2", "TB_CHAMP", "TB_MIN", "BLEND_0.5", "BLEND_0.7", "BLEND_0.9"]


def _r(x, k=4):
    return None if x is None else round(float(x), k)


def acc(rows, ref="A2"):
    n = len(rows)
    o = {"nba_games": len({r["gid"] for r in rows}), "team_games": n, "starter_slots": 5 * n}
    if not n:
        return o
    for k in RULES:
        o[k] = {"correct": sum(r[k] for r in rows), "accuracy": _r(sum(r[k] for r in rows) / (5 * n)), "perfect_fives": sum(r[k] == 5 for r in rows)}
        if k != ref:
            dd = defaultdict(list)
            for r in rows:
                dd[r["gid"]].append((r[k] - r[ref]) / 5)
            ci = _boot(dd)
            o[k]["diff_vs_a2_pp"] = _r(100 * np.mean([x for v in dd.values() for x in v]), 2)
            o[k]["ci95_vs_a2_pp"] = [_r(100 * x, 2) for x in ci] if ci else None
    return o


def part1(P, games, real, Mc):
    st = Store(os.path.join(D, "live", "prospective.db"))
    pos = dict(P.execute("SELECT player_id, position FROM players"))
    rows, leak, zero, ties = [], 0, Counter(), Counter()
    for d in sorted({g["date"] for g in games}):
        logs, gms = load_frames(st, d)
        if len(logs) and str(logs["game_date_et"].max()) >= d:
            leak += 1
            continue
        eng = {k: MinutesEngine(logs, gms, d, c, pos) for k, c in CFG.items()}
        for g in [x for x in games if x["date"] == d]:
            sid = Mc.snapshot_before(g["game_id"], g["tip"])
            if not sid or g["game_id"] not in real:
                continue
            ctx = json.loads(P.execute("SELECT context FROM forecast_snapshots WHERE snapshot_id=?", (sid,)).fetchone()[0])
            pj = Mc.proj(sid)[0]
            for side, tid in (("home", g["home"]), ("away", g["away"])):
                r5 = (real[g["game_id"]].get(tid) or (None,))[0]
                avail = list((ctx.get("available") or {}).get(side) or [])
                if not r5 or len(r5) != 5 or len(avail) < 5:
                    continue
                sc = {k: e.start_scores(tid, avail) for k, e in eng.items()}
                c_, a_ = sc["CHAMPION"], sc["A2"]
                mins = {p: (pj.get((p, "MIN")) or (0.0,))[0] or 0.0 for p in avail}
                fives = {k: set(expected_starters(avail, sc[k])) for k in ("CHAMPION", "V11", "A2")}
                fives["TB_CHAMP"] = set(sorted(avail, key=lambda p: (-round(a_.get(p, 0), 9), -c_.get(p, 0)))[:5])
                fives["TB_MIN"] = set(sorted(avail, key=lambda p: (-round(a_.get(p, 0), 9), -mins[p]))[:5])
                for w in (0.5, 0.7, 0.9):
                    fives[f"BLEND_{w}"] = set(sorted(avail, key=lambda p: -((1 - w) * c_.get(p, 0) + w * a_.get(p, 0)))[:5])
                row = {"gid": g["game_id"], "date": d, "team": tid, **{k: len(v & r5) for k, v in fives.items()}}
                rows.append(row)
                z = [p for p in fives["A2"] if a_.get(p, 0) == 0]
                zero["team_games"] += 1
                if z:
                    zero["team_games_with_zero_score_pick"] += 1
                    zero["zero_score_picks"] += len(z)
                    zero["zero_score_picks_real_starter"] += len(set(z) & r5)
                    zt = [p for p in fives["TB_CHAMP"] if a_.get(p, 0) == 0]
                    zero["tb_champ_zero_picks_real_starter"] += len(set(zt) & r5)
                    zero["tb_champ_zero_picks"] += len(zt)
                s = sorted((round(a_.get(p, 0), 9) for p in avail), reverse=True)
                if len(s) > 5 and s[4] == s[5]:
                    ties["tie_at_cut_zero" if s[4] == 0 else "tie_at_cut_positive"] += 1
    oos = acc([r for r in rows if r["date"] >= OOS])
    cand = {}
    for k in RULES[3:]:
        x = oos.get(k) or {}
        ci, dv = x.get("ci95_vs_a2_pp"), x.get("diff_vs_a2_pp")
        cand[k] = "INSUFFICIENT" if oos.get("nba_games", 0) < 30 else ("PROMISING" if (dv or 0) >= 1 and ci and ci[0] > 0 else "NOT_PROMISING")
    return {"leakage_dates_skipped": leak, "all": acc(rows), "discovery_lt_2026_12_02": acc([r for r in rows if r["date"] < OOS]),
            "out_of_sample_ge_2026_12_02": oos, "candidate_status": cand, "a2_zero_score_fill": dict(zero), "a2_ties_at_cut": dict(ties)}


def part2(P, games, real, H, M, first):
    out = {}
    names = dict(P.execute("SELECT player_id, full_name FROM players"))
    for k, m in M.items():
        c = Counter()
        ex = []
        for g in games:
            if g["date"] < first[:10] or g["game_id"] not in real:
                continue
            sid = m.snapshot_before(g["game_id"], g["tip"])
            if not sid:
                continue
            snap_at, ctx = m.c.execute("SELECT created_at, context FROM forecast_snapshots WHERE snapshot_id=?", (sid,)).fetchone()
            ctx = json.loads(ctx)
            played = {r[0] for r in P.execute("SELECT player_id FROM player_game_logs WHERE game_id=? AND played=1", (g["game_id"],))}
            for side, tid in (("home", g["home"]), ("away", g["away"])):
                f5 = main_five(ctx, side)
                r5 = (real[g["game_id"]].get(tid) or (None,))[0]
                if not f5 or not r5:
                    continue
                stt = ((ctx.get("statuses") or {}).get(side)) or {}
                av = set(((ctx.get("available") or {}).get(side)) or [])
                for p in f5:
                    c["projected_starters"] += 1
                    s_snap = stt.get(p)
                    r = P.execute("SELECT status, observed_at FROM injury_status WHERE game_id=? AND player_id=? AND origin='OFFICIAL' AND observed_at < ? "
                                  "ORDER BY observed_at DESC LIMIT 1", (g["game_id"], p, g["tip"])).fetchone()
                    a10 = H.active_before(p, g["date"], 10)
                    avg = float(np.mean([x[6] or 0 for x in a10])) if a10 else 0.0
                    c["not_in_available_list"] += p not in av
                    c["status_out_in_snapshot"] += s_snap == "OUT"
                    c["questionable_or_doubtful_in_snapshot"] += s_snap in ("QUESTIONABLE", "DOUBTFUL", "GTD")
                    late = bool(r and r[0] in ("OUT", "DOUBTFUL") and r[1] > snap_at)
                    c["official_out_or_doubtful_after_snapshot_before_tip"] += late
                    c["did_not_play"] += p not in played
                    c["under_10_min_last10"] += avg < 10
                    c["no_start_last5"] += sum(x[4] or 0 for x in a10[-5:]) == 0
                    if (p not in played or avg < 10 or late) and len(ex) < 25:
                        ex.append({"date": g["date"], "player": names.get(p, p), "real_starter": p in r5, "status_snapshot": s_snap,
                                   "official_pre_tip": r[0] if r else None, "played": p in played, "avg_min_last10": _r(avg, 1)})
        out[k] = {"counts": dict(c), "examples": ex}
    return out


def _impact_rows(m, games, real, boxes, first=None):
    """per player: group, market -> (proj, real), proj_min, real_min"""
    rows = []
    for g in games:
        if first and g["date"] < first[:10]:
            continue
        gid = g["game_id"]
        if gid not in real or gid not in boxes:
            continue
        sid = m.snapshot_before(gid, g["tip"])
        if not sid:
            continue
        ctx = json.loads(m.c.execute("SELECT context FROM forecast_snapshots WHERE snapshot_id=?", (sid,)).fetchone()[0])
        pj, team = m.proj(sid)
        box = {}
        for sd in ("homeTeam", "awayTeam"):
            for p in boxes[gid][sd]["players"]:
                box[f"P{p['personId']}"] = (str(p.get("played")) == "1", p.get("statistics") or {})
        for side, tid in (("home", g["home"]), ("away", g["away"])):
            f5 = main_five(ctx, side)
            r5 = (real[gid].get(tid) or (None,))[0]
            if not f5 or not r5 or len(r5) != 5:
                continue
            conf = bool((ctx.get("confirmed_starters") or {}).get(side))
            for pid in {p for p, t in team.items() if t == tid}:
                if pid not in box:
                    continue
                pl, st = box[pid]
                grp = ("CORRECT_STARTER" if pid in r5 else "FALSE_STARTER") if pid in f5 else ("MISSED_STARTER" if pid in r5 else "CORRECT_BENCH")
                vals = {}
                for mk in MK:
                    if (pid, mk) not in pj or pj[(pid, mk)][0] is None:
                        continue
                    a = _actual(st, mk) if pl else 0.0
                    if a is None:
                        continue
                    vals[mk] = (pj[(pid, mk)][0], a)
                if "MIN" in vals:
                    rows.append({"gid": gid, "group": grp, "confirmed": conf, "v": vals})
    return rows


def impact(rows):
    out = {"player_games": len(rows), "by_group_n": dict(Counter(r["group"] for r in rows))}
    for mk in MK:
        tot = sum(abs(r["v"][mk][0] - r["v"][mk][1]) for r in rows if mk in r["v"])
        o = {}
        for grp in ("CORRECT_STARTER", "CORRECT_BENCH", "FALSE_STARTER", "MISSED_STARTER"):
            rr = [r for r in rows if r["group"] == grp and mk in r["v"]]
            if not rr:
                continue
            e = np.array([r["v"][mk][0] - r["v"][mk][1] for r in rr])
            x = {"n": len(rr), "mae": _r(np.abs(e).mean(), 3), "bias": _r(e.mean(), 3), "share_of_total_abs_error": _r(np.abs(e).sum() / tot, 4) if tot else None}
            if mk != "MIN":
                mp, rp = [], []
                for r in rr:
                    pm, am = r["v"]["MIN"]
                    p, a = r["v"][mk]
                    if pm and pm > 0.5:
                        cf = p * am / pm
                        mp.append(abs(p - cf))
                        rp.append(abs(cf - a))
                x["mae_minutes_part"] = _r(np.mean(mp), 3) if mp else None
                x["mae_if_minutes_exact"] = _r(np.mean(rp), 3) if rp else None
            o[grp] = x
        wrong = sum(o.get(g, {}).get("share_of_total_abs_error") or 0 for g in ("FALSE_STARTER", "MISSED_STARTER"))
        o["share_from_starter_errors"] = _r(wrong, 4)
        out[mk] = o
    return out


def main(path):
    P = sqlite3.connect(f"file:{os.path.join(D, 'live', 'prospective.db')}?mode=ro", uri=True)
    games = [dict(zip(("game_id", "date", "tip", "home", "away"), r)) for r in P.execute(
        "SELECT game_id, game_date_et, tip_utc, home_team_id, away_team_id FROM games WHERE game_date_et >= ? AND tip_utc < ? ORDER BY tip_utc",
        (FROM, NOW.isoformat()))]
    real, boxes, H = real_fives(D), final_boxes(D), History(P)
    M = {k: Model(sqlite3.connect(f"file:{os.path.join(D, 'live', f)}?mode=ro", uri=True)) for k, f in DBS.items()}
    first = min(s[0][0] for s in M["A2"].snaps.values() if s)
    res = {"generated_at": NOW.isoformat(timespec="seconds"), "part1_replay_tiebreak": part1(P, games, real, M["CHAMPION"]),
           "part2_availability_prospective": part2(P, games, real, H, M, first)}
    hist = _impact_rows(M["CHAMPION"], games, real, boxes)
    res["part3_impact"] = {"champion_since_2026_11_14_projected_only": impact([r for r in hist if not r["confirmed"]]),
                           "champion_since_2026_11_14_all": impact(hist),
                           "prospective_by_model": {k: impact([r for r in _impact_rows(m, games, real, boxes, first) if not r["confirmed"]])
                                                    for k, m in M.items()}}
    json.dump(res, open(path, "w"), indent=1, default=str)
    print(json.dumps(res, indent=1, default=str)[:6000])


if __name__ == "__main__":
    os.makedirs(os.path.dirname(os.path.abspath(sys.argv[1])), exist_ok=True)
    main(sys.argv[1])
