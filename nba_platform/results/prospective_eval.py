"""Prospective challenger evaluation (V25). Read-only.

For each challenger: only games whose tip is AFTER the challenger's first frozen snapshot (its prospective period;
development backtests are reported elsewhere and never mixed in). Each model is represented by its own LAST pregame
snapshot of each game and its published scenario. Every comparison is PAIRWISE with the Champion on the common
observations (same games, players, markets) - a challenger is never required to share games with other challengers.

Evidence per metric: paired difference (|error challenger| - |error champion|) with a game-clustered bootstrap 95%
interval. Status: NO GAMES YET (0), INSUFFICIENT SAMPLE (< MIN_GAMES), IMPROVES (interval entirely < 0), WORSENS
(entirely > 0), NO CLEAR DIFFERENCE. Nothing is promoted from this; promotion is a manual decision."""
from __future__ import annotations

import json
import os
import sqlite3
from collections import defaultdict

import numpy as np

from ..core.timeutil import iso_duration_minutes
from .finals import final_boxes, final_scores
from .possessions import game_possessions

CHAMP = "STACK_V2_ENV"
CHALLENGERS = ("STACK_V10_MINUTES", "STACK_V11_STARTERS", "STACK_V12_LINEUPS", "STACK_V13_TOTALS", "STACK_V14_USAGE", "STACK_V15_EST_RATES")
MIN_GAMES = 30
STAT = {"PTS": ("points",), "REB": ("reboundsTotal",), "AST": ("assists",)}


def _db(D, name):
    p = os.path.join(D, "live", "prospective.db" if name == CHAMP else f"shadow_{name}.db")
    if not os.path.exists(p):
        return None
    c = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
    c.row_factory = sqlite3.Row
    return c


def _label(c, sid, comp):
    r = c.execute("SELECT published_label FROM forecast_publications WHERE snapshot_id=? AND component=? AND team_id=0", (sid, comp)).fetchone()
    return r[0] if r and r[0] else None


def model_view(c, game):
    """What one model published for one game at tip: minutes, PTS/REB/AST (mean, p10, p90), starters, game markets."""
    s = c.execute("SELECT * FROM forecast_snapshots WHERE game_id=? AND created_at < ? ORDER BY created_at DESC LIMIT 1",
                  (game["game_id"], game["tip_utc"])).fetchone()
    if not s:
        return None
    sid = s["snapshot_id"]
    labels = sorted({r[0] for r in c.execute("SELECT DISTINCT scenario FROM prop_forecasts WHERE snapshot_id=?", (sid,))})
    if not labels:
        return None
    pl = _label(c, sid, "PROPS") or labels[0]
    props = {}
    for r in c.execute("SELECT player_id, market, mean, p10, p90, minutes_mean FROM prop_forecasts WHERE snapshot_id=? AND scenario=? "
                       "AND market IN ('PTS','REB','AST')", (sid, pl)):
        props[(r["player_id"], r["market"])] = (r["mean"], r["p10"], r["p90"])
        props[(r["player_id"], "MIN")] = (r["minutes_mean"], None, None)
    for r in c.execute("SELECT player_id, p10, p90, mean FROM minutes_forecasts WHERE snapshot_id=? AND scenario=?", (sid, pl)):
        if (r["player_id"], "MIN") in props:
            props[(r["player_id"], "MIN")] = (props[(r["player_id"], "MIN")][0], r["p10"], r["p90"])
    ctx = json.loads(s["context"])
    starters = {}
    for side in ("home", "away"):
        sc = (ctx.get("scenarios") or {}).get(side) or []
        if sc:
            starters[side] = set(max(sc, key=lambda x: x.get("prob") or 0)["starters"])
    gm = c.execute("SELECT payload FROM game_market_forecasts WHERE snapshot_id=?", (sid,)).fetchone()
    game_m = None
    if gm:
        pay = json.loads(gm[0])
        lab = _label(c, sid, "GAME") or sorted(pay)[0]
        m, meta = pay[lab]["markets"], pay[lab].get("sim_meta") or {}
        game_m = {"home": m["projected_home"], "away": m["projected_away"], "p_home_win": m["p_home_win"],
                  "margin": m["margin"], "total": m["total"], "pace_eff": meta.get("pace_eff")}
    return {"snapshot_id": sid, "created_at": s["created_at"], "props": props, "starters": starters, "game": game_m}


