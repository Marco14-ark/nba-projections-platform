"""Prospective Player Props audit (read-only). Only snapshots frozen BEFORE tip, only official box scores.

For every settled PROSPECTIVE game: the pregame snapshot and the scenario label the settlement used; every player who
played; markets PTS REB AST 3PM PRA PR PA RA FGA FGM 3PA (+ minutes). Metrics per market: n, MAE, bias, RMSE, CRPS
(exact, from the stored 10,000-simulation counts), P10-P90 / P25-P75 coverage, PIT histogram, error by projection
range, by role (official starter / bench / role change >= 10 min), paired comparison vs a simple pregame baseline
(player's last-10 average before tip) and vs every shadow on the SAME player-games, with game-clustered bootstrap 95% CIs.
Over/Under calibration uses ONLY real pre-tip lines from the prospective ledger (else INSUFFICIENT DATA).
Error diagnosis: minutes vs per-minute rate, wrong starters, late absences, biggest misses.
Groups are never mixed: prospective frozen snapshots only; pending games (no official box yet) are counted apart.
  python scripts/eval/props_audit.py OUT.json"""
import gzip, json, math, os, sqlite3, sys
from collections import defaultdict
from datetime import datetime, timezone
import numpy as np
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from nba_platform.core.timeutil import iso_duration_minutes

D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")
MKTS = ("PTS", "REB", "AST", "3PM", "PRA", "PR", "PA", "RA", "FGA", "FGM", "3PA")
STAT = {"PTS": ("pts",), "REB": ("reb",), "AST": ("ast",), "3PM": ("fg3m",), "PRA": ("pts", "reb", "ast"), "PR": ("pts", "reb"),
        "PA": ("pts", "ast"), "RA": ("reb", "ast"), "FGA": ("fga",), "FGM": ("fgm",), "3PA": ("fg3a",)}
MIN_N = 200            # below this a market shows INSUFFICIENT DATA for comparisons
rng = np.random.default_rng(11)


def boxes(arch):
    """Final boxes: official archive + accepted alternate boxes (nba_platform.results.finals). arch locates the data dir."""
    from nba_platform.results.finals import final_boxes
    out = {}
    for gid, g in final_boxes(os.path.dirname(os.path.dirname(arch))).items():
        rows = {}
        for side in ("homeTeam", "awayTeam"):
            for p in g[side]["players"]:
                st = p.get("statistics") or {}
                v = lambda k: st.get(k, 0) or 0
                rows[f"P{p['personId']}"] = {"played": str(p.get("played", "0")) == "1", "starter": str(p.get("starter", "0")) == "1",
                                            "starter_known": p.get("starter") is not None,
                                            "team": g[side]["teamId"], "min": iso_duration_minutes(st.get("minutes")) or 0.0,
                                            "pts": v("points"), "reb": v("reboundsTotal"), "ast": v("assists"), "fg3m": v("threePointersMade"),
                                            "fga": v("fieldGoalsAttempted"), "fgm": v("fieldGoalsMade"), "fg3a": v("threePointersAttempted")}
        out[gid] = {"tip": g.get("gameTimeUTC"), "rows": rows, "source": g.get("_source")}
    return out


def crps(lo, counts, y):
    c = np.asarray(counts, float)
    F = np.cumsum(c) / c.sum()
    v = lo + np.arange(len(c))
    # integer support: CRPS = sum_k (F(k) - 1{y <= k})^2 over the whole support (+ tails outside are 0 by construction)
    lo_k, hi_k = min(v[0], int(math.floor(y))), max(v[-1], int(math.ceil(y)))
    s = 0.0
    for k in range(lo_k, hi_k + 1):
        Fk = 0.0 if k < v[0] else (1.0 if k > v[-1] else F[k - v[0]])
        s += (Fk - (1.0 if y <= k else 0.0)) ** 2
    return s


def pit(lo, counts, y):
    c = np.asarray(counts, float); n = c.sum(); v = lo + np.arange(len(c))
    below, eq = c[v < y].sum() / n, c[v == y].sum() / n
    return below + rng.random() * eq                  # randomized PIT for discrete outcomes


