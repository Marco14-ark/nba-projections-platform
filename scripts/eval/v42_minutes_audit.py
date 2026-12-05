"""V42 minutes and participation diagnosis (read-only; research-audit 'v42'). Changes no model, snapshot or publication.

Unit: one Champion forecast per player-game = the Champion's LAST snapshot created before tip, published scenario label
(same rows the page and the evaluations use). Population: every player in that snapshot's minutes_forecasts (OUT players
are excluded by the engine before simulation, so they are never in it). Truth: player_game_logs (official box, or a
Highlightly box verified against the official five). Pregame features use only logs with dates strictly before the game,
injury rows observed before tip, and the snapshot's own context. Post-game facts (fouls, final margin, overtime, who
was inactive) are used ONLY to classify the error after the fact, never as inputs.

Sections
  A  MIN error by pregame player type x starter classification (share of total |error|)
  B  correctly classified starters: over/under projections and in-game events
  C  calibration of the projected mean by projected-minutes band (unconditional and given played)
  D  predictable vs unpredictable: error in games with in-game events vs clean games; noise floor (pregame SD of the
     player's own recent minutes)
  E  team coherence: projected team total vs real total; per team-game sum of errors
  F  rotation changes (pregame flags): starter out, important return, five changed, new rotation player, blowout risk
  G  P(DNP): what the model's p_dnp means (active player gets 0 minutes in the simulation) vs what was observed,
     with the same population; observed DNP split into official inactive / not played without an official OUT /
     not in the box; by status group and role
  H  opportunities: MAE of FGA, 3PA, FTA, PTS, REB, AST (and MIN) at three levels: model; participation known (the
     model's minutes given played, scaled by 1/(1-p_dnp), 0 if not played); minutes exact (rate kept). What remains is
     per-minute rate error."""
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
from a2_followup import main_five  # noqa: E402
from nba_platform.results.three_way import Model, _boot  # noqa: E402

D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")
NOW = datetime.now(timezone.utc)
STATS = {"FGA": "fga", "3PA": "fg3a", "FTA": "fta", "PTS": "pts", "REB": "reb", "AST": "ast"}
DOUBT = ("QUESTIONABLE", "DOUBTFUL", "GTD")


def _r(x, k=3):
    return None if x is None or (isinstance(x, float) and np.isnan(x)) else round(float(x), k)


def load(D=D):
    P = sqlite3.connect(f"file:{os.path.join(D, 'live', 'prospective.db')}?mode=ro", uri=True)
    M = Model(P)
    logs = defaultdict(dict)          # game -> player -> row
    hist = defaultdict(list)          # player -> [(date, gid, tid, played, minutes, started, inactive)]
    team_games = defaultdict(list)    # team -> [(date, gid)]
    for r in P.execute("SELECT game_id, player_id, team_id, game_date_et, started, played, minutes, not_playing_reason, "
                       "pts, reb, ast, fg3a, fga, fta, pf FROM player_game_logs WHERE game_date_et >= '2026-09-01' ORDER BY game_date_et"):
        gid, pid, tid, d, st, pl, mn, npr = r[:8]
        logs[gid][pid] = {"tid": tid, "started": st, "played": pl, "min": mn or 0.0, "npr": npr or "",
                          "pts": r[8], "reb": r[9], "ast": r[10], "fg3a": r[11], "fga": r[12], "fta": r[13], "pf": r[14]}
        hist[pid].append((d, gid, tid, pl, mn or 0.0, st, str(npr or "").upper().startswith("INACTIVE")))
    seen = set()
    for pid, h in hist.items():
        for d, gid, tid, *_ in h:
            if (tid, gid) not in seen:
                seen.add((tid, gid))
                team_games[tid].append((d, gid))
    for t in team_games:
        team_games[t].sort()
    games = [dict(zip(("gid", "date", "tip", "home", "away", "hs", "as_", "periods"), r)) for r in P.execute(
        "SELECT game_id, game_date_et, tip_utc, home_team_id, away_team_id, home_score, away_score, periods FROM games "
        "WHERE tip_utc < ? ORDER BY tip_utc", (NOW.isoformat(),))]
    return P, M, logs, hist, team_games, games


