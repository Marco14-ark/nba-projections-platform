"""V41 follow-up of STACK_V16_A2_STARTERS (read-only, descriptive). Changes nothing: not A2, not its pre-registered test
(a2_compare.py stays the only verdict), not the Champion, V11 or any snapshot.

  python scripts/eval/a2_followup.py OUT.json            tracking only (every cycle; published as a2_tracking.json)
  python scripts/eval/a2_followup.py OUT.json --full     + replay accounting, starter-change cases, research rule

TRACKING. Every NBA game since A2's first snapshot whose tip has passed is EVALUATED, PENDING (result not settled yet) or
EXCLUDED, each with its cause. Champion, V11 and A2 are scored on their OWN last snapshot created before tip, on the same
games and the same players: starters correct, perfect fives (a perfect five is per TEAM-game, so an NBA game gives two),
MIN, FGA, 3PA, FTA and PTS mean |error| and bias, 80% interval coverage (p10-p90) and P(DNP) calibration (Brier and
bins). Primary sample = team-games without a confirmed five in the Champion's snapshot (same as a2_compare). Every CI is
a bootstrap over NBA games (both teams' players of a game are one unit).

FULL (research-audit 'a2_followup'):
  * replay accounting: numerators and denominators of the V41/A2-audit replay;
  * starter-change cases where A2 was wrong (frozen prospective snapshots and the replay), in the user's five classes,
    with what was knowable BEFORE TIP only (rows timestamped before tip: official injury report, Highlightly pregame five,
    confirmed five, previous team game in the logs). The post-game box only says which prediction was wrong;
  * research rule R_STREAK, written down before running it, never integrated anywhere:
      five = available players who started BOTH of the team's last two games, then the rest by A2's score.
      Worth a future prospective test only if, on games from 2026-12-02 on (not used to find A2), it beats A2 by >= 1 pp
      with a game-clustered CI above 0 on >= 30 NBA games; with fewer games it is INSUFFICIENT; otherwise dropped."""
from __future__ import annotations

import json
import os
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts", "eval"))
from starters_audit import official, provider_postgame  # noqa: E402
from nba_platform.results.finals import final_boxes  # noqa: E402
from nba_platform.results.three_way import Model, _actual, _boot  # noqa: E402

D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")
DBS = {"CHAMPION": "prospective.db", "V11": "shadow_STACK_V11_STARTERS.db", "A2": "shadow_STACK_V16_A2_STARTERS.db"}
MKTS = ("MIN", "FGA", "3PA", "FTA", "PTS")
SETTLE_H = 36            # a game without a usable result this long after tip is EXCLUDED (cause given), before that PENDING
OOS_FROM = "2026-12-02"  # first date not used to find A2
NOW = datetime.now(timezone.utc)


def _r(x, k=4):
    return None if x is None else round(float(x), k)


def main_five(ctx, side):
    sc = (ctx.get("scenarios") or {}).get(side) or []
    if not sc:
        return None
    with_p = [s for s in sc if s.get("prob") is not None]
    s = max(with_p, key=lambda s: s["prob"]) if with_p else sc[0]
    return set(s.get("starters") or [])


def real_fives(D):
    off, post = official(D), provider_postgame(D)
    out = {}
    for gid, g in off.items():
        out[gid] = {tid: (v["starters"], "NBA oficial") for tid, v in g.items()}
    for gid, g in post.items():
        if gid not in out:
            out[gid] = {tid: (s, "Highlightly post-partido") for tid, s in g.items()}
    return out


def _pdnp(c, sid, lab):
    return {pid: p for pid, p in c.execute("SELECT player_id, p_dnp FROM minutes_forecasts WHERE snapshot_id=? AND scenario=?", (sid, lab))
            if p is not None}