def pregame(c, gid, tip):
    r = c.execute("SELECT snapshot_id, created_at, context FROM forecast_snapshots WHERE game_id=? AND created_at < ? ORDER BY created_at DESC LIMIT 1",
                  (gid, tip)).fetchone()
    return r


def label_for(c, sid):
    r = c.execute("SELECT settled_label FROM settlements WHERE snapshot_id=? AND component='PROPS' LIMIT 1", (sid,)).fetchone()
    if r:
        return r[0]
    r = c.execute("SELECT published_label FROM forecast_publications WHERE snapshot_id=? AND component='PROPS'", (sid,)).fetchone()
    return r[0] if r else None


def collect(dbp, B, games, with_dist=True):
    """-> rows keyed (gid, pid, market): {mean, p10, p25, p75, p90, crps, pit, min_proj, p_dnp}"""
    c = sqlite3.connect(f"file:{dbp}?mode=ro", uri=True)
    out, meta = {}, {}
    for gid, tip in games:
        s = pregame(c, gid, tip)
        if not s:
            continue
        sid, made, ctx = s
        lab = label_for(c, sid)
        if lab is None:
            continue
        ctx = json.loads(ctx or "{}")
        starters = set()
        for side in ("home", "away"):
            try:
                starters |= set(ctx["scenarios"][side][0]["starters"])
            except (KeyError, IndexError, TypeError):
                pass
        meta[gid] = {"snapshot_id": sid, "created_at": made, "window": sid.split(":")[1] if ":" in sid else None, "starters": starters}
        dist = {}
        if with_dist:
            for pid, mk, lo, cnt in c.execute("SELECT player_id, market, lo, counts FROM prop_distributions WHERE snapshot_id=? AND scenario=?", (sid, lab)):
                dist[(pid, mk)] = (lo, json.loads(cnt))
        for r in c.execute("SELECT player_id, market, mean, p10, p25, p75, p90, minutes_mean, p_dnp FROM prop_forecasts WHERE snapshot_id=? AND scenario=?", (sid, lab)):
            pid, mk = r[0], r[1]
            box = B[gid]["rows"].get(pid)
            if mk not in MKTS or not box or not box["played"]:
                continue                                   # props on non-participants are void
            y = float(sum(box[k] for k in STAT[mk]))
            d = dist.get((pid, mk))
            out[(gid, pid, mk)] = {"mean": r[2], "p10": r[3], "p25": r[4], "p75": r[5], "p90": r[6], "y": y, "min_proj": r[7], "p_dnp": r[8],
                                   "crps": crps(d[0], d[1], y) if d else None, "pit": pit(d[0], d[1], y) if d else None,
                                   "starter": box["starter"] if box.get("starter_known", True) else None, "min": box["min"],
                                   "proj_starter": pid in starters, "source": B[gid].get("source")}
    return out, meta


def boot_ci(per_game, n=2000):
    """per_game: {gid: [values]} -> 95% CI of the mean with games resampled (controls within-game dependence)."""
    gs = list(per_game)
    if len(gs) < 5:
        return [None, None]
    sums = np.array([sum(per_game[g]) for g in gs]); cnts = np.array([len(per_game[g]) for g in gs])
    idx = rng.integers(0, len(gs), (n, len(gs)))
    m = sums[idx].sum(1) / cnts[idx].sum(1)
    return [float(np.percentile(m, 2.5)), float(np.percentile(m, 97.5))]


def summarize(rows):
    e = np.array([r["mean"] - r["y"] for r in rows]); y = np.array([r["y"] for r in rows])
    cr = [r["crps"] for r in rows if r["crps"] is not None]
    cov80 = np.mean([r["p10"] <= r["y"] <= r["p90"] for r in rows]); cov50 = np.mean([r["p25"] <= r["y"] <= r["p75"] for r in rows])
    pits = np.array([r["pit"] for r in rows if r["pit"] is not None])
    return {"n": len(rows), "mae": float(np.abs(e).mean()), "bias": float(e.mean()), "rmse": float(np.sqrt((e ** 2).mean())),
            "mean_actual": float(y.mean()), "crps": float(np.mean(cr)) if cr else None, "cov_p10_p90": float(cov80), "cov_p25_p75": float(cov50),
            "pit_hist": np.histogram(pits, bins=10, range=(0, 1))[0].tolist() if len(pits) else None}


