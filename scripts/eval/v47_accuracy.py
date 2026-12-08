"""V47 accuracy diagnosis of the frozen pregame forecasts (read-only; research option 'v47', and every cycle after the
performance step). Nothing here changes a model, a snapshot, a probability or what the page publishes.

PROSPECTIVE (decides nothing by itself, but is the real error): every NBA game whose final box is verified (official or
an accepted verified provider box) and for which a model froze a snapshot BEFORE tip. Each model is scored with ITS OWN
last pregame snapshot and its published scenario. No information after tip is used to rebuild any forecast.
  players   every player the model projected for the game who appears in the final box (DNP counts as 0);
            'played' tables keep only players who played. Players who played but were not projected are counted apart.
  metrics   MAE, bias (forecast - actual), CRPS (exact, from the stored Monte Carlo counts), PIT deciles (quantile
            calibration of the whole distribution), P10-P90 coverage (nominal 80%), P(DNP) Brier and bands.
  games     margin, total, home and away points (MAE, bias, CRPS, PIT, coverage), P(home win) Brier / log loss / bands.
  paired    each shadow vs the Champion on exactly the same (game, player, market) or games, game-clustered bootstrap
            95% CI; fewer than 30 common games -> PENDING. Pre-registered verdicts (v17_compare, v43_prereg) are not
            recomputed or changed here.

EXPLORATORY (labelled as such; diagnostic counterfactuals, never forecasts):
  components  Shapley split of each player's squared error into MINUTES, VOLUME (attempts per minute) and EFFICIENCY
              (points per attempt) by swapping the forecast value of one component for the real one; DNP and
              unprojected players are reported as PARTICIPATION. Game totals split into PACE (possessions) and
              EFFICIENCY (points per possession) the same way, plus home/away, league environment by week, injuries.

  python scripts/eval/v47_accuracy.py OUT.json"""
from __future__ import annotations

import glob
import itertools
import json
import math
import os
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime, timezone

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from nba_platform.results.finals import final_boxes  # noqa: E402
from nba_platform.results.three_way import Model, _actual, _boot  # noqa: E402
from nba_platform.sources.cup import competition_key  # noqa: E402

D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")
MIN_GAMES = 30
PMKTS = ("MIN", "PTS", "REB", "AST", "3PM", "FGA", "3PA", "FTA", "FGM", "PRA", "PR", "PA", "RA")
BOXK = {"FGM": ("fieldGoalsMade",), "PR": ("points", "reboundsTotal"), "PA": ("points", "assists"), "RA": ("reboundsTotal", "assists")}
GMKTS = {"MARGIN": "margin", "TOTAL": "total", "HOME_PTS": "home", "AWAY_PTS": "away"}
STALE_FROM = "2026-11-28"      # official play-by-play blocked from this game date on (rates frozen, V44)
NOW = datetime.now(timezone.utc).isoformat()


def _r(x, k=3):
    return None if x is None or (isinstance(x, float) and not math.isfinite(x)) else round(float(x), k)


def actual(st, mk):
    if mk in BOXK:
        ks = BOXK[mk]
        return float(sum(st[k] for k in ks)) if all(st.get(k) is not None for k in ks) else None
    return _actual(st, mk)


def box_poss(t):
    """Team possessions, box estimator FGA + 0.44 FTA - OREB + TOV (team totals, else the players' sum)."""
    s = t.get("statistics") or {}
    keys = ("fieldGoalsAttempted", "freeThrowsAttempted", "reboundsOffensive", "turnovers")
    if not all(s.get(k) is not None for k in keys):
        s = defaultdict(float)
        for p in t.get("players") or []:
            for k in keys:
                s[k] += float((p.get("statistics") or {}).get(k) or 0)
    v = float(s["fieldGoalsAttempted"]) + .44 * float(s["freeThrowsAttempted"]) - float(s["reboundsOffensive"]) + float(s["turnovers"])
    return v if v > 50 else None