def _real_starters(D, boxes):
    out = {}
    for gid, b in boxes.items():
        if b.get("_source", "NBA_OFFICIAL") == "NBA_OFFICIAL":
            for side, k in (("home", "homeTeam"), ("away", "awayTeam")):
                st = {f"P{p['personId']}" for p in b[k]["players"] if str(p.get("starter")) == "1"}
                if len(st) == 5:
                    out.setdefault(gid, {})[side] = (st, "NBA oficial")
    p = os.path.join(D, "odds", "lineups.db")
    if os.path.exists(p):
        L = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
        try:
            for gid, side, st, n, nu in L.execute("SELECT game_id, side, starters, n_starters, n_unidentified FROM obs WHERE phase='POSTGAME' ORDER BY observed_at"):
                s_ = set(json.loads(st))
                if gid not in out or side not in out.get(gid, {}):
                    if n == 5 and nu == 0 and len(s_) == 5:
                        out.setdefault(gid, {})[side] = (s_, "Highlightly post-partido (verificado)")
        except sqlite3.Error:
            pass
        L.close()
    return out


def _boot(per_game, n=2000, seed=17):
    keys = [k for k, v in per_game.items() if v]
    if len(keys) < 5:
        return None
    rng = np.random.default_rng(seed)
    vals = [np.mean([x for i in rng.integers(0, len(keys), len(keys)) for x in per_game[keys[i]]]) for _ in range(n)]
    return [round(float(np.percentile(vals, 2.5)), 3), round(float(np.percentile(vals, 97.5)), 3)]


def _status(n_games, ci):
    if n_games == 0:
        return "NO GAMES YET"
    if n_games < MIN_GAMES:
        return "INSUFFICIENT SAMPLE"
    if ci and ci[1] < 0:
        return "IMPROVES"
    if ci and ci[0] > 0:
        return "WORSENS"
    return "NO CLEAR DIFFERENCE"