def pre_features(hist, team_games, pid, tid, d):
    h = [x for x in hist.get(pid, []) if x[0] < d]
    played = [x for x in h if x[3]]
    last10 = played[-10:]
    avg10 = float(np.mean([x[4] for x in last10])) if last10 else 0.0
    sd10 = float(np.std([x[4] for x in last10], ddof=1)) if len(last10) >= 4 else None
    active = [x for x in h if not x[6]]
    starts5 = sum(x[5] for x in active[-5:])
    # games of this team since the player's last active game for it (pregame absence streak)
    last_active = max((x[0] for x in h if x[2] == tid and not x[6]), default=None)   # active (dressed), played or not
    streak = None
    if last_active:
        streak = sum(1 for dd, _ in team_games.get(tid, []) if last_active < dd < d)
    pre_avg = float(np.mean([x[4] for x in played[-5:]])) if played else 0.0
    return {"avg10": avg10, "sd10": sd10, "starts5": starts5, "streak": streak, "pre_avg5": pre_avg, "n_played": len(played)}


POP = {"label": Counter(), "uncertain_players": 0, "uncertain_in_published_minutes": 0, "uncertain_played": 0, "uncertain_status": Counter()}
AUTO = []


def build(D=D):
    P, M, logs, hist, team_games, games = load(D)
    rows, teams = [], []
    for g in games:
        gid = g["gid"]
        if gid not in logs:
            continue
        sid = M.snapshot_before(gid, g["tip"])
        if not sid:
            continue
        snap_at, ctx = P.execute("SELECT created_at, context FROM forecast_snapshots WHERE snapshot_id=?", (sid,)).fetchone()
        ctx = json.loads(ctx)
        lab = M.label(sid)
        mf = {r[0]: r[1:] for r in P.execute("SELECT player_id, team_id, mean, p10, p90, p_dnp, role_tier FROM minutes_forecasts "
                                             "WHERE snapshot_id=? AND scenario=?", (sid, lab))}
        pj = M.proj(sid)[0]
        margin_pre = None
        gm = P.execute("SELECT payload FROM game_market_forecasts WHERE snapshot_id=?", (sid,)).fetchone()
        if gm:
            try:
                pl = json.loads(gm[0])
                blk = pl.get(lab) or pl.get("MIX") or next(iter(pl.values()))
                margin_pre = ((blk.get("markets") or {}).get("margin") or {}).get("mean")
            except (ValueError, AttributeError, StopIteration):
                pass
        final_margin = (g["hs"] - g["as_"]) if g["hs"] is not None and g["as_"] is not None else None
        ot = max(0, (g["periods"] or 4) - 4)
        last_check = P.execute("SELECT MAX(started_at) FROM job_runs WHERE job=? AND started_at < ? AND status IN ('OK','SKIPPED')",
                               (f"refresh:{gid}", g["tip"])).fetchone()[0]
        wins = sorted({r[0].split(":")[1] for r in P.execute("SELECT job_id FROM job_runs WHERE job=? AND started_at < ?", (f"refresh:{gid}", g["tip"]))})
        tipdt = datetime.fromisoformat(g["tip"].replace("Z", "+00:00"))
        lead = lambda t: (tipdt - datetime.fromisoformat(t.replace("Z", "+00:00"))).total_seconds() / 60 if t else None
        news_after_check = P.execute("SELECT COUNT(DISTINCT player_id), MIN(observed_at) FROM injury_status WHERE game_id=? AND origin='OFFICIAL' "
                                     "AND observed_at > ? AND observed_at < ?", (gid, last_check or snap_at, g["tip"])).fetchone()
        news_after_snap = P.execute("SELECT COUNT(DISTINCT player_id) FROM injury_status WHERE game_id=? AND origin='OFFICIAL' "
                                    "AND observed_at > ? AND observed_at < ?", (gid, snap_at, g["tip"])).fetchone()[0]
        AUTO.append({"gid": gid, "date": g["date"], "snapshot_lead_min": lead(snap_at), "last_check_lead_min": lead(last_check),
                     "windows": wins, "official_rows_after_last_check": news_after_check[0], "first_after_check_lead_min": lead(news_after_check[1]),
                     "official_players_after_snapshot": news_after_snap})
        restr = {r[0] for r in P.execute("SELECT DISTINCT player_id FROM injury_status WHERE game_id=? AND observed_at < ? AND "
                                         "(status='MINUTES_RESTRICTION' OR minutes_cap IS NOT NULL)", (gid, g["tip"]))}
        for side, tid in (("home", g["home"]), ("away", g["away"])):
            f5 = main_five(ctx, side) or set()
            real5 = {p for p, x in logs[gid].items() if x["tid"] == tid and x["started"]}
            if len(real5) != 5:
                continue
            stt = ((ctx.get("statuses") or {}).get(side)) or {}
            team_pids = [p for p, v in mf.items() if v[0] == tid]
            if len(team_pids) < 8:
                continue
            bench = sorted([p for p in team_pids if p not in f5], key=lambda p: -(mf[p][1] or 0))
            sixth = bench[0] if bench and (mf[bench[0]][1] or 0) >= 15 else None
            # team-level pregame flags
            out_today = [p for p, s in stt.items() if s == "OUT"]
            prev = [x for x in team_games.get(tid, []) if x[0] < g["date"]]
            prev_gid = prev[-1][1] if prev else None
            prev5 = {p for p, x in logs.get(prev_gid, {}).items() if x["tid"] == tid and x["started"]} if prev_gid else set()
            feats = {p: pre_features(hist, team_games, p, tid, g["date"]) for p in set(team_pids) | set(out_today)}
            flags = {"STARTER_OUT": any(feats[p]["starts5"] >= 3 for p in out_today if p in feats),
                     "IMPORTANT_RETURN": any((feats[p]["streak"] or 0) >= 1 and feats[p]["pre_avg5"] >= 20 for p in team_pids),
                     "FIVE_CHANGED": bool(prev5) and bool(f5) and f5 != prev5,
                     "NEW_ROTATION": any(feats[p]["avg10"] < 8 and (mf[p][1] or 0) >= 12 for p in team_pids),
                     "BLOWOUT_RISK": margin_pre is not None and abs(margin_pre) >= 10}
            sgn = 1 if side == "home" else -1
            unc = list(((ctx.get(side) or {}).get("uncertain")) or [])
            POP["label"][lab] += 1
            POP["uncertain_players"] += len(unc)
            POP["uncertain_in_published_minutes"] += sum(1 for p in unc if p in mf)
            POP["uncertain_played"] += sum(1 for p in unc if (logs[gid].get(p) or {}).get("played"))
            POP["uncertain_status"].update(stt.get(p, "None") for p in unc)
            tm = {"gid": gid, "date": g["date"], "tid": tid, "flags": flags, "ot": ot,
                  "proj_total": sum(mf[p][1] or 0 for p in team_pids),
                  "real_total": sum(x["min"] for p, x in logs[gid].items() if x["tid"] == tid),
                  "players": []}
            for p in team_pids:
                _, mean, p10, p90, pdnp, tier = mf[p]
                lg = logs[gid].get(p)
                f = feats[p]
                if p in f5:
                    typ = "STARTER"
                elif p == sixth:
                    typ = "SIXTH_MAN"
                elif (mean or 0) >= 15:
                    typ = "REGULAR_BENCH"
                elif (mean or 0) >= 5:
                    typ = "LOW_ROTATION"
                else:
                    typ = "DEEP_BENCH"
                if lg is None:
                    outcome = "NOT_IN_BOX"
                elif lg["played"]:
                    outcome = "PLAYED"
                elif lg["npr"].upper().startswith("INACTIVE"):
                    outcome = "INACTIVE_OFFICIAL"
                else:
                    outcome = "DNP_NO_OFFICIAL_OUT"
                real_min = lg["min"] if lg and lg["played"] else 0.0
                cls = ("OK_STARTER" if p in real5 else "FALSE_STARTER") if p in f5 else ("MISSED_STARTER" if p in real5 else "OK_BENCH")
                r = {"gid": gid, "date": g["date"], "tid": tid, "pid": p, "type": typ, "cls": cls, "tier": tier,
                     "mean": mean or 0.0, "p10": p10, "p90": p90, "pdnp": pdnp or 0.0, "real": real_min, "outcome": outcome,
                     "status": stt.get(p), "return": (f["streak"] or 0) >= 1, "streak": f["streak"], "restricted": p in restr,
                     "avg10": f["avg10"], "sd10": f["sd10"], "starts5": f["starts5"],
                     "pf": (lg or {}).get("pf"), "blowout": final_margin is not None and abs(final_margin) >= 20,
                     "close": final_margin is not None and abs(final_margin) <= 5, "ot": ot > 0,
                     "margin_pre": margin_pre, "team_flags": [k for k, v in flags.items() if v],
                     "stats": {}}
                for mk, col in STATS.items():
                    if (p, mk) in pj and pj[(p, mk)][0] is not None:
                        a = (lg or {}).get(col) if lg and lg["played"] else 0.0
                        if a is not None:
                            r["stats"][mk] = (pj[(p, mk)][0], float(a))
                rows.append(r)
                tm["players"].append(r)
            teams.append(tm)
    return rows, teams