def crps_pit(lo, counts, y):
    """Exact CRPS of an integer-valued distribution given as counts from lo, and the mid PIT (F(y-1)+F(y))/2."""
    c = np.asarray(counts, float)
    n = c.sum()
    if n <= 0 or y is None:
        return None, None
    F = np.cumsum(c) / n
    hi = lo + len(c) - 1
    a, b = int(min(lo, math.floor(y))) - 1, int(max(hi, math.ceil(y)))
    k = np.arange(a, b + 1)
    Fk = np.where(k < lo, 0.0, np.where(k > hi, 1.0, F[np.clip(k - lo, 0, len(c) - 1)]))
    crps = float(((Fk - (k >= y)) ** 2).sum())
    Fy = 0.0 if y < lo else (1.0 if y >= hi else float(F[int(math.floor(y)) - lo]))
    Fy1 = 0.0 if y - 1 < lo else (1.0 if y - 1 >= hi else float(F[int(math.floor(y - 1)) - lo]))
    return crps, (Fy + Fy1) / 2


def summarize(rows):
    """rows: dicts with pred, act and optionally crps, pit, p10, p90."""
    if not rows:
        return {"n": 0}
    e = np.array([r["pred"] - r["act"] for r in rows])
    out = {"n": len(rows), "mae": _r(np.abs(e).mean()), "bias": _r(e.mean()), "rmse": _r(np.sqrt((e ** 2).mean()))}
    cr = [r["crps"] for r in rows if r.get("crps") is not None]
    if cr:
        out["crps"] = _r(np.mean(cr), 4)
    pit = [r["pit"] for r in rows if r.get("pit") is not None]
    if len(pit) >= 20:
        h = np.histogram(pit, bins=10, range=(0, 1))[0] / len(pit)
        out["pit_deciles"] = [_r(x) for x in h]
        out["pit_mean"] = _r(np.mean(pit))
        out["pit_tails_10"] = [_r(np.mean(np.asarray(pit) < .1)), _r(np.mean(np.asarray(pit) > .9))]
    cv = [r for r in rows if r.get("p10") is not None and r.get("p90") is not None]
    if cv:
        out["cov80"] = _r(np.mean([r["p10"] <= r["act"] <= r["p90"] for r in cv]))
    out["games"] = len({r["gid"] for r in rows})
    return out


def brier_block(ps, ys, edges=(0, .2, .35, .5, .65, .8, 1.0001)):
    ps, ys = np.asarray(ps, float), np.asarray(ys, float)
    if not len(ps):
        return {"n": 0}
    q = np.clip(ps, 1e-4, 1 - 1e-4)
    bands = []
    for a, b in zip(edges[:-1], edges[1:]):
        m = (ps >= a) & (ps < b)
        if m.sum():
            bands.append({"band": f"{a:.2f}-{min(b, 1):.2f}", "n": int(m.sum()), "mean_p": _r(ps[m].mean()), "observed": _r(ys[m].mean())})
    return {"n": len(ps), "brier": _r(((ps - ys) ** 2).mean(), 4), "logloss": _r(-(ys * np.log(q) + (1 - ys) * np.log(1 - q)).mean(), 4),
            "mean_p": _r(ps.mean()), "observed": _r(ys.mean()), "bands": bands}


def shapley(pred, real, f):
    """Shapley split of the squared error f(pred) - f(real) over the components (dicts name -> value)."""
    names = list(pred)
    tot = {k: 0.0 for k in names}
    perms = list(itertools.permutations(names))
    for p in perms:
        cur = dict(pred)
        prev = (f(cur) - f(real)) ** 2
        for k in p:
            cur[k] = real[k]
            now = (f(cur) - f(real)) ** 2
            tot[k] += prev - now
            prev = now
    return {k: v / len(perms) for k, v in tot.items()}


# --------------------------------------------------------------------------------------------- per-model collection
def game_payload(m, sid):
    row = m.c.execute("SELECT payload FROM game_market_forecasts WHERE snapshot_id=?", (sid,)).fetchone()
    if not row:
        return None, None
    pl = json.loads(row[0])
    lab = None
    try:
        x = m.c.execute("SELECT published_label FROM forecast_publications WHERE snapshot_id=? AND component='GAME'", (sid,)).fetchone()
        lab = x[0] if x and x[0] in pl else None
    except sqlite3.Error:
        pass
    lab = lab or (m.label(sid) if m.label(sid) in pl else ("MIX" if "MIX" in pl else (next(iter(pl)) if pl else None)))
    return lab, (pl.get(lab) if lab else None)