def evaluate(D, only_dates=None):
    P = _db(D, CHAMP)
    boxes, scores = final_boxes(D), final_scores(D)
    real_st = _real_starters(D, boxes)
    official_poss = {r[0]: (r[1] + r[2]) / 2 for r in P.execute("SELECT game_id, home_poss, away_poss FROM games WHERE home_poss IS NOT NULL AND away_poss IS NOT NULL")}
    games = [dict(r) for r in P.execute("SELECT game_id, tip_utc, game_date_et FROM games ORDER BY tip_utc")]
    out = {"rule": __doc__.split("\n\n")[1].strip(), "min_games": MIN_GAMES, "challengers": {}}
    champ_cache = {}
    for name in CHALLENGERS:
        c = _db(D, name)
        if c is None:
            out["challengers"][name] = {"status": "NOT RUNNING"}
            continue
        start = c.execute("SELECT MIN(created_at) FROM forecast_snapshots").fetchone()[0]
        gs = [g for g in games if start and g["tip_utc"] > start and (g["game_id"] in boxes or g["game_id"] in scores)
              and (not only_dates or g["game_date_et"] in only_dates)]
        diffs = defaultdict(lambda: defaultdict(list))        # metric -> game -> [|e_ch| - |e_champ|]
        acc = defaultdict(lambda: {"ch": [], "cp": []})       # metric -> signed errors (for MAE/bias)
        cover = defaultdict(lambda: {"ch": [], "cp": []})
        starters = {"ch": [0, 0], "cp": [0, 0]}
        role_change = {"ch": [], "cp": []}
        n_games = defaultdict(set)
        for g in gs:
            gid = g["game_id"]
            if gid not in champ_cache:
                champ_cache[gid] = model_view(P, g)
            vc, vh = champ_cache[gid], model_view(c, g)
            if not vc or not vh:
                continue
            b = boxes.get(gid)
            if b:
                box = {f"P{p['personId']}": p for k in ("homeTeam", "awayTeam") for p in b[k]["players"]}
                for key in set(vc["props"]) & set(vh["props"]):
                    pid, m = key
                    bp = box.get(pid)
                    if bp is None or str(bp.get("played")) != "1":
                        continue
                    st = bp.get("statistics") or {}
                    act = (iso_duration_minutes(st.get("minutes")) or 0.0) if m == "MIN" else (
                        float(sum(st[k] for k in STAT[m])) if all(st.get(k) is not None for k in STAT[m]) else None)
                    if act is None:
                        continue
                    ec, eh = vc["props"][key][0] - act, vh["props"][key][0] - act
                    acc[m]["cp"].append(ec); acc[m]["ch"].append(eh)
                    diffs[m][gid].append(abs(eh) - abs(ec))
                    n_games[m].add(gid)
                    for who, v in (("cp", vc), ("ch", vh)):
                        lo, hi = v["props"][key][1], v["props"][key][2]
                        if lo is not None and hi is not None:
                            cover[m][who].append(lo <= act <= hi)
                # starters (real five known: official box or verified post-game provider five)
                for side in ("home", "away"):
                    rs = (real_st.get(gid) or {}).get(side)
                    if not rs or side not in vc["starters"] or side not in vh["starters"]:
                        continue
                    for who, v in (("cp", vc), ("ch", vh)):
                        starters[who][0] += len(v["starters"][side] & rs[0]); starters[who][1] += 5
                        for pid in v["starters"][side] ^ rs[0]:        # wrong role: minutes error of those players
                            bp = box.get(pid)
                            if bp is not None and str(bp.get("played")) == "1" and (pid, "MIN") in v["props"]:
                                role_change[who].append(abs(v["props"][(pid, "MIN")][0] - (iso_duration_minutes((bp.get("statistics") or {}).get("minutes")) or 0)))
            sc = scores.get(gid)
            if sc and vc["game"] and vh["game"]:
                rt, rm = sc["home"] + sc["away"], sc["home"] - sc["away"]
                for m, f in (("TOTAL", lambda v: v["home"] + v["away"] - rt), ("MARGIN", lambda v: v["home"] - v["away"] - rm)):
                    ec, eh = f(vc["game"]), f(vh["game"])
                    acc[m]["cp"].append(ec); acc[m]["ch"].append(eh)
                    diffs[m][gid].append(abs(eh) - abs(ec)); n_games[m].add(gid)
                y = 1.0 if rm > 0 else 0.0
                acc["BRIER_WIN"]["cp"].append((vc["game"]["p_home_win"] - y) ** 2); acc["BRIER_WIN"]["ch"].append((vh["game"]["p_home_win"] - y) ** 2)
                diffs["BRIER_WIN"][gid].append((vh["game"]["p_home_win"] - y) ** 2 - (vc["game"]["p_home_win"] - y) ** 2); n_games["BRIER_WIN"].add(gid)
                for who, v in (("cp", vc), ("ch", vh)):
                    cover["TOTAL"][who].append(v["game"]["total"]["p10"] <= rt <= v["game"]["total"]["p90"])
                    cover["MARGIN"][who].append(v["game"]["margin"]["p10"] <= rm <= v["game"]["margin"]["p90"])
        metrics = {}
        for m in ("MIN", "PTS", "REB", "AST", "TOTAL", "MARGIN", "BRIER_WIN"):
            a = acc.get(m)
            if not a or not a["cp"]:
                metrics[m] = {"games": 0, "status": "NO GAMES YET", "games_needed": MIN_GAMES}
                continue
            ci = _boot(diffs[m])
            ng = len(n_games[m])
            is_brier = m == "BRIER_WIN"
            metrics[m] = {"games": ng, "n": len(a["cp"]),
                          "champion": {"mae": round(float(np.mean(a["cp"] if is_brier else np.abs(a["cp"]))), 3),
                                       "bias": None if is_brier else round(float(np.mean(a["cp"])), 3),
                                       "cover80": round(float(np.mean(cover[m]["cp"])), 3) if cover[m]["cp"] else None},
                          "challenger": {"mae": round(float(np.mean(a["ch"] if is_brier else np.abs(a["ch"]))), 3),
                                         "bias": None if is_brier else round(float(np.mean(a["ch"])), 3),
                                         "cover80": round(float(np.mean(cover[m]["ch"])), 3) if cover[m]["ch"] else None},
                          "diff_mean": round(float(np.mean([x for v in diffs[m].values() for x in v])), 3), "diff_ci95": ci,
                          "status": _status(ng, ci), "games_needed": max(0, MIN_GAMES - ng)}
        out["challengers"][name] = {"prospective_since": start, "games_considered": len(gs), "metrics": metrics,
                                    "starters": {"champion": round(starters["cp"][0] / starters["cp"][1], 4) if starters["cp"][1] else None,
                                                 "challenger": round(starters["ch"][0] / starters["ch"][1], 4) if starters["ch"][1] else None,
                                                 "team_games": starters["cp"][1] // 5},
                                    "wrong_role_minutes_mae": {"champion": round(float(np.mean(role_change["cp"])), 2) if role_change["cp"] else None,
                                                               "challenger": round(float(np.mean(role_change["ch"])), 2) if role_change["ch"] else None,
                                                               "n": [len(role_change["cp"]), len(role_change["ch"])]}}
        c.close()
    # ---------------------------------------------------------------- pace vs efficiency (only snapshots that stored them)
    rows = []
    tri = {r[0]: r[1] for r in P.execute("SELECT team_id, tricode FROM teams")}
    teams_of = {r[0]: (r[1], r[2]) for r in P.execute("SELECT game_id, home_team_id, away_team_id FROM games")}
    team_err = defaultdict(list)
    for g in games:
        gid = g["game_id"]
        v = champ_cache.get(gid) or model_view(P, g)
        sc = scores.get(gid)
        if not v or not v["game"] or not v["game"].get("pace_eff") or not sc:
            continue
        rp = official_poss.get(gid)
        src = "PBP oficial"
        if rp is None and gid in boxes:
            rp, src = game_possessions(boxes[gid]), "estimación box (validada)"
        if rp is None:
            continue
        pe = v["game"]["pace_eff"]
        ppp_p = pe["ppp_home_mean"] + pe["ppp_away_mean"]
        rt = sc["home"] + sc["away"]
        ppp_r = rt / rp
        h_id, a_id = teams_of.get(gid, (None, None))
        team_err[tri.get(h_id, str(h_id))].append(v["game"]["home"] - sc["home"])
        team_err[tri.get(a_id, str(a_id))].append(v["game"]["away"] - sc["away"])
        rows.append({"game_id": gid, "date": g["game_date_et"], "total_err": pe["points_total_mean"] - rt,
                     "pace_part": (pe["poss_mean"] - rp) * ppp_p, "eff_part": rp * (ppp_p - ppp_r),
                     "poss_proj": pe["poss_mean"], "poss_real": rp, "ppp_proj": ppp_p, "ppp_real": ppp_r, "poss_source": src})
    out["pace_vs_efficiency"] = {"games": len(rows), "status": "NO GAMES YET" if not rows else ("INSUFFICIENT SAMPLE" if len(rows) < MIN_GAMES else "OK"),
                                 "mean_total_err": round(float(np.mean([r["total_err"] for r in rows])), 2) if rows else None,
                                 "mean_pace_part": round(float(np.mean([r["pace_part"] for r in rows])), 2) if rows else None,
                                 "mean_eff_part": round(float(np.mean([r["eff_part"] for r in rows])), 2) if rows else None,
                                 "rows": rows[-20:],
                                 "team_points_bias": {t: {"games": len(v_), "bias": round(float(np.mean(v_)), 2)} for t, v_ in sorted(team_err.items())},
                                 "note": "total error ~ pace part (poss_proj - poss_real) x ppp_proj + efficiency part poss_real x (ppp_proj - ppp_real); "
                                         "only snapshots created after this was stored (no historical reconstruction)"}
    P.close()
    return out