def mae_bias(rr, f=lambda r: r["mean"] - r["real"]):
    e = np.array([f(r) for r in rr], float)
    return {"n": len(rr), "mae": _r(np.abs(e).mean()) if len(e) else None, "bias": _r(e.mean()) if len(e) else None,
            "abs_sum": float(np.abs(e).sum())}


def secA(rows):
    tot = sum(abs(r["mean"] - r["real"]) for r in rows)
    out = {"total_abs_error": _r(tot, 1), "player_games": len(rows)}
    by = defaultdict(list)
    for r in rows:
        by[(r["type"], r["cls"] in ("OK_STARTER", "OK_BENCH"))].append(r)
    out["by_type"] = {f"{t}|{'bien_clasificado' if ok else 'mal_clasificado'}": {**{k: v for k, v in mae_bias(rr).items() if k != "abs_sum"},
                                                                                 "share": _r(mae_bias(rr)["abs_sum"] / tot, 4)}
                      for (t, ok), rr in sorted(by.items())}
    for lab, sel in (("RETURN", lambda r: r["return"]), ("RESTRICTED", lambda r: r["restricted"]), ("DOUBTFUL_STATUS", lambda r: r["status"] in DOUBT)):
        rr = [r for r in rows if sel(r)]
        out[lab] = {**{k: v for k, v in mae_bias(rr).items() if k != "abs_sum"}, "share": _r(mae_bias(rr)["abs_sum"] / tot, 4) if rr else None}
    ok = [r for r in rows if r["cls"] in ("OK_STARTER", "OK_BENCH")]
    out["share_correctly_classified"] = _r(mae_bias(ok)["abs_sum"] / tot, 4)
    out["share_correct_and_played"] = _r(mae_bias([r for r in ok if r["outcome"] == "PLAYED"])["abs_sum"] / tot, 4)
    out["share_correct_bench_did_not_play"] = _r(mae_bias([r for r in ok if r["outcome"] != "PLAYED"])["abs_sum"] / tot, 4)
    return out