def collect(name, m, games, boxes):
    P, G, unproj = [], [], []
    for gid, date, tip, hposs, aposs in games:
        b = boxes.get(gid)
        sid = m.snapshot_before(gid, tip)
        if not (b and sid):
            continue
        proj, team = m.proj(sid)
        lab = m.label(sid)
        dists = {(p, mk): (lo, json.loads(c)) for p, mk, lo, c in m.c.execute(
            "SELECT player_id, market, lo, counts FROM prop_distributions WHERE snapshot_id=? AND scenario=?", (sid, lab))}
        mins = {p: (pd, rt) for p, pd, rt in m.c.execute("SELECT player_id, p_dnp, role_tier FROM minutes_forecasts WHERE snapshot_id=? AND scenario=?", (sid, lab))}
        ctx = json.loads(m.c.execute("SELECT context FROM forecast_snapshots WHERE snapshot_id=?", (sid,)).fetchone()[0] or "{}")
        st_all = {**((ctx.get("statuses") or {}).get("home") or {}), **((ctx.get("statuses") or {}).get("away") or {})}
        n_out = sum(1 for v in st_all.values() if v in ("OUT", "DOUBTFUL", "QUESTIONABLE"))
        projected = {p for (p, mk) in proj}
        for side in ("homeTeam", "awayTeam"):
            for pl in b[side]["players"]:
                pid, st = f"P{pl['personId']}", pl.get("statistics") or {}
                played = str(pl.get("played")) == "1"
                amin = actual(st, "MIN") or 0.0
                if pid not in projected:
                    if played and amin > 0:
                        unproj.append({"gid": gid, "min": amin, "pts": actual(st, "PTS") or 0})
                    continue
                pdnp, rt = mins.get(pid, (None, None))
                rec = {"gid": gid, "date": date, "tip": tip, "snap_at": next((ca for ca, s, w in m.snaps[gid] if s == sid), None), "pid": pid, "played": played, "started": str(pl.get("starter")) == "1", "p_dnp": pdnp,
                       "tier": rt, "status": st_all.get(pid), "window": m.snaps and next((w for ca, s, w in m.snaps[gid] if s == sid), None), "m": {}}
                for mk in PMKTS:
                    pr = proj.get((pid, mk))
                    if not pr or pr[0] is None:
                        continue
                    a = actual(st, mk) if played else 0.0
                    if a is None:
                        continue
                    x = {"pred": pr[0], "act": a, "p10": pr[1], "p90": pr[2]}
                    dd = dists.get((pid, mk))
                    if dd:
                        x["crps"], x["pit"] = crps_pit(dd[0], dd[1], a)
                    rec["m"][mk] = x
                P.append(rec)
        lab_g, gp = game_payload(m, sid)
        if gp:
            mk_ = gp.get("markets") or {}
            hs, as_ = b["homeTeam"].get("score"), b["awayTeam"].get("score")
            if hs is None or as_ is None:
                continue
            hs, as_ = float(hs), float(as_)
            gd = {mkt: (lo, json.loads(c)) for mkt, lo, c in m.c.execute("SELECT market, lo, counts FROM game_distributions WHERE snapshot_id=? AND scenario=?", (sid, lab_g))}
            act = {"MARGIN": hs - as_, "TOTAL": hs + as_, "HOME_PTS": hs, "AWAY_PTS": as_}
            pred = {"MARGIN": (mk_.get("projected_home") or 0) - (mk_.get("projected_away") or 0),
                    "TOTAL": (mk_.get("projected_home") or 0) + (mk_.get("projected_away") or 0),
                    "HOME_PTS": mk_.get("projected_home"), "AWAY_PTS": mk_.get("projected_away")}
            g = {"gid": gid, "date": date, "n_doubt_out": n_out, "p_home_win": mk_.get("p_home_win"), "home_win": float(hs > as_),
                 "pace": (gp.get("sim_meta") or {}).get("pace_eff"), "poss": (lambda a, b_: (a + b_) / 2 if a and b_ else None)(box_poss(b["homeTeam"]), box_poss(b["awayTeam"])), "m": {}}
            for k in act:
                if pred[k] is None:
                    continue
                x = {"pred": float(pred[k]), "act": act[k], "gid": gid}
                if k in gd:
                    lo, c = gd[k]
                    x["crps"], x["pit"] = crps_pit(lo, c, act[k])
                    cc = np.cumsum(c) / np.sum(c)
                    x["p10"], x["p90"] = lo + int(np.searchsorted(cc, .1)), lo + int(np.searchsorted(cc, .9))
                g["m"][k] = x
            G.append(g)
    return P, G, unproj