def tracking(D=D):
    M = {}
    for k, f in DBS.items():
        p = os.path.join(D, "live", f)
        if not os.path.exists(p):
            return {"status": "PENDING", "reason": f"sin base de datos {k}"}
        M[k] = Model(sqlite3.connect(f"file:{p}?mode=ro", uri=True))
    first = min((s[0][0] for s in M["A2"].snaps.values() if s), default=None)
    if not first:
        return {"status": "PENDING", "reason": "A2 sin snapshots"}
    P = M["CHAMPION"].c
    games = [dict(zip(("game_id", "date", "tip", "home", "away", "status"), r)) for r in P.execute(
        "SELECT game_id, game_date_et, tip_utc, home_team_id, away_team_id, status FROM games WHERE game_date_et >= ? AND tip_utc < ? ORDER BY tip_utc",
        (first[:10], NOW.isoformat()))]
    real, boxes = real_fives(D), final_boxes(D)
    inv = {"EVALUATED": [], "PENDING": [], "EXCLUDED": []}
    tg_rows, tg_excl = [], Counter()
    err = {mk: {k: defaultdict(list) for k in DBS} for mk in MKTS}          # |error| per game per model (same players)
    bias = {mk: {k: [] for k in DBS} for mk in MKTS}
    cover = {mk: {k: [0, 0] for k in DBS} for mk in MKTS}
    dnp = {k: [] for k in DBS}
    lead = {k: [] for k in DBS}
    for g in games:
        gid = g["game_id"]
        sids = {k: m.snapshot_before(gid, g["tip"]) for k, m in M.items()}
        miss = [k for k, s in sids.items() if not s]
        if miss:
            inv["EXCLUDED"].append({"game_id": gid, "date": g["date"], "cause": "SIN_SNAPSHOT_PREGAME_" + "_".join(miss)})
            continue
        age_h = (NOW - datetime.fromisoformat(g["tip"].replace("Z", "+00:00"))).total_seconds() / 3600
        if gid not in real or gid not in boxes:
            what = "SIN_TITULARES_REALES" if gid not in real else "SIN_BOX_FINAL"
            if age_h < SETTLE_H:
                inv["PENDING"].append({"game_id": gid, "date": g["date"], "cause": what + "_TODAVIA", "hours_since_tip": _r(age_h, 1)})
            else:
                inv["EXCLUDED"].append({"game_id": gid, "date": g["date"], "cause": what + f"_TRAS_{SETTLE_H}H"})
            continue
        inv["EVALUATED"].append({"game_id": gid, "date": g["date"]})
        ctx = {k: json.loads(M[k].c.execute("SELECT context, created_at FROM forecast_snapshots WHERE snapshot_id=?", (s,)).fetchone()[0])
               for k, s in sids.items()}
        for k, s in sids.items():
            ca = M[k].c.execute("SELECT created_at FROM forecast_snapshots WHERE snapshot_id=?", (s,)).fetchone()[0]
            lead[k].append((datetime.fromisoformat(g["tip"].replace("Z", "+00:00")) - datetime.fromisoformat(ca)).total_seconds() / 60)
        for side, tid in (("home", g["home"]), ("away", g["away"])):
            r5 = (real[gid].get(tid) or (None,))[0]
            if not r5 or len(r5) != 5:
                tg_excl["QUINTETO_REAL_INCOMPLETO"] += 1
                continue
            fives = {k: main_five(ctx[k], side) for k in DBS}
            if not all(fives.values()):
                tg_excl["SIN_QUINTETO_PROYECTADO"] += 1
                continue
            conf = bool((ctx["CHAMPION"].get("confirmed_starters") or {}).get(side))
            tg_rows.append({"gid": gid, "date": g["date"], "team": tid, "confirmed": conf, **{k: len(fives[k] & r5) for k in DBS}})
        pj = {k: M[k].proj(s)[0] for k, s in sids.items()}
        pd = {k: _pdnp(M[k].c, s, M[k].label(s)) for k, s in sids.items()}
        b = boxes[gid]
        played = set()
        for sd in ("homeTeam", "awayTeam"):
            for p in b[sd]["players"]:
                pid, st = f"P{p['personId']}", p.get("statistics") or {}
                if str(p.get("played")) != "1":
                    continue
                played.add(pid)
                for mk in MKTS:
                    a = _actual(st, mk)
                    if a is None or not all((pid, mk) in pj[k] and pj[k][(pid, mk)][0] is not None for k in DBS):
                        continue
                    for k in DBS:
                        m, lo, hi = pj[k][(pid, mk)]
                        err[mk][k][gid].append(abs(m - a))
                        bias[mk][k].append(m - a)
                        if lo is not None and hi is not None:
                            cover[mk][k][0] += lo <= a <= hi
                            cover[mk][k][1] += 1
        common = set.intersection(*[set(v) for v in pd.values()])
        for pid in common:
            for k in DBS:
                dnp[k].append((pd[k][pid], 0 if pid in played else 1))

    def starters(rows):
        n = len(rows)
        out = {"nba_games": len({r["gid"] for r in rows}), "team_games": n, "starter_slots": 5 * n}
        if not n:
            return out
        for k in DBS:
            out[k] = {"correct": sum(r[k] for r in rows), "accuracy": _r(sum(r[k] for r in rows) / (5 * n)),
                      "perfect_fives": sum(r[k] == 5 for r in rows),
                      "games_both_fives_perfect": sum(1 for gid in {r["gid"] for r in rows}
                                                      if all(r[k] == 5 for r in rows if r["gid"] == gid) and sum(1 for r in rows if r["gid"] == gid) == 2)}
            if k != "CHAMPION":
                d = defaultdict(list)
                for r in rows:
                    d[r["gid"]].append((r[k] - r["CHAMPION"]) / 5)
                out[k]["diff_vs_champion_pp"] = _r(100 * np.mean([x for v in d.values() for x in v]), 2)
                ci = _boot(d)
                out[k]["ci95_pp_by_game"] = [_r(100 * x, 2) for x in ci] if ci else None
        return out

    def proj_metrics():
        out = {}
        for mk in MKTS:
            o = {"n_player_games": sum(len(v) for v in err[mk]["CHAMPION"].values())}
            for k in DBS:
                vals = [x for v in err[mk][k].values() for x in v]
                o[k] = {"mae": _r(np.mean(vals), 3) if vals else None, "bias": _r(np.mean(bias[mk][k]), 3) if bias[mk][k] else None,
                        "cover80": _r(cover[mk][k][0] / cover[mk][k][1], 3) if cover[mk][k][1] else None}
                if k != "CHAMPION" and vals:
                    dd = {g: [a - c for a, c in zip(err[mk][k][g], err[mk]["CHAMPION"][g])] for g in err[mk][k]}
                    o[k]["mae_diff_vs_champion"] = _r(np.mean([x for v in dd.values() for x in v]), 3)
                    o[k]["ci95_by_game"] = _boot(dd)
            out[mk] = o
        return out

    def calib():
        out = {}
        for k, v in dnp.items():
            if not v:
                continue
            p, y = np.array([a for a, _ in v], float), np.array([b for _, b in v], float)
            bins = []
            for lo, hi in ((0, .1), (.1, .3), (.3, .6), (.6, 1.01)):
                m = (p >= lo) & (p < hi)
                if m.any():
                    bins.append({"band": f"{lo:.1f}-{min(hi, 1):.1f}", "n": int(m.sum()), "mean_p": _r(p[m].mean(), 3), "observed": _r(y[m].mean(), 3)})
            out[k] = {"n": len(v), "brier": _r(np.mean((p - y) ** 2), 4), "mean_p": _r(p.mean(), 3), "observed": _r(y.mean(), 3), "bins": bins}
        return out

    ex = Counter(e["cause"] for e in inv["EXCLUDED"])
    pe = Counter(e["cause"] for e in inv["PENDING"])
    return {"generated_at": NOW.isoformat(timespec="seconds"), "since": first,
            "note": ("Descriptivo. El único veredicto es a2_compare.json (criterio prerregistrado). Un quinteto exacto se cuenta "
                     "por partido-equipo: cada partido NBA aporta dos. Los IC agrupan por partido NBA."),
            "inventory": {"games_with_tip_passed": len(games), "evaluated": len(inv["EVALUATED"]), "pending": len(inv["PENDING"]),
                          "excluded": len(inv["EXCLUDED"]), "pending_by_cause": dict(pe), "excluded_by_cause": dict(ex),
                          "team_games_excluded_by_cause": dict(tg_excl), "pending_games": inv["PENDING"], "excluded_games": inv["EXCLUDED"]},
            "snapshot_minutes_before_tip": {k: {"median": _r(np.median(v), 1), "min": _r(min(v), 1)} for k, v in lead.items() if v},
            "starters_projected_only": starters([r for r in tg_rows if not r["confirmed"]]),
            "starters_all": starters(tg_rows),
            "projections_same_players": proj_metrics(),
            "p_dnp_calibration": calib()}