def secB(rows):
    st = [r for r in rows if r["cls"] == "OK_STARTER" and r["outcome"] == "PLAYED"]
    e = lambda r: r["mean"] - r["real"]
    over, under = [r for r in st if e(r) > 5], [r for r in st if e(r) < -5]
    def ev(rr):
        n = len(rr) or 1
        return {"n": len(rr), "blowout": _r(sum(r["blowout"] for r in rr) / n), "foul_trouble_pf5": _r(sum((r["pf"] or 0) >= 5 for r in rr) / n),
                "overtime": _r(sum(r["ot"] for r in rr) / n), "close_game": _r(sum(r["close"] for r in rr) / n),
                "mean_proj": _r(np.mean([r["mean"] for r in rr])) if rr else None, "mean_real": _r(np.mean([r["real"] for r in rr])) if rr else None}
    return {"starters_played": len(st), "over_gt5": ev(over), "under_gt5": ev(under), "within5": ev([r for r in st if abs(e(r)) <= 5]),
            "all": ev(st)}


def secC(rows):
    out = []
    for lo, hi in ((0, 5), (5, 10), (10, 15), (15, 20), (20, 25), (25, 30), (30, 34), (34, 48)):
        rr = [r for r in rows if lo <= r["mean"] < hi]
        pl = [r for r in rr if r["outcome"] == "PLAYED"]
        if not rr:
            continue
        cond = [r["mean"] / max(1e-6, 1 - r["pdnp"]) for r in pl]
        out.append({"band": f"{lo}-{hi}", "n": len(rr), "mean_proj": _r(np.mean([r["mean"] for r in rr])), "mean_real": _r(np.mean([r["real"] for r in rr])),
                    "played_share": _r(len(pl) / len(rr)), "proj_given_played": _r(np.mean(cond)) if cond else None,
                    "real_given_played": _r(np.mean([r["real"] for r in pl])) if pl else None})
    return out