# --------------------------------------------------------------------------------------------- analyses
def player_tables(P):
    out = {"all_projected": {}, "played": {}}
    for mk in PMKTS:
        rows = [dict(r["m"][mk], gid=r["gid"]) for r in P if mk in r["m"]]
        out["all_projected"][mk] = summarize(rows)
        out["played"][mk] = summarize([dict(r["m"][mk], gid=r["gid"]) for r in P if mk in r["m"] and r["played"]])
    return out


def dnp_reasons(P, cinj):
    """Projected players who did not play: was it knowable from the official report before tip, and before OUR snapshot?"""
    out = defaultdict(lambda: {"n": 0, "pts_abs_err": 0.0, "min_pred": 0.0})
    for r in P:
        if r["played"] or "MIN" not in r["m"]:
            continue
        obs = cinj.execute("""SELECT status, observed_at FROM injury_status WHERE player_id=? AND game_id=? AND observed_at < ?
                              ORDER BY observed_at""", (r["pid"], r["gid"], r["tip"])).fetchall() if cinj else []
        bad = [(s, o) for s, o in obs if s in ("OUT", "DOUBTFUL", "QUESTIONABLE", "NOT_WITH_TEAM", "SUSPENDED")]
        if not bad:
            k = "sin reporte antes del inicio (decisión técnica / baja tardía)"
        elif r["snap_at"] and bad[0][1] > r["snap_at"]:
            k = "reportado DESPUÉS de nuestro snapshot y antes del inicio"
        else:
            k = "reportado antes del snapshot (P(no juega) ya lo incorpora)"
        x = out[k]
        x["n"] += 1
        x["pts_abs_err"] += abs(r["m"].get("PTS", {"pred": 0})["pred"])
        x["min_pred"] += r["m"]["MIN"]["pred"]
    return {k: {"n": v["n"], "pts_abs_err": _r(v["pts_abs_err"], 1), "pred_minutes": _r(v["min_pred"], 1)} for k, v in out.items()}


def participation(P, unproj):
    ps = [r["p_dnp"] for r in P if r["p_dnp"] is not None]
    ys = [0.0 if r["played"] else 1.0 for r in P if r["p_dnp"] is not None]
    dnp = [r for r in P if not r["played"] and "MIN" in r["m"]]
    big = [r for r in dnp if r["m"]["MIN"]["pred"] >= 10]
    tot_pts = sum(abs(r["m"]["PTS"]["pred"] - r["m"]["PTS"]["act"]) for r in P if "PTS" in r["m"])
    dnp_pts = sum(abs(r["m"]["PTS"]["pred"]) for r in dnp if "PTS" in r["m"])
    st = defaultdict(lambda: [0, 0])
    for r in P:
        if r["status"]:
            st[r["status"]][0] += 1
            st[r["status"]][1] += (not r["played"])
    return {"p_dnp_calibration": brier_block(ps, ys, (0, .02, .1, .3, .6, 1.0001)),
            "projected_did_not_play": len(dnp), "of_them_projected_10plus_min": len(big),
            "played_not_projected": {"n": len(unproj), "minutes": _r(sum(u["min"] for u in unproj), 1), "points": _r(sum(u["pts"] for u in unproj), 1),
                                     "with_15plus_min": sum(1 for u in unproj if u["min"] >= 15)},
            "share_of_pts_abs_error_from_dnp": _r(dnp_pts / tot_pts if tot_pts else None),
            "by_pregame_status": {k: {"n": v[0], "dnp_rate": _r(v[1] / v[0])} for k, v in st.items()}}