def baseline(B, gid, pid, mk, tip, idx):
    """Simple pregame baseline: player's average over his last 10 official games before tip (>= 3 games)."""
    prev = [g for g in idx.get(pid, []) if g[0] < tip][-10:]
    if len(prev) < 3:
        return None
    return float(np.mean([sum(r[k] for k in STAT[mk]) for _, r in prev]))


def main():
    out_p = sys.argv[1]
    B = boxes(os.path.join(D, "s2627", "nba_2026_27_pbp_box.jsonl.gz"))
    pdb = os.path.join(D, "live", "prospective.db")
    c = sqlite3.connect(f"file:{pdb}?mode=ro", uri=True)
    c.row_factory = sqlite3.Row
    settled = [tuple(r) for r in c.execute("""SELECT DISTINCT s.game_id, g.tip_utc FROM settlements s JOIN games g ON g.game_id=s.game_id
                                       WHERE s.category='PROSPECTIVE' ORDER BY g.tip_utc""")]
    games = [(gid, tip) for gid, tip in settled if gid in B]
    now = datetime.now(timezone.utc).isoformat()
    pending = c.execute("""SELECT COUNT(DISTINCT f.game_id) FROM forecast_snapshots f JOIN games g ON g.game_id=f.game_id
                           WHERE f.created_at < g.tip_utc AND g.tip_utc < ? AND g.game_id NOT IN (SELECT DISTINCT game_id FROM settlements)""",
                        (now,)).fetchone()[0]
    champ, meta = collect(pdb, B, games)
    # player game index for the baseline (official boxes only, in time order)
    idx = defaultdict(list)
    for gid, b in sorted(B.items(), key=lambda kv: kv[1]["tip"] or ""):
        for pid, r in b["rows"].items():
            if r["played"]:
                idx[pid].append((b["tip"], r))
    rep = {"generated_at": now, "group": "PROSPECTIVE (snapshots frozen before tip, official boxes)", "games_evaluated": len({k[0] for k in champ}),
           "games_pending_official_box": pending, "props_evaluated": len(champ), "dates": [games[0][1][:10], games[-1][1][:10]] if games else None,
           "windows": dict(sorted({w: sum(1 for m in meta.values() if m["window"] == w) for w in {m["window"] for m in meta.values()}}.items())),
           "markets": {}, "minutes": {}, "baseline_rule": "last-10 official-game average before tip (>= 3 games)", "min_n_for_verdicts": MIN_N}
    by = defaultdict(list)
    for (gid, pid, mk), r in champ.items():
        by[mk].append({**r, "gid": gid, "pid": pid})
    tipof = dict(games)
    for mk in MKTS:
        rows = by.get(mk, [])
        if not rows:
            rep["markets"][mk] = {"n": 0, "status": "INSUFFICIENT DATA"}
            continue
        m = summarize(rows)
        m["status"] = "OK" if len(rows) >= MIN_N else "INSUFFICIENT DATA"
        # error by projection range (quintiles of the projected mean)
        qs = np.quantile([r["mean"] for r in rows], [0, .2, .4, .6, .8, 1])
        m["by_projection"] = []
        for a, b in zip(qs[:-1], qs[1:]):
            sel = [r for r in rows if a <= r["mean"] <= b]
            if sel:
                e = np.array([r["mean"] - r["y"] for r in sel])
                m["by_projection"].append({"range": [round(float(a), 1), round(float(b), 1)], "n": len(sel), "mae": float(np.abs(e).mean()), "bias": float(e.mean())})
        roles = {"Titulares": [r for r in rows if r["starter"] is True], "Suplentes": [r for r in rows if r["starter"] is False],
                 "Cambio de rol (|ΔMIN| ≥ 10)": [r for r in rows if r["min_proj"] is not None and abs(r["min"] - r["min_proj"]) >= 10]}
        m["by_role"] = {k: {"n": len(v), "mae": float(np.mean([abs(r["mean"] - r["y"]) for r in v])), "bias": float(np.mean([r["mean"] - r["y"] for r in v]))}
                        for k, v in roles.items() if v}
        # paired: champion vs baseline (same player-games), game-clustered CI of the MAE difference
        pg = defaultdict(list)
        for r in rows:
            bl = baseline(B, r["gid"], r["pid"], mk, tipof[r["gid"]], idx)
            if bl is not None:
                pg[r["gid"]].append(abs(r["mean"] - r["y"]) - abs(bl - r["y"]))
        nb = sum(len(v) for v in pg.values())
        m["vs_baseline"] = {"n": nb, "mae_diff": float(np.mean([x for v in pg.values() for x in v])) if nb else None, "ci95": boot_ci(pg),
                            "note": "negative = Champion better"}
        rep["markets"][mk] = m
    # minutes (all projected players incl. DNP, from settlements)
    mins = [dict(r) for r in c.execute("""SELECT game_id, player_id, pred_mean, p10, p90, actual FROM settlements
                                          WHERE category='PROSPECTIVE' AND market='MIN'""")]
    if mins:
        e = np.array([r["pred_mean"] - r["actual"] for r in mins])
        rep["minutes"] = {"n": len(mins), "mae": float(np.abs(e).mean()), "bias": float(e.mean()), "rmse": float(np.sqrt((e ** 2).mean())),
                          "cov_p10_p90": float(np.mean([r["p10"] <= r["actual"] <= r["p90"] for r in mins])),
                          "dnp_projected_15plus": sum(1 for r in mins if r["actual"] == 0 and r["pred_mean"] >= 15)}
    # shadows: same games, same players, same markets
    rep["shadows"] = {}
    for f in sorted(os.listdir(os.path.join(D, "live"))):
        if not (f.startswith("shadow_") and f.endswith(".db")):
            continue
        sh, _ = collect(os.path.join(D, "live", f), B, games, with_dist=True)
        res = {}
        for mk in MKTS:
            pg_mae, pg_crps = defaultdict(list), defaultdict(list)
            for (gid, pid, m2), r in sh.items():
                cr = champ.get((gid, pid, m2))
                if m2 != mk or not cr:
                    continue
                pg_mae[gid].append(abs(r["mean"] - r["y"]) - abs(cr["mean"] - cr["y"]))
                if r["crps"] is not None and cr["crps"] is not None:
                    pg_crps[gid].append(r["crps"] - cr["crps"])
            n = sum(len(v) for v in pg_mae.values())
            if n:
                res[mk] = {"n": n, "mae_diff": float(np.mean([x for v in pg_mae.values() for x in v])), "mae_ci95": boot_ci(pg_mae),
                           "crps_diff": float(np.mean([x for v in pg_crps.values() for x in v])) if pg_crps else None, "crps_ci95": boot_ci(pg_crps),
                           "status": "OK" if n >= MIN_N else "INSUFFICIENT DATA"}
        # minutes (all projected players incl. DNP), paired on the same game and player
        cm = {(r[0], r[1]): (r[2], r[3]) for r in c.execute("SELECT game_id, player_id, pred_mean, actual FROM settlements WHERE category='PROSPECTIVE' AND market='MIN'")}
        sc = sqlite3.connect(f"file:{os.path.join(D, 'live', f)}?mode=ro", uri=True)
        pg_min = defaultdict(list)
        for gid, pid, pm, act in sc.execute("SELECT game_id, player_id, pred_mean, actual FROM settlements WHERE market='MIN'"):
            if (gid, pid) in cm and gid in tipof:
                cpm, cact = cm[(gid, pid)]
                pg_min[gid].append(abs(pm - act) - abs(cpm - cact))
        nmin = sum(len(v) for v in pg_min.values())
        if nmin:
            res["MIN"] = {"n": nmin, "mae_diff": float(np.mean([x for v in pg_min.values() for x in v])), "mae_ci95": boot_ci(pg_min),
                          "crps_diff": None, "crps_ci95": [None, None], "status": "OK" if nmin >= MIN_N else "INSUFFICIENT DATA"}
        rep["shadows"][f[7:-3]] = {"note": "shadow minus Champion; negative = shadow better; never auto-promoted", "markets": res}
    # Over/Under against REAL pre-tip quotes: every captured quote settled (pregame_eval_summary), Over and Under apart
    ps = os.path.join(D, "odds", "pregame_eval_summary.json")
    PS = json.load(open(ps)) if os.path.exists(ps) else {"n_total": 0, "by_side": {}}
    rep["quotes_settled"] = {"source": PS.get("group"), "n_total": PS.get("n_total", 0), "voids": PS.get("voids", 0), "pushes": PS.get("pushes", 0),
                             "status": "OK" if PS.get("n_total", 0) >= MIN_N else "INSUFFICIENT DATA", "by_side": PS.get("by_side", {}),
                             "model_evidence": {m: {k: v for k, v in e.items() if k != "calibration"} for m, e in (PS.get("model_evidence") or {}).items()}}
    rep["result_sources"] = dict(__import__("collections").Counter(B[g]["source"] for g, _ in games))
    # Over/Under calibration against REAL pre-tip lines only (prospective ledger)
    ls = os.path.join(D, "odds", "ledger_summary.json")
    L = json.load(open(ls)) if os.path.exists(ls) else {"n_total": 0, "markets": {}}
    rep["over_under"] = {"source": "prospective ledger (lines known when the forecast was frozen)", "n_total": L.get("n_total", 0),
                         "status": "OK" if L.get("n_total", 0) >= MIN_N else "INSUFFICIENT DATA",
                         "markets": {k: {x: v.get(x) for x in ("n", "n_push", "brier_model", "brier_ci95", "logloss_model", "logloss_decision_novig",
                                                               "logloss_diff_ci95", "calibration", "flat_roi_all_sides")} for k, v in (L.get("markets") or {}).items()}}
    # diagnosis (PTS/REB/AST): minutes vs rate, starters, late absences, biggest misses
    diag = {}
    for mk in ("PTS", "REB", "AST", "PRA"):
        rows = by.get(mk, [])
        ok = [r for r in rows if r["min_proj"] and r["min_proj"] > 0]
        if not ok:
            continue
        raw = np.array([abs(r["mean"] - r["y"]) for r in ok])
        scaled = np.array([abs(r["mean"] * r["min"] / r["min_proj"] - r["y"]) for r in ok])
        wrong_start = [r for r in ok if r["starter"] is not None and r["proj_starter"] != r["starter"]]
        diag[mk] = {"n": len(ok), "mae": float(raw.mean()), "mae_if_minutes_known": float(scaled.mean()),
                    "share_of_error_from_minutes": float(1 - scaled.mean() / raw.mean()) if raw.mean() else None,
                    "starter_mismatch": {"n": len(wrong_start), "rate": len(wrong_start) / len(ok),
                                         "mae": float(np.mean([abs(r["mean"] - r["y"]) for r in wrong_start])) if wrong_start else None}}
    names = {r[0]: r[1] for r in c.execute("SELECT player_id, full_name FROM players")}
    big = sorted(by.get("PTS", []), key=lambda r: -abs(r["mean"] - r["y"]))[:15]
    rep["diagnosis"] = diag
    rep["largest_pts_misses"] = [{"game_id": r["gid"], "player_id": r["pid"], "player": names.get(r["pid"], r["pid"]), "projected": round(r["mean"], 1), "actual": r["y"],
                                  "min_proj": round(r["min_proj"] or 0, 1), "min_actual": round(r["min"], 1), "starter_proj": r["proj_starter"],
                                  "starter_actual": r["starter"],
                                  "tags": [t for t, on in (("minutos", abs(r["min"] - (r["min_proj"] or 0)) >= 8), ("titularidad", r["starter"] is not None and r["proj_starter"] != r["starter"]),
                                                          ("eficiencia/volumen", abs(r["min"] - (r["min_proj"] or 0)) < 8)) if on]} for r in big]
    # evolution by date (PTS MAE per day)
    ev = defaultdict(list)
    for r in by.get("PTS", []):
        ev[(tipof[r["gid"]] or "")[:10]].append(abs(r["mean"] - r["y"]))
    rep["evolution_pts_mae"] = [{"date": d, "n": len(v), "mae": float(np.mean(v))} for d, v in sorted(ev.items())]
    json.dump(rep, open(out_p, "w"), indent=1, default=float)
    print(json.dumps({"games": rep["games_evaluated"], "props": rep["props_evaluated"], "pending": pending,
                      "mae": {k: round(v.get("mae", 0), 2) for k, v in rep["markets"].items() if v.get("n")}}))


if __name__ == "__main__":
    main()