def secD(rows):
    tot = sum(abs(r["mean"] - r["real"]) for r in rows)
    ev = lambda r: r["blowout"] or r["ot"] or (r["pf"] or 0) >= 5
    out = {}
    for lab, sel in (("event_blowout_ot_or_foul_trouble", ev), ("no_event", lambda r: not ev(r))):
        rr = [r for r in rows if sel(r)]
        out[lab] = {**{k: v for k, v in mae_bias(rr).items() if k != "abs_sum"}, "share": _r(mae_bias(rr)["abs_sum"] / tot, 4)}
    for lab, sel in (("blowout", lambda r: r["blowout"]), ("overtime", lambda r: r["ot"]), ("foul_trouble_pf5", lambda r: (r["pf"] or 0) >= 5),
                     ("fouled_out_pf6", lambda r: (r["pf"] or 0) >= 6)):
        rr = [r for r in rows if sel(r)]
        out[lab] = {**{k: v for k, v in mae_bias(rr).items() if k != "abs_sum"}, "share": _r(mae_bias(rr)["abs_sum"] / tot, 4) if rr else None}
    # noise floor: correctly classified, played, clean game, with a pregame SD of their own recent minutes
    cl = [r for r in rows if r["cls"] in ("OK_STARTER", "OK_BENCH") and r["outcome"] == "PLAYED" and not ev(r) and r["sd10"] is not None]
    if cl:
        cond = np.array([r["mean"] / max(1e-6, 1 - r["pdnp"]) - r["real"] for r in cl])
        out["clean_played_correct"] = {"n": len(cl), "mae_given_played": _r(np.abs(cond).mean()),
                                       "noise_floor_0.8sd": _r(0.8 * np.mean([r["sd10"] for r in cl])),
                                       "excess_over_floor": _r(np.abs(cond).mean() - 0.8 * np.mean([r["sd10"] for r in cl])),
                                       "by_type": {t: {"n": len(x), "mae_given_played": _r(np.mean([abs(r["mean"] / max(1e-6, 1 - r["pdnp"]) - r["real"]) for r in x])),
                                                       "bias_given_played": _r(np.mean([r["mean"] / max(1e-6, 1 - r["pdnp"]) - r["real"] for r in x])),
                                                       "noise_floor": _r(0.8 * np.mean([r["sd10"] for r in x]))}
                                                   for t in ("STARTER", "SIXTH_MAN", "REGULAR_BENCH", "LOW_ROTATION", "DEEP_BENCH")
                                                   for x in [[r for r in cl if r["type"] == t]] if x}}
    # does the pregame blowout risk matter? starters' bias by |pregame margin|
    st = [r for r in rows if r["cls"] == "OK_STARTER" and r["margin_pre"] is not None]
    out["starters_bias_by_pregame_margin"] = {lab: mae_bias([r for r in st if lo <= abs(r["margin_pre"]) < hi])
                                              for lab, lo, hi in (("<5", 0, 5), ("5-10", 5, 10), (">=10", 10, 99))}
    for v in out["starters_bias_by_pregame_margin"].values():
        v.pop("abs_sum", None)
    return out


def secE(teams):
    d = [t["proj_total"] - (240 + 25 * t["ot"]) for t in teams]
    real_ok = [t["real_total"] - (240 + 25 * t["ot"]) for t in teams]
    return {"team_games": len(teams), "proj_total_minus_regulation_mean": _r(np.mean([t["proj_total"] - 240 for t in teams])),
            "proj_total_mean": _r(np.mean([t["proj_total"] for t in teams])), "proj_total_p10_p90": [_r(np.percentile([t["proj_total"] for t in teams], q)) for q in (10, 90)],
            "proj_minus_real_total_mean": _r(np.mean([t["proj_total"] - t["real_total"] for t in teams])),
            "real_total_check_mean_abs_vs_240_25ot": _r(np.mean(np.abs(real_ok))),
            "mean_abs_team_error_sum": _r(np.mean(np.abs(d)))}