def minutes_detail(P):
    pl = [r for r in P if r["played"] and "MIN" in r["m"]]
    by = defaultdict(list)
    for r in pl:
        x = dict(r["m"]["MIN"], gid=r["gid"])
        by[("starter" if r["started"] else "bench")].append(x)
        by["tier_" + str(r["tier"])].append(x)
        pm = x["pred"]
        by["pred_" + ("00-10" if pm < 10 else "10-20" if pm < 20 else "20-30" if pm < 30 else "30+")].append(x)
    big = [r for r in pl if abs(r["m"]["MIN"]["pred"] - r["m"]["MIN"]["act"]) >= 10]
    return {"segments": {k: summarize(v) for k, v in sorted(by.items())},
            "role_change_10plus_min": {"n": len(big), "share_of_played": _r(len(big) / max(1, len(pl))),
                                        "share_of_min_abs_error": _r(sum(abs(r["m"]["MIN"]["pred"] - r["m"]["MIN"]["act"]) for r in big)
                                                                     / max(1e-9, sum(abs(r["m"]["MIN"]["pred"] - r["m"]["MIN"]["act"]) for r in pl)))}}


def components(P):
    """EXPLORATORY Shapley split (played players with forecast and real minutes > 0)."""
    out = {}
    for mk in ("PTS", "REB", "AST", "3PM", "FGA", "3PA", "FTA"):
        acc, n, sse, cb = defaultdict(float), 0, 0.0, defaultdict(list)
        for r in P:
            if not r["played"] or mk not in r["m"] or "MIN" not in r["m"]:
                continue
            mh, ma = r["m"]["MIN"]["pred"], r["m"]["MIN"]["act"]
            if not mh or mh <= 0 or ma <= 0:
                continue
            sh, sa = r["m"][mk]["pred"], r["m"][mk]["act"]
            if mk == "PTS" and all(k in r["m"] for k in ("FGA", "FTA")):
                th, ta = r["m"]["FGA"]["pred"] + .44 * r["m"]["FTA"]["pred"], r["m"]["FGA"]["act"] + .44 * r["m"]["FTA"]["act"]
                if th <= 0:
                    continue
                pred = {"MINUTES": mh, "VOLUME": th / mh, "EFFICIENCY": sh / th}
                real = {"MINUTES": ma, "VOLUME": ta / ma, "EFFICIENCY": (sa / ta) if ta > 0 else sh / th}
                f = lambda d: d["MINUTES"] * d["VOLUME"] * d["EFFICIENCY"]  # noqa: E731
            else:
                pred, real = {"MINUTES": mh, "RATE": sh / mh}, {"MINUTES": ma, "RATE": sa / ma}
                f = lambda d: d["MINUTES"] * d["RATE"]  # noqa: E731
            for k, v in shapley(pred, real, f).items():
                acc[k] += v
            for k in pred:
                cb[k].append((pred[k], real[k]))
            sse += (sh - sa) ** 2
            n += 1
        # rows not covered above: DNP / zero real minutes (participation)
        part = sum((r["m"][mk]["pred"] - r["m"][mk]["act"]) ** 2 for r in P if mk in r["m"] and (not r["played"] or (r["m"].get("MIN", {}).get("act") or 0) <= 0))
        total = sse + part
        bias = {k: {"pred_mean": _r(np.mean([p for p, _ in v]), 4), "real_mean": _r(np.mean([q for _, q in v]), 4)} for k, v in cb.items()}
        agg = defaultdict(float)
        for r in P:
            if r["played"] and mk in r["m"] and all(k in r["m"] for k in ("MIN", "FGA", "FTA")):
                for k, src in (("MIN", "MIN"), ("STAT", mk), ("FGA", "FGA"), ("FTA", "FTA")):
                    agg["pred_" + k] += r["m"][src]["pred"]
                    agg["real_" + k] += r["m"][src]["act"]
        if agg:
            tp, ta_ = agg["pred_FGA"] + .44 * agg["pred_FTA"], agg["real_FGA"] + .44 * agg["real_FTA"]
            bias["AGGREGATE"] = {"stat_per_36_pred": _r(36 * agg["pred_STAT"] / agg["pred_MIN"], 3), "stat_per_36_real": _r(36 * agg["real_STAT"] / agg["real_MIN"], 3),
                                 "minutes_pred": _r(agg["pred_MIN"], 0), "minutes_real": _r(agg["real_MIN"], 0)}
            if mk == "PTS":
                bias["AGGREGATE"].update({"tsa_per_36_pred": _r(36 * tp / agg["pred_MIN"], 3), "tsa_per_36_real": _r(36 * ta_ / agg["real_MIN"], 3),
                                          "pts_per_tsa_pred": _r(agg["pred_STAT"] / tp, 4), "pts_per_tsa_real": _r(agg["real_STAT"] / ta_, 4)})
        out[mk] = {"n": n, "component_means": bias, "mse_played": _r(sse / max(n, 1)), "share": {**{k: _r(v / total) for k, v in acc.items()}, "PARTICIPATION": _r(part / total) if total else None},
                   "residual_check": _r((sse - sum(acc.values())) / max(sse, 1e-9), 4)}
    return out