# ------------------------------------------------------------------------------------------------ full audit only
def _status_before(P, gid, pid, t):
    r = P.execute("SELECT status, observed_at FROM injury_status WHERE game_id=? AND player_id=? AND origin='OFFICIAL' AND observed_at < ? "
                  "ORDER BY observed_at DESC LIMIT 1", (gid, pid, t)).fetchone()
    return (r[0], r[1]) if r else (None, None)


def _hl_pregame(D):
    p = os.path.join(D, "odds", "lineups.db")
    out = defaultdict(list)
    if not os.path.exists(p):
        return out
    c = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
    try:
        for gid, tid, at, mtt, st, n, nu in c.execute("SELECT game_id, team_id, observed_at, minutes_to_tip, starters, n_starters, n_unidentified "
                                                      "FROM obs WHERE phase='PREGAME' ORDER BY observed_at"):
            out[(gid, int(tid))].append((at, mtt, set(json.loads(st or "[]")), n, nu))
    except sqlite3.Error:
        pass
    return out


def change_cases(P, H, gid, tid, d, tip, snap_at, pred, real, played, hl):
    """A2's wrong starters in the user's five classes, plus what was knowable before tip (never after)."""
    prev = H.prev_team_game(tid, d)
    out = []
    def a(p, n):
        return H.active_before(p, d, n)
    returning = {p for p in real if prev and not H.played_in(p, prev) and sum(r[4] or 0 for r in a(p, 5)) >= 3}
    hl_rows = [x for x in hl.get((gid, tid), []) if x[0] < tip]
    hl_last = hl_rows[-1] if hl_rows else None
    conf = P.execute("SELECT MIN(observed_at) FROM lineup_snapshots WHERE game_id=? AND team_id=? AND state='CONFIRMED' AND observed_at < ?",
                     (gid, tid, tip)).fetchone()[0]
    for p in sorted((pred - real) | (real - pred)):
        missed = p in real
        a10, a5 = a(p, 10), a(p, 5)
        s5, s10 = sum(r[4] or 0 for r in a5), sum(r[4] or 0 for r in a10)
        avg = float(np.mean([r[6] or 0 for r in a10])) if a10 else 0.0
        if missed:
            if p in returning:
                cls = "REGRESO_DE_LESION"
            elif s5 <= 1 and avg >= 20:
                cls = "SUPLENTE_IMPORTANTE_INICIA"
            elif s10 == 0:
                cls = "PRIMERA_TITULARIDAD"
            else:
                cls = "CAMBIO_DEL_ENTRENADOR"
        else:
            if p not in played:
                cls = "BAJA_DE_ULTIMA_HORA"
            elif returning - pred:
                cls = "REGRESO_DE_LESION"          # the temporary starter displaced by a return
            else:
                cls = "CAMBIO_DEL_ENTRENADOR"
        st, st_at = _status_before(P, gid, p, tip)
        prev_out = None
        if prev:
            r = P.execute("SELECT status FROM injury_status WHERE game_id=? AND player_id=? AND origin='OFFICIAL' ORDER BY observed_at DESC LIMIT 1",
                          (prev, p)).fetchone()
            prev_out = r[0] if r else None
        signals = []
        if st and st_at and st_at < tip:
            if not missed and st in ("OUT", "DOUBTFUL", "QUESTIONABLE", "GTD", "SUSPENDED", "REST", "NOT_WITH_TEAM"):
                signals.append("REPORTE_OFICIAL_" + ("ANTES" if st_at <= snap_at else "DESPUES") + "_DEL_SNAPSHOT")
            if missed and st in ("AVAILABLE", "PROBABLE"):
                signals.append("REPORTE_OFICIAL_LO_DA_DISPONIBLE")
        if missed and cls == "REGRESO_DE_LESION" and prev_out == "OUT":
            signals.append("FALTO_EL_PARTIDO_ANTERIOR_(LOGS)")
        if hl_last and hl_last[3] == 5 and hl_last[4] == 0:
            hit = (p in hl_last[2]) if missed else (p not in hl_last[2])
            if hit:
                signals.append("HIGHLIGHTLY_PREGAME_" + ("ANTES" if hl_last[0] <= snap_at else "DESPUES") + "_DEL_SNAPSHOT")
        if conf:
            signals.append("QUINTETO_CONFIRMADO_ANTES_DEL_INICIO")
        out.append({"game_id": gid, "date": d, "team": tid, "player_id": p, "kind": "OMITIDO" if missed else "TITULAR_FALSO", "class": cls,
                    "starts_last5": s5, "avg_min_last10": _r(avg, 1), "status_pre_tip": st, "status_seen_at": st_at,
                    "highlightly_minutes_to_tip": hl_last[1] if hl_last else None, "signals_before_tip": signals})
    return out