def secF(teams):
    out = {}
    for fl in ("STARTER_OUT", "IMPORTANT_RETURN", "FIVE_CHANGED", "NEW_ROTATION", "BLOWOUT_RISK"):
        for v in (True, False):
            tt = [t for t in teams if t["flags"][fl] == v]
            pr = [r for t in tt for r in t["players"]]
            x = mae_bias(pr)
            x.pop("abs_sum")
            x["team_games"] = len(tt)
            if fl == "STARTER_OUT" and v:
                x["bench_bias"] = mae_bias([r for r in pr if r["type"] != "STARTER"])["bias"]
                x["starters_bias"] = mae_bias([r for r in pr if r["type"] == "STARTER"])["bias"]
            if fl == "IMPORTANT_RETURN" and v:
                ret = [r for r in pr if r["return"] and r["avg10"] >= 0]
                x["returning_players"] = {k: v_ for k, v_ in mae_bias([r for r in ret if r["streak"] and r["streak"] >= 1]).items() if k != "abs_sum"}
            if fl == "NEW_ROTATION" and v:
                nr = [r for r in pr if r["avg10"] < 8 and r["mean"] >= 12]
                x["new_rotation_players"] = {k: v_ for k, v_ in mae_bias(nr).items() if k != "abs_sum"}
            out[f"{fl}={'yes' if v else 'no'}"] = x
    return out


def secG(rows):
    def band(rr, ev):
        out = []
        for lo, hi in ((0, .02), (.02, .1), (.1, .3), (.3, .6), (.6, 1.01)):
            x = [r for r in rr if lo <= r["pdnp"] < hi]
            if x:
                out.append({"band": f"{lo}-{hi}", "n": len(x), "mean_p": _r(np.mean([r["pdnp"] for r in x])), "observed": _r(np.mean([ev(r) for r in x]))})
        p = np.array([r["pdnp"] for r in rr]); y = np.array([ev(r) for r in rr], float)
        return {"n": len(rr), "brier": _r(np.mean((p - y) ** 2), 4), "mean_p": _r(p.mean()), "observed": _r(y.mean()), "bands": out}
    any_dnp = lambda r: r["outcome"] != "PLAYED"
    dnp_active = lambda r: r["outcome"] == "DNP_NO_OFFICIAL_OUT"
    res = {"population": "jugadores en minutes_forecasts del último snapshot del Champion (los OUT ya están excluidos)",
           "outcomes": dict(Counter(r["outcome"] for r in rows)),
           "model_event": "p_dnp = proporción de simulaciones en que el jugador DISPONIBLE queda en 0 minutos; titulares proyectados = 0",
           "A_any_not_played (lo medido en V41)": band(rows, any_dnp),
           "B_same_event: excluye inactivos oficiales y ausentes del box": band([r for r in rows if r["outcome"] in ("PLAYED", "DNP_NO_OFFICIAL_OUT")], dnp_active)}
    for lab, sel in (("status_none_or_available", lambda r: r["status"] in (None, "AVAILABLE")), ("status_probable", lambda r: r["status"] == "PROBABLE"),
                     ("status_questionable_doubtful", lambda r: r["status"] in DOUBT)):
        rr = [r for r in rows if sel(r)]
        if rr:
            res[f"by_status:{lab}"] = {"any_not_played": band(rr, any_dnp), "outcomes": dict(Counter(r["outcome"] for r in rr))}
    for lab, sel in (("rotation_avg10_ge_15", lambda r: r["avg10"] >= 15), ("fringe_avg10_5_15", lambda r: 5 <= r["avg10"] < 15),
                     ("deep_bench_avg10_lt_5", lambda r: r["avg10"] < 5)):
        rr = [r for r in rows if sel(r) and r["type"] != "STARTER"]
        if rr:
            res[f"by_role:{lab}"] = {"same_event": band([r for r in rr if r["outcome"] in ("PLAYED", "DNP_NO_OFFICIAL_OUT")], dnp_active),
                                     "outcomes": dict(Counter(r["outcome"] for r in rr))}
    mid = [r for r in rows if .3 <= r["pdnp"] < .6]
    res["band_0.3_0.6_breakdown"] = {"n": len(mid), "outcomes": dict(Counter(r["outcome"] for r in mid)),
                                     "status": dict(Counter(str(r["status"]) for r in mid)), "type": dict(Counter(r["type"] for r in mid))}
    return res