def game_tables(G):
    out = {k: summarize([g["m"][k] for g in G if k in g["m"]]) for k in GMKTS}
    out["p_home_win"] = brier_block([g["p_home_win"] for g in G if g["p_home_win"] is not None], [g["home_win"] for g in G if g["p_home_win"] is not None])
    return out


def total_components(G):
    """EXPLORATORY: pace vs efficiency for the game total, home vs away, league environment by week, injuries."""
    rows, acc = [], defaultdict(float)
    for g in G:
        pe, T = g["pace"], g["m"].get("TOTAL")
        if not (pe and T and g["poss"]):
            continue
        ppp_h = pe.get("ppp_home_mean"), pe.get("ppp_away_mean")
        if None in ppp_h or not pe.get("poss_mean"):
            continue
        pred = {"PACE": pe["poss_mean"], "EFFICIENCY": (ppp_h[0] + ppp_h[1])}
        real = {"PACE": g["poss"], "EFFICIENCY": T["act"] / g["poss"]}
        f = lambda d: d["PACE"] * d["EFFICIENCY"]  # noqa: E731
        for k, v in shapley(pred, real, f).items():
            acc[k] += v
        rows.append({"pace_err": pe["poss_mean"] - g["poss"], "ppp_err": pred["EFFICIENCY"] / 2 - real["EFFICIENCY"] / 2,
                     "tot_err": T["pred"] - T["act"], "sim_vs_pub": f(pred) - T["pred"]})
    tot = sum(acc.values())
    weeks = defaultdict(list)
    for g in G:
        if "TOTAL" in g["m"]:
            d = datetime.fromisoformat(g["date"])
            weeks[f"{d.isocalendar()[0]}-W{d.isocalendar()[1]:02d}"].append(g["m"]["TOTAL"]["pred"] - g["m"]["TOTAL"]["act"])
    inj = defaultdict(list)
    for g in G:
        if "TOTAL" in g["m"]:
            inj["0-3 en reporte" if g["n_doubt_out"] <= 3 else "4-6 en reporte" if g["n_doubt_out"] <= 6 else "7+ en reporte"].append(g["m"]["TOTAL"]["pred"] - g["m"]["TOTAL"]["act"])
    era = defaultdict(list)
    for g in G:
        if "TOTAL" in g["m"]:
            era["datos oficiales (< 28 nov)" if g["date"] < STALE_FROM else "tasas congeladas (>= 28 nov)"].append(g["m"]["TOTAL"]["pred"] - g["m"]["TOTAL"]["act"])
    hb = [g["m"]["HOME_PTS"]["pred"] - g["m"]["HOME_PTS"]["act"] for g in G if "HOME_PTS" in g["m"]]
    ab = [g["m"]["AWAY_PTS"]["pred"] - g["m"]["AWAY_PTS"]["act"] for g in G if "AWAY_PTS" in g["m"]]
    return {"games_with_possessions": len(rows),
            "pace_bias_poss": _r(np.mean([r["pace_err"] for r in rows])) if rows else None,
            "ppp_bias_per_team": _r(np.mean([r["ppp_err"] for r in rows]), 4) if rows else None,
            "total_bias_these_games": _r(np.mean([r["tot_err"] for r in rows])) if rows else None,
            "sim_poss_x_ppp_minus_published_total": _r(np.mean([r["sim_vs_pub"] for r in rows])) if rows else None,
            "share_sq_error": {k: _r(v / tot) for k, v in acc.items()} if tot else None,
            "home_pts_bias": _r(np.mean(hb)) if hb else None, "away_pts_bias": _r(np.mean(ab)) if ab else None,
            "total_bias_by_week": {k: {"n": len(v), "bias": _r(np.mean(v))} for k, v in sorted(weeks.items())},
            "total_bias_by_injuries": {k: {"n": len(v), "bias": _r(np.mean(v)), "mae": _r(np.mean(np.abs(v)))} for k, v in inj.items()},
            "total_bias_by_data_era": {k: {"n": len(v), "bias": _r(np.mean(v)), "mae": _r(np.mean(np.abs(v)))} for k, v in era.items()}}