def _sum_cases(cases):
    out = {}
    for cls in sorted({c["class"] for c in cases}):
        cc = [c for c in cases if c["class"] == cls]
        sig = Counter(s for c in cc for s in (c["signals_before_tip"] or ["NINGUNA"]))
        out[cls] = {"n": len(cc), "with_any_pregame_signal": sum(1 for c in cc if c["signals_before_tip"]), "signals": dict(sig)}
    return out


def full(D, base):
    from a2_audit import CFG, History  # noqa: E402
    from nba_platform.db.store import Store  # noqa: E402
    from nba_platform.lineups.resolve import expected_starters  # noqa: E402
    from nba_platform.minutes.engine import MinutesEngine  # noqa: E402
    from nba_platform.pipeline.autopilot import load_frames  # noqa: E402
    P = sqlite3.connect(f"file:{os.path.join(D, 'live', 'prospective.db')}?mode=ro", uri=True)
    H = History(P)
    hl = _hl_pregame(D)
    real = real_fives(D)
    played = defaultdict(set)
    for gid, pid in P.execute("SELECT game_id, player_id FROM player_game_logs WHERE played=1 AND game_date_et >= '2026-11-14'"):
        played[gid].add(pid)
    names = dict(P.execute("SELECT player_id, full_name FROM players"))
    games = [dict(zip(("game_id", "date", "tip", "home", "away"), r)) for r in P.execute(
        "SELECT game_id, game_date_et, tip_utc, home_team_id, away_team_id FROM games WHERE game_date_et >= '2026-11-14' AND tip_utc < ? ORDER BY tip_utc",
        (NOW.isoformat(),))]
    Mc = Model(P)
    # 1) replay: same inputs, the three configs + research rule R_STREAK; accounting with numerators/denominators
    st = Store(os.path.join(D, "live", "prospective.db"))
    rows, cases_replay, leak = [], [], 0
    for d in sorted({g["date"] for g in games}):
        logs, gms = load_frames(st, d)
        if len(logs) and str(logs["game_date_et"].max()) >= d:
            leak += 1
            continue
        eng = {k: MinutesEngine(logs, gms, d, c, dict(P.execute("SELECT player_id, position FROM players"))) for k, c in CFG.items()}
        for g in [x for x in games if x["date"] == d]:
            sid = Mc.snapshot_before(g["game_id"], g["tip"])
            if not sid or g["game_id"] not in real:
                continue
            snap_at, ctx = P.execute("SELECT created_at, context FROM forecast_snapshots WHERE snapshot_id=?", (sid,)).fetchone()
            ctx = json.loads(ctx)
            prevs = {}
            for side, tid in (("home", g["home"]), ("away", g["away"])):
                r5 = (real[g["game_id"]].get(tid) or (None,))[0]
                avail = list((ctx.get("available") or {}).get(side) or [])
                if not r5 or len(r5) != 5 or len(avail) < 5:
                    continue
                row = {"gid": g["game_id"], "date": d, "team": tid}
                sc_a2 = None
                for k, e in eng.items():
                    sc = e.start_scores(tid, avail)
                    five = set(expected_starters(avail, sc))
                    row[k] = len(five & r5)
                    if k == "A2":
                        sc_a2 = sc
                        cases_replay += change_cases(P, H, g["game_id"], tid, d, g["tip"], snap_at, five, r5, played[g["game_id"]], hl)
                tg = [x for x in H.team_games.get(tid, []) if x[0] < d][-2:]
                streak = [p for p in avail if len(tg) == 2 and all(any(r[2] == gg and r[4] and r[5] for r in H.rows.get(p, [])) for _, gg in tg)]
                rest = sorted([p for p in avail if p not in streak], key=lambda p: -sc_a2.get(p, 0))
                rs = set((sorted(streak, key=lambda p: -sc_a2.get(p, 0)) + rest)[:5])
                row["R_STREAK"] = len(rs & r5)
                rows.append(row)

    def acc(rr, models):
        n = len(rr)
        o = {"nba_games": len({r["gid"] for r in rr}), "team_games": n, "starter_slots": 5 * n}
        for k in models:
            if not n:
                break
            o[k] = {"correct": sum(r[k] for r in rr), "accuracy": _r(sum(r[k] for r in rr) / (5 * n)), "perfect_fives": sum(r[k] == 5 for r in rr)}
            for refk in ("CHAMPION", "A2"):
                if k == refk or (refk == "A2" and k != "R_STREAK"):
                    continue
                dd = defaultdict(list)
                for r in rr:
                    dd[r["gid"]].append((r[k] - r[refk]) / 5)
                ci = _boot(dd)
                o[k][f"diff_vs_{refk.lower()}_pp"] = _r(100 * np.mean([x for v in dd.values() for x in v]), 2)
                o[k][f"ci95_vs_{refk.lower()}_pp"] = [_r(100 * x, 2) for x in ci] if ci else None
        return o
    models = ["CHAMPION", "V11", "A2", "R_STREAK"]
    oos = [r for r in rows if r["date"] >= OOS_FROM]
    rs_oos = acc(oos, models)
    ng = rs_oos.get("nba_games", 0)
    ci = (rs_oos.get("R_STREAK") or {}).get("ci95_vs_a2_pp")
    dv = (rs_oos.get("R_STREAK") or {}).get("diff_vs_a2_pp")
    verdict = ("INSUFFICIENT" if ng < 30 else ("PROMISING" if (dv or 0) >= 1 and ci and ci[0] > 0 else "DROP"))
    # 2) A2's own frozen prospective snapshots: its wrong starters with what was knowable before tip
    A = Model(sqlite3.connect(f"file:{os.path.join(D, 'live', DBS['A2'])}?mode=ro", uri=True))
    cases_pro = []
    for g in games:
        if g["date"] < (base.get("since") or "9")[:10] or g["game_id"] not in real:
            continue
        sid = A.snapshot_before(g["game_id"], g["tip"])
        csid = Mc.snapshot_before(g["game_id"], g["tip"])
        if not sid or not csid:
            continue
        snap_at, ctx = A.c.execute("SELECT created_at, context FROM forecast_snapshots WHERE snapshot_id=?", (sid,)).fetchone()
        ctx = json.loads(ctx)
        cctx = json.loads(P.execute("SELECT context FROM forecast_snapshots WHERE snapshot_id=?", (csid,)).fetchone()[0])
        for side, tid in (("home", g["home"]), ("away", g["away"])):
            r5 = (real[g["game_id"]].get(tid) or (None,))[0]
            f5 = main_five(ctx, side)
            if not r5 or len(r5) != 5 or not f5 or (cctx.get("confirmed_starters") or {}).get(side):
                continue
            cases_pro += change_cases(P, H, g["game_id"], tid, g["date"], g["tip"], snap_at, f5, r5, played[g["game_id"]], hl)
    for c in cases_pro + cases_replay:
        c["player"] = names.get(c["player_id"], c["player_id"])
    hl_cov = Counter()
    for g in [x for x in games if x["date"] >= OOS_FROM]:
        for tid in (g["home"], g["away"]):
            rr = [x for x in hl.get((g["game_id"], tid), []) if x[0] < g["tip"]]
            hl_cov["team_games"] += 1
            hl_cov["with_pregame_report"] += bool(rr)
            hl_cov["with_complete_identified_five"] += any(x[3] == 5 and x[4] == 0 for x in rr)
    return {"replay_accounting": {"leakage_dates_skipped": leak, "all_dates": acc(rows, models),
                                  "discovery_period_lt_2026_12_02": acc([r for r in rows if r["date"] < OOS_FROM], models),
                                  "out_of_sample_ge_2026_12_02": rs_oos},
            "r_streak_research": {"verdict": verdict, "rule": "titulares de los dos últimos partidos del equipo primero; luego puntuación A2",
                                  "integrated": False},
            "change_cases_a2_prospective": {"summary": _sum_cases(cases_pro), "cases": cases_pro[:60]},
            "change_cases_a2_replay": {"summary": _sum_cases(cases_replay), "examples": cases_replay[:40]},
            "highlightly_pregame_coverage_since_2026_12_02": dict(hl_cov)}


if __name__ == "__main__":
    res = tracking()
    if "--full" in sys.argv:
        res["full"] = full(D, res)
    os.makedirs(os.path.dirname(os.path.abspath(sys.argv[1])), exist_ok=True)
    json.dump(res, open(sys.argv[1], "w"), indent=1, default=str)
    print(json.dumps(res, indent=1, default=str)[:12000])