def secH(rows):
    out = {}
    for mk in ("MIN",) + tuple(STATS):
        lv = {"model": [], "participation_known": [], "minutes_exact": []}
        for r in rows:
            m, pd_, real_min = r["mean"], r["pdnp"], r["real"]
            played = r["outcome"] == "PLAYED"
            cond = m / max(1e-6, 1 - pd_)
            if mk == "MIN":
                p, a = m, real_min
                lv["model"].append(abs(p - a))
                lv["participation_known"].append(abs((cond if played else 0.0) - a))
                lv["minutes_exact"].append(0.0)
                continue
            if mk not in r["stats"] or m <= 0.5:
                continue
            p, a = r["stats"][mk]
            lv["model"].append(abs(p - a))
            lv["participation_known"].append(abs((p * cond / m if played else 0.0) - a))
            lv["minutes_exact"].append(abs(p * real_min / m - a))
        out[mk] = {k: _r(np.mean(v)) for k, v in lv.items() if v}
        out[mk]["n"] = len(lv["model"])
        if mk != "MIN" and lv["model"]:
            a0, a1, a2 = (np.mean(lv[k]) for k in ("model", "participation_known", "minutes_exact"))
            out[mk]["gain_from_participation"] = _r(a0 - a1)
            out[mk]["gain_from_minutes_distribution"] = _r(a1 - a2)
            out[mk]["remaining_rate_error"] = _r(a2)
    return out


def main(path):
    rows, teams = build()
    dates = sorted({r["date"] for r in rows})
    res = {"generated_at": NOW.isoformat(timespec="seconds"), "period": [dates[0], dates[-1]] if dates else None,
           "nba_games": len({r["gid"] for r in rows}), "team_games": len(teams), "player_games": len(rows),
           "A_error_by_type": secA(rows), "B_correct_starters_over_under": secB(rows), "C_mean_calibration": secC(rows),
           "D_predictable_vs_unpredictable": secD(rows), "E_team_coherence": secE(teams), "F_rotation_changes": secF(teams),
           "G_participation": secG(rows), "H_opportunities": secH(rows)}
    res["G_population_check"] = {"published_label_by_team_game": dict(POP["label"]), "uncertain_players_in_context": POP["uncertain_players"],
                                 "uncertain_in_published_minutes": POP["uncertain_in_published_minutes"], "uncertain_played": POP["uncertain_played"],
                                 "uncertain_status": dict(POP["uncertain_status"])}
    a = AUTO
    q = lambda v: {"median": _r(np.median(v), 1), "p10": _r(np.percentile(v, 10), 1), "p90": _r(np.percentile(v, 90), 1)} if v else None
    res["I_automation"] = {"games": len(a), "snapshot_lead_min": q([x["snapshot_lead_min"] for x in a if x["snapshot_lead_min"] is not None]),
                           "last_check_lead_min": q([x["last_check_lead_min"] for x in a if x["last_check_lead_min"] is not None]),
                           "games_without_check_in_last_20_min": sum(1 for x in a if (x["last_check_lead_min"] or 999) > 20),
                           "windows_seen": dict(Counter(w for x in a for w in x["windows"])),
                           "games_with_official_news_after_last_check": sum(1 for x in a if x["official_rows_after_last_check"]),
                           "players_with_official_news_after_snapshot": sum(x["official_players_after_snapshot"] for x in a),
                           "news_after_check_lead_min": q([x["first_after_check_lead_min"] for x in a if x["first_after_check_lead_min"] is not None]),
                           "by_date": {d: {"games": sum(1 for x in a if x["date"] == d),
                                           "median_last_check_lead": _r(np.median([x["last_check_lead_min"] for x in a if x["date"] == d and x["last_check_lead_min"] is not None] or [np.nan]), 1)}
                                       for d in sorted({x["date"] for x in a})[-10:]}}
    since = [r for r in rows if r["date"] >= "2026-12-02"]
    res["G_participation_since_2026_12_02"] = secG(since) if since else None
    json.dump(res, open(path, "w"), indent=1, default=str)
    print(json.dumps(res, indent=1, default=str)[:4000])


if __name__ == "__main__":
    os.makedirs(os.path.dirname(os.path.abspath(sys.argv[1])), exist_ok=True)
    main(sys.argv[1])