def errors_by_era(P):
    out = {}
    for era, f in (("datos oficiales (< 28 nov)", lambda d: d < STALE_FROM), ("tasas congeladas (>= 28 nov)", lambda d: d >= STALE_FROM)):
        out[era] = {mk: summarize([dict(r["m"][mk], gid=r["gid"]) for r in P if mk in r["m"] and r["played"] and f(r["date"])]) for mk in ("MIN", "PTS", "REB", "AST", "FGA", "3PA", "FTA")}
    return out


def by_competition(P, G):
    """V47 NBA Cup: the same errors split by competition and phase (REGULAR, NBA_CUP_GROUP, NBA_CUP_KNOCKOUT); the
    starters' minutes show whether knockout rotations differ from what the model expected (measured, never assumed)."""
    out = {}
    keys = sorted({competition_key(r["gid"]) for r in P} | {competition_key(g["gid"]) for g in G})
    for k in keys:
        pk = [r for r in P if competition_key(r["gid"]) == k and r["played"]]
        gk = [g for g in G if competition_key(g["gid"]) == k]
        blk = {"games": len({r["gid"] for r in pk} | {g["gid"] for g in gk})}
        for mk in ("MIN", "PTS", "REB", "AST", "PRA"):
            s = summarize([dict(r["m"][mk], gid=r["gid"]) for r in pk if mk in r["m"]])
            blk[mk] = {x: s.get(x) for x in ("n", "mae", "bias", "crps", "cov80")}
        s = summarize([dict(r["m"]["MIN"], gid=r["gid"]) for r in pk if "MIN" in r["m"] and r["started"]])
        blk["MIN_starters"] = {x: s.get(x) for x in ("n", "mae", "bias")}
        for mk in ("TOTAL", "MARGIN"):
            s = summarize([g["m"][mk] for g in gk if mk in g["m"]])
            blk["GAME_" + mk] = {x: s.get(x) for x in ("n", "mae", "bias", "crps", "cov80")}
        out[k] = blk
    return out


def paired(PC, GC, PS, GS):
    """Shadow - Champion on the same (game, player, market) of players who played; and the same games."""
    idx = {(r["gid"], r["pid"]): r for r in PC if r["played"]}
    out, games = {}, set()
    for mk in PMKTS:
        dm, dc = defaultdict(list), defaultdict(list)
        for r in PS:
            c = idx.get((r["gid"], r["pid"]))
            if not (r["played"] and c and mk in r["m"] and mk in c["m"]):
                continue
            s, ch = r["m"][mk], c["m"][mk]
            dm[r["gid"]].append(abs(s["pred"] - s["act"]) - abs(ch["pred"] - ch["act"]))
            if s.get("crps") is not None and ch.get("crps") is not None:
                dc[r["gid"]].append(s["crps"] - ch["crps"])
            games.add(r["gid"])
        if dm:
            n = len(dm)
            out[mk] = {"n": sum(len(v) for v in dm.values()), "games": n, "mae_diff": _r(np.mean([x for v in dm.values() for x in v]), 4),
                       "mae_ci95": _boot(dm), "crps_diff": _r(np.mean([x for v in dc.values() for x in v]), 4) if dc else None,
                       "crps_ci95": _boot(dc) if dc else None}
            ci = out[mk]["mae_ci95"]
            out[mk]["verdict"] = "PENDING" if n < MIN_GAMES else ("MEJORA" if ci and ci[1] < 0 else "EMPEORA" if ci and ci[0] > 0 else "SIN DIFERENCIA CLARA")
    gi = {g["gid"]: g for g in GC}
    for k in GMKTS:
        dm, dc = defaultdict(list), defaultdict(list)
        for g in GS:
            c = gi.get(g["gid"])
            if not (c and k in g["m"] and k in c["m"]):
                continue
            dm[g["gid"]].append(abs(g["m"][k]["pred"] - g["m"][k]["act"]) - abs(c["m"][k]["pred"] - c["m"][k]["act"]))
            if g["m"][k].get("crps") is not None and c["m"][k].get("crps") is not None:
                dc[g["gid"]].append(g["m"][k]["crps"] - c["m"][k]["crps"])
        if dm:
            n = len(dm)
            ci = _boot(dm)
            out["GAME_" + k] = {"games": n, "mae_diff": _r(np.mean([v[0] for v in dm.values()]), 3), "mae_ci95": ci,
                                "crps_diff": _r(np.mean([v[0] for v in dc.values()]), 4) if dc else None, "crps_ci95": _boot(dc) if dc else None,
                                "bias_shadow": _r(np.mean([g["m"][k]["pred"] - g["m"][k]["act"] for g in GS if g["gid"] in dm])),
                                "bias_champion": _r(np.mean([gi[g["gid"]]["m"][k]["pred"] - gi[g["gid"]]["m"][k]["act"] for g in GS if g["gid"] in dm])),
                                "verdict": "PENDING" if n < MIN_GAMES else ("MEJORA" if ci and ci[1] < 0 else "EMPEORA" if ci and ci[0] > 0 else "SIN DIFERENCIA CLARA")}
    bs = defaultdict(list)
    for g in GS:
        c = gi.get(g["gid"])
        if c and g["p_home_win"] is not None and c["p_home_win"] is not None:
            bs[g["gid"]].append((g["p_home_win"] - g["home_win"]) ** 2 - (c["p_home_win"] - c["home_win"]) ** 2)
    if bs:
        out["P_HOME_WIN_brier"] = {"games": len(bs), "diff": _r(np.mean([v[0] for v in bs.values()]), 4), "ci95": _boot(bs)}
    return out, len(games | set(gi) & {g["gid"] for g in GS})


def main(path):
    boxes = final_boxes(D)
    live = os.path.join(D, "live")
    dbs = {"CHAMPION": os.path.join(live, "prospective.db")}
    for f in sorted(glob.glob(os.path.join(live, "shadow_*.db"))):
        dbs[os.path.basename(f)[7:-3].replace("STACK_", "")] = f
    cg = sqlite3.connect(f"file:{dbs['CHAMPION']}?mode=ro", uri=True)
    games = cg.execute("SELECT game_id, game_date_et, tip_utc, home_poss, away_poss FROM games WHERE tip_utc < ? ORDER BY tip_utc", (NOW,)).fetchall()
    res = {"generated_at": NOW[:19] + "Z", "rule": __doc__.split("\n\n")[1].strip(), "min_games": MIN_GAMES, "boxes_verified": len(boxes), "models": {}}
    data = {}
    for name, f in dbs.items():
        try:
            m = Model(sqlite3.connect(f"file:{f}?mode=ro", uri=True))
            P, G, U = collect(name, m, games, boxes)
        except sqlite3.Error as e:                      # an old shadow without some table: reported, never fatal
            res["models"][name] = {"error": str(e)}
            continue
        if not P and not G:
            continue
        data[name] = (P, G)
        dates = sorted({r["date"] for r in P} | {g["date"] for g in G})
        block = {"games": len({r["gid"] for r in P} | {g["gid"] for g in G}), "from": dates[0] if dates else None, "to": dates[-1] if dates else None,
                 "players": player_tables(P), "games_markets": game_tables(G)}
        if name in ("CHAMPION", "V14_USAGE", "V17_BOX_VOLUME"):
            block["by_competition"] = by_competition(P, G)
        if name in ("CHAMPION", "V17_BOX_VOLUME"):
            block["participation"] = participation(P, U)
            block["participation"]["dnp_by_information"] = dnp_reasons(P, cg)
            block["minutes"] = minutes_detail(P)
            block["exploratory_components"] = components(P)
            block["exploratory_totals"] = total_components(G)
            block["errors_by_data_era"] = errors_by_era(P)
        res["models"][name] = block
    PC, GC = data.get("CHAMPION", ([], []))
    res["paired_vs_champion"] = {}
    for name, (PS, GS) in data.items():
        if name == "CHAMPION":
            continue
        pr, _ = paired(PC, GC, PS, GS)
        res["paired_vs_champion"][name] = pr
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    json.dump(res, open(path, "w"), indent=1, default=str)
    ch = res["models"].get("CHAMPION", {})
    print(json.dumps({"champion_games": ch.get("games"), "models": {k: v.get("games") for k, v in res["models"].items() if isinstance(v, dict)}}))


if __name__ == "__main__":
    main(sys.argv[1])
