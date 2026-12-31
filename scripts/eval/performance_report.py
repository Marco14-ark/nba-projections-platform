"""Real performance of what the page PUBLISHED before tip (V24).

  python scripts/eval/performance_report.py OUT_JSON [--from YYYY-MM-DD --to YYYY-MM-DD]

Unit of evaluation: the Champion's LAST pregame snapshot of each game (what the page showed at tip). A player/market is
one observation (never one per snapshot). Published scenario = the PROPS publication label (MIX/BASE); a CONDITIONAL
publication (several scenarios shown, none weighted) is evaluated on its primary scenario and counted apart.
Results: official NBA boxes, else alternate boxes accepted by the verified results cycle (source recorded).
Quotes: the permanent ledger, current revision, only quotes captured before tip and paired with the snapshot in force
at capture; one independent decision per (game, player/team side, market) = the earliest capture (book name breaks
ties) - never the best price or the best snapshot. Hypothetical returns are not bets placed.
Nothing here is reconstructed after tip: the post-game data is used only to score."""
import json, math, os, sqlite3, sys
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
import numpy as np
from nba_platform.core.timeutil import iso_duration_minutes
from nba_platform.results.finals import final_boxes, final_scores

D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")
STAT = {"PTS": ("points",), "REB": ("reboundsTotal",), "AST": ("assists",), "3PM": ("threePointersMade",),
        "PRA": ("points", "reboundsTotal", "assists"), "PR": ("points", "reboundsTotal"), "PA": ("points", "assists"),
        "RA": ("reboundsTotal", "assists"), "FGA": ("fieldGoalsAttempted",), "FGM": ("fieldGoalsMade",), "3PA": ("threePointersAttempted",)}
MARKETS = list(STAT)
MIN_N = 30                     # below this a metric is shown as INSUFFICIENT SAMPLE


def _dt(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def boot(groups, f, n=1000, seed=11):
    keys = [k for k in groups if len(groups[k])]
    if len(keys) < 5:
        return None
    rng = np.random.default_rng(seed)
    vals = [f([x for i in rng.integers(0, len(keys), len(keys)) for x in groups[keys[i]]]) for _ in range(n)]
    return [round(float(np.percentile(vals, 2.5)), 4), round(float(np.percentile(vals, 97.5)), 4)]


class Data:
    def __init__(self, D, d0, d1):
        self.D = D
        self.P = sqlite3.connect(f"file:{os.path.join(D, 'live', 'prospective.db')}?mode=ro", uri=True)
        self.P.row_factory = sqlite3.Row
        self.tri = {r[0]: r[1] for r in self.P.execute("SELECT team_id, tricode FROM teams")}
        self.names = {r[0]: r[1] for r in self.P.execute("SELECT player_id, full_name FROM players")}
        self.games = [dict(r) for r in self.P.execute("SELECT * FROM games WHERE game_date_et BETWEEN ? AND ? ORDER BY tip_utc", (d0, d1))]
        self.boxes = final_boxes(D)
        self.scores = final_scores(D, self.boxes)
        self.snap = {}
        for g in self.games:
            s = self.P.execute("SELECT * FROM forecast_snapshots WHERE game_id=? AND created_at < ? ORDER BY created_at DESC LIMIT 1",
                               (g["game_id"], g["tip_utc"])).fetchone()
            if s:
                self.snap[g["game_id"]] = dict(s)
        lp = os.path.join(D, "odds", "settlement_ledger.db")
        self.ledger = []
        if os.path.exists(lp):
            L = sqlite3.connect(f"file:{lp}?mode=ro", uri=True); L.row_factory = sqlite3.Row
            gids = {g["game_id"] for g in self.games}
            self.ledger = [dict(r) for r in L.execute("SELECT * FROM ledger_current") if r["game_id"] in gids]
            L.close()
        ep = os.path.join(D, "odds", "pregame_evals.db")
        self.quoted = set()
        if os.path.exists(ep):
            E = sqlite3.connect(f"file:{ep}?mode=ro", uri=True)
            self.quoted = {r[0] for r in E.execute("SELECT DISTINCT game_id FROM evals WHERE captured_at < tip_utc")}
            self.pending_groups = Counter(r[0] for r in E.execute(
                "SELECT DISTINCT game_id, provider, book, market, team_side, player_id, side FROM evals WHERE captured_at < tip_utc"))
            E.close()
        else:
            self.pending_groups = Counter()

    def box_player(self, gid, pid):
        b = self.boxes.get(gid)
        if not b:
            return None, None
        for side in ("homeTeam", "awayTeam"):
            for p in b[side]["players"]:
                if f"P{p['personId']}" == pid:
                    return p, b.get("_source", "NBA_OFFICIAL")
        return None, b.get("_source", "NBA_OFFICIAL")


def published_label(P, sid, component):
    r = P.execute("SELECT published_label FROM forecast_publications WHERE snapshot_id=? AND component=? AND team_id=0", (sid, component)).fetchone()
    return r[0] if r and r[0] else None


# ------------------------------------------------------------------ player props
def props_rows(X):
    out = []
    for g in X.games:
        s = X.snap.get(g["game_id"])
        if not s or g["game_id"] not in X.boxes:
            continue
        sid = s["snapshot_id"]
        lab = published_label(X.P, sid, "PROPS")
        labels = sorted({r[0] for r in X.P.execute("SELECT DISTINCT scenario FROM prop_forecasts WHERE snapshot_id=?", (sid,))})
        if not labels:
            continue
        scen = lab or labels[0]
        ctx = json.loads(s["context"])
        proj_starters = set()
        for side in ("home", "away"):
            sc = (ctx.get("scenarios") or {}).get(side) or []
            if sc:
                proj_starters |= set(max(sc, key=lambda x: x.get("prob") or 0)["starters"])
        rows = defaultdict(dict)
        for r in X.P.execute("SELECT * FROM prop_forecasts WHERE snapshot_id=? AND scenario=?", (sid, scen)):
            rows[r["player_id"]][r["market"]] = dict(r)
        for pid, mk in rows.items():
            bp, src = X.box_player(g["game_id"], pid)
            if bp is None or str(bp.get("played")) == "?":
                continue                                  # unknown/ambiguous record: not scored
            st = bp.get("statistics") or {}
            played = str(bp.get("played", "0")) == "1"
            mins = iso_duration_minutes(st.get("minutes")) or 0.0
            real_starter = None if bp.get("starter") is None else str(bp.get("starter")) == "1"
            for m, f in mk.items():
                if m not in STAT:
                    continue
                if any(st.get(k) is None for k in STAT[m]) and played:
                    continue
                actual = float(sum(st.get(k) or 0 for k in STAT[m])) if played else None
                out.append({"game_id": g["game_id"], "date": g["game_date_et"], "player_id": pid, "player": X.names.get(pid, pid),
                            "team": X.tri.get(f["team_id"]), "market": m, "proj": f["mean"], "p10": f["p10"], "p25": f["p25"],
                            "p75": f["p75"], "p90": f["p90"], "proj_min": f["minutes_mean"], "p_dnp": f["p_dnp"], "actual": actual,
                            "real_min": mins if played else 0.0, "played": played, "source": src, "published": lab is not None,
                            "proj_starter": pid in proj_starters, "real_starter": real_starter, "snapshot_id": sid,
                            "window": s["refresh_window"], "snapshot_at": s["created_at"],
                            "fga_proj": (mk.get("FGA") or {}).get("mean"), "fga_real": st.get("fieldGoalsAttempted") if played else None})
    return out


def prop_metrics(rows):
    pl = [r for r in rows if r["played"]]
    if not pl:
        return {"n": 0, "status": "NO DATA"}
    e = np.array([r["proj"] - r["actual"] for r in pl])
    q50 = [r for r in pl if r["p25"] is not None and r["p75"] is not None]
    q80 = [r for r in pl if r["p10"] is not None and r["p90"] is not None]
    c50 = np.mean([r["p25"] <= r["actual"] <= r["p75"] for r in q50]) if q50 else float("nan")
    c80 = np.mean([r["p10"] <= r["actual"] <= r["p90"] for r in q80]) if q80 else float("nan")
    per_game = defaultdict(list)
    for r in pl:
        per_game[r["game_id"]].append(abs(r["proj"] - r["actual"]))
    return {"n": len(pl), "games": len(per_game), "mae": round(float(np.mean(np.abs(e))), 3), "bias_proj_minus_real": round(float(np.mean(e)), 3),
            "cover50": round(float(c50), 3) if q50 else None, "cover80": round(float(c80), 3) if q80 else None,
            "mae_ci95": boot(per_game, lambda x: float(np.mean(x))),
            "dnp": sum(1 for r in rows if not r["played"]), "status": "OK" if len(pl) >= MIN_N else "INSUFFICIENT SAMPLE"}


def decompose(r):
    """proj - real split into minutes / opportunity (FGA per minute) / efficiency (PTS per FGA) for PTS; minutes / rate
    otherwise. Exact identity: real - proj = (m-m^)o^e^ + m(o-o^)e^ + m*o*(e-e^)."""
    m, mh = r["real_min"], r["proj_min"] or 0
    if not r["played"] or mh <= 0 or m <= 0:
        return None
    if r["market"] == "PTS" and r["fga_proj"] and r["fga_real"]:
        oh, eh = r["fga_proj"] / mh, r["proj"] / r["fga_proj"]
        o, e = r["fga_real"] / m, r["actual"] / r["fga_real"]
        return {"minutes": (m - mh) * oh * eh, "opportunity": m * (o - oh) * eh, "efficiency": m * o * (e - eh)}
    rh, rr = r["proj"] / mh, r["actual"] / m
    return {"minutes": (m - mh) * rh, "rate": m * (rr - rh)}


# ------------------------------------------------------------------ O/U vs books (independent decisions)
REF = {"PLAYER": "over", "TOTAL": "over", "TEAM_TOTAL": "over", "ML": "home", "SPREAD": "home"}


def decisions(ledger):
    by = defaultdict(list)
    for r in ledger:
        if r["p_side"] is None or r["p_novig_side"] is None or r["outcome"] not in ("WIN", "LOSS", "PUSH", "VOID"):
            continue
        ref = REF["PLAYER"] if r["kind"] == "PLAYER" else REF[r["market"]]
        if r["side"] != ref:
            continue
        by[(r["game_id"], r["player_id"] or r["team_side"] or "", r["market"])].append(r)
    out = []
    for k, rs in by.items():
        r = min(rs, key=lambda x: (x["decision_captured_at"], x["book"]))      # earliest capture; book name breaks ties
        p, q = r["p_side"], r["p_novig_side"]
        pick_ref = p > q
        dec = lambda a: 1 + (a / 100 if a > 0 else 100 / -a)
        if r["outcome"] == "VOID":
            res = "VOID"
        elif r["outcome"] == "PUSH":
            res = "PUSH"
        else:
            ref_won = r["outcome"] == "WIN"
            res = "WIN" if ref_won == pick_ref else "LOSS"
        price = r["price"] if pick_ref else r["price_other"]
        ret = (dec(price) - 1 if res == "WIN" else -1.0 if res == "LOSS" else 0.0) if price is not None else None
        y = None if r["outcome"] in ("PUSH", "VOID") else (1.0 if r["outcome"] == "WIN" else 0.0)
        out.append({"game_id": r["game_id"], "date": r["game_date_et"], "market": r["market"], "kind": r["kind"],
                    "player": r["player_name"], "line": r["line"], "book": r["book"], "pick": ("over" if pick_ref else "under") if r["kind"] == "PLAYER" or r["market"] in ("TOTAL", "TEAM_TOTAL") else ("home" if pick_ref else "away"),
                    "p_ref": p, "q_ref": q, "p_pick": p if pick_ref else 1 - p, "q_pick": q if pick_ref else 1 - q,
                    "edge": (p - q) if pick_ref else (q - p), "result": res, "ret": ret, "y_ref": y})
    return out


def ou_metrics(ds):
    sc = [d for d in ds if d["result"] in ("WIN", "LOSS")]
    res = {"decisions": len(ds), "by_result": dict(Counter(d["result"] for d in ds)),
           "over_picks": sum(1 for d in ds if d["pick"] in ("over", "home")), "under_picks": sum(1 for d in ds if d["pick"] in ("under", "away")),
           "over_won": sum(1 for d in sc if d["pick"] in ("over", "home") and d["result"] == "WIN"),
           "under_won": sum(1 for d in sc if d["pick"] in ("under", "away") and d["result"] == "WIN")}
    if not sc:
        return {**res, "status": "NO DATA"}
    hit = np.mean([d["result"] == "WIN" for d in sc])
    rets = [d["ret"] for d in sc if d["ret"] is not None]
    yb = [d for d in ds if d["y_ref"] is not None]
    pg = defaultdict(list)
    for d in sc:
        if d["ret"] is not None:
            pg[d["game_id"]].append(d["ret"])
    res.update({"hit_rate": round(float(hit), 4), "roi_hypothetical": round(float(np.mean(rets)), 4) if rets else None,
                "roi_ci95": boot(pg, lambda x: float(np.mean(x))), "games": len(pg), "units": round(float(np.sum(rets)), 2) if rets else None,
                "brier_model": round(float(np.mean([(d["p_ref"] - d["y_ref"]) ** 2 for d in yb])), 4) if yb else None,
                "brier_novig": round(float(np.mean([(d["q_ref"] - d["y_ref"]) ** 2 for d in yb])), 4) if yb else None,
                # decisions within one game are correlated: the sample is the number of GAMES as much as of decisions
                "status": "OK" if len(sc) >= MIN_N and len(pg) >= 10 else "INSUFFICIENT SAMPLE"})
    return res


def bands(ds, key, edges, fmt):
    out = []
    sc = [d for d in ds if d["result"] in ("WIN", "LOSS")]
    for a, b in zip(edges[:-1], edges[1:]):
        x = [d for d in sc if a <= d[key] < b]
        if x:
            out.append({"band": fmt(a, b), "n": len(x), "hit_rate": round(float(np.mean([d["result"] == "WIN" for d in x])), 3),
                        "mean_p": round(float(np.mean([d["p_pick"] for d in x])), 3),
                        "roi": round(float(np.mean([d["ret"] for d in x if d["ret"] is not None])), 3),
                        "status": "OK" if len(x) >= MIN_N else "INSUFFICIENT SAMPLE"})
    return out


def prob_bands(ds, edges=(0.60, 0.65, 0.70, 0.75, 1.01)):
    """V26: model probability of the picked side by band: projected vs real frequency vs the book's no-vig, Brier of
    both, hypothetical ROI with game-clustered intervals, independent games. Never used to adjust probabilities."""
    out = []
    sc = [d for d in ds if d["result"] in ("WIN", "LOSS")]
    for a, b in zip(edges[:-1], edges[1:]):
        x = [d for d in sc if a <= d["p_pick"] < b]
        lab = f"{int(a * 100)}-{int(b * 100)}%" if b <= 1 else f">={int(a * 100)}%"
        if not x:
            out.append({"band": lab, "n": 0, "status": "NO DATA"})
            continue
        y = np.array([1.0 if d["result"] == "WIN" else 0.0 for d in x])
        p = np.array([d["p_pick"] for d in x]); q = np.array([d["q_pick"] for d in x])
        pg, hg = defaultdict(list), defaultdict(list)
        for d in x:
            hg[d["game_id"]].append(1.0 if d["result"] == "WIN" else 0.0)
            if d["ret"] is not None:
                pg[d["game_id"]].append(d["ret"])
        out.append({"band": lab, "n": len(x), "games": len(hg), "mean_p_model": round(float(p.mean()), 3), "hit_rate": round(float(y.mean()), 3),
                    "hit_rate_ci95": boot(hg, lambda v: float(np.mean(v))), "mean_p_novig": round(float(q.mean()), 3),
                    "brier_model": round(float(np.mean((p - y) ** 2)), 4), "brier_novig": round(float(np.mean((q - y) ** 2)), 4),
                    "roi": round(float(np.mean([d["ret"] for d in x if d["ret"] is not None])), 3) if pg else None,
                    "roi_ci95": boot(pg, lambda v: float(np.mean(v))),
                    "overconfident": bool(p.mean() - y.mean() > 0.05),
                    "status": "OK" if len(x) >= MIN_N and len(hg) >= 10 else "INSUFFICIENT SAMPLE"})
    return out


def high_prob(ds, thresholds=(0.65, 0.70)):
    """Selections whose model probability (picked side) is >= threshold: projected vs real frequency vs the book's
    no-vig, Brier of both on the picked side, hypothetical ROI with a game-clustered interval, independent games."""
    out = {}
    for t in thresholds:
        x = [d for d in ds if d["result"] in ("WIN", "LOSS") and d["p_pick"] >= t]
        if not x:
            out[f">={int(t * 100)}%"] = {"n": 0, "status": "NO DATA"}
            continue
        y = np.array([1.0 if d["result"] == "WIN" else 0.0 for d in x])
        p = np.array([d["p_pick"] for d in x]); q = np.array([d["q_pick"] for d in x])
        pg = defaultdict(list)
        for d in x:
            if d["ret"] is not None:
                pg[d["game_id"]].append(d["ret"])
        hit_g = defaultdict(list)
        for d in x:
            hit_g[d["game_id"]].append(1.0 if d["result"] == "WIN" else 0.0)
        out[f">={int(t * 100)}%"] = {"n": len(x), "games": len(pg), "mean_p_model": round(float(p.mean()), 3), "hit_rate": round(float(y.mean()), 3),
                                     "hit_rate_ci95": boot(hit_g, lambda v: float(np.mean(v))), "mean_p_novig": round(float(q.mean()), 3),
                                     "brier_model": round(float(np.mean((p - y) ** 2)), 4), "brier_novig": round(float(np.mean((q - y) ** 2)), 4),
                                     "roi": round(float(np.mean([d["ret"] for d in x if d["ret"] is not None])), 3),
                                     "roi_ci95": boot(pg, lambda v: float(np.mean(v))),
                                     "status": "OK" if len(x) >= MIN_N and len(pg) >= 10 else "INSUFFICIENT SAMPLE"}
    return out


# ------------------------------------------------------------------ game markets
def game_rows(X):
    out = []
    for g in X.games:
        s, sc = X.snap.get(g["game_id"]), X.scores.get(g["game_id"])
        if not s or not sc:
            continue
        r = X.P.execute("SELECT payload FROM game_market_forecasts WHERE snapshot_id=?", (s["snapshot_id"],)).fetchone()
        if not r:
            continue
        pay = json.loads(r[0])
        lab = published_label(X.P, s["snapshot_id"], "GAME") or sorted(pay)[0]
        m = pay[lab]["markets"]
        hs, as_ = sc["home"], sc["away"]
        mg, tot = m["margin"], m["total"]
        out.append({"game_id": g["game_id"], "date": g["game_date_et"], "game": f"{X.tri.get(g['away_team_id'])} @ {X.tri.get(g['home_team_id'])}",
                    "proj_home": m["projected_home"], "proj_away": m["projected_away"], "p_home_win": m["p_home_win"],
                    "home": hs, "away": as_, "margin_err": (m["projected_home"] - m["projected_away"]) - (hs - as_),
                    "total_err": (m["projected_home"] + m["projected_away"]) - (hs + as_),
                    "home_err": m["projected_home"] - hs, "away_err": m["projected_away"] - as_,
                    "winner_ok": (m["p_home_win"] >= 0.5) == (hs > as_),
                    "margin_in50": mg["p25"] <= hs - as_ <= mg["p75"], "margin_in80": mg["p10"] <= hs - as_ <= mg["p90"],
                    "total_in50": tot["p25"] <= hs + as_ <= tot["p75"], "total_in80": tot["p10"] <= hs + as_ <= tot["p90"],
                    "published": published_label(X.P, s["snapshot_id"], "GAME") is not None, "source": sc["source"],
                    "poss_real": ((g["home_poss"] or 0) + (g["away_poss"] or 0)) / 2 if g.get("home_poss") and g.get("away_poss") else None})
    return out


def game_metrics(gr):
    if not gr:
        return {"n": 0, "status": "NO DATA"}
    a = lambda k: np.array([x[k] for x in gr], dtype=float)
    res = {"n": len(gr), "winner_accuracy": round(float(np.mean(a("winner_ok"))), 3),
           "margin_mae": round(float(np.mean(np.abs(a("margin_err")))), 2), "margin_bias": round(float(np.mean(a("margin_err"))), 2),
           "total_mae": round(float(np.mean(np.abs(a("total_err")))), 2), "total_bias_proj_minus_real": round(float(np.mean(a("total_err"))), 2),
           "team_points_bias": round(float(np.mean(np.concatenate([a("home_err"), a("away_err")]))), 2),
           "margin_cover50": round(float(np.mean(a("margin_in50"))), 3), "margin_cover80": round(float(np.mean(a("margin_in80"))), 3),
           "total_cover50": round(float(np.mean(a("total_in50"))), 3), "total_cover80": round(float(np.mean(a("total_in80"))), 3),
           "status": "OK" if len(gr) >= MIN_N else "INSUFFICIENT SAMPLE"}
    pace = [x for x in gr if x["poss_real"]]
    res["pace_efficiency_split"] = ("not available: snapshots do not store projected possessions; real possessions exist only with "
                                    f"official play-by-play ({len(pace)} of {len(gr)} games)")
    return res


# ------------------------------------------------------------------ biggest errors with evidence-based causes
def injury_changes(P, gid, after, before):
    """REAL official status changes in (after, before): a player whose status differs from his status as of `after`
    (or who appears for the first time). The report is re-published every 15 min; identical re-publications are not news."""
    state = {}
    for r in P.execute("SELECT player_id, status FROM injury_status WHERE game_id=? AND origin='OFFICIAL' AND observed_at <= ? ORDER BY observed_at",
                       (gid, after)):
        state[r[0]] = r[1]
    out = []
    for r in P.execute("""SELECT player_id, team_id, status, observed_at FROM injury_status WHERE game_id=? AND origin='OFFICIAL'
                          AND observed_at > ? AND observed_at < ? ORDER BY observed_at""", (gid, after, before)):
        if state.get(r["player_id"]) != r["status"]:
            state[r["player_id"]] = r["status"]
            out.append(dict(r))
    return out


def top_errors(X, rows, k=10):
    pts = [r for r in rows if r["market"] == "PTS" and (r["played"] or (r["proj_min"] or 0) >= 15)]
    for r in pts:
        r["err"] = r["proj"] - (r["actual"] or 0.0)
    out = []
    g_tip = {g["game_id"]: g["tip_utc"] for g in X.games}
    for r in sorted(pts, key=lambda r: -abs(r["err"]))[:k]:
        ch = injury_changes(X.P, r["game_id"], r["snapshot_at"], g_tip[r["game_id"]])
        own = [c for c in ch if c["player_id"] == r["player_id"]]
        # a teammate's change is evidence only if the frozen snapshot gave him a real role (>= 15 projected minutes)
        pm = {x[0]: x[1] or 0 for x in X.P.execute("SELECT player_id, MAX(mean) FROM minutes_forecasts WHERE snapshot_id=? GROUP BY player_id",
                                                   (r["snapshot_id"],))}
        team_id = X.P.execute("SELECT team_id FROM minutes_forecasts WHERE snapshot_id=? AND player_id=? LIMIT 1", (r["snapshot_id"], r["player_id"])).fetchone()
        mates = [c for c in ch if c["player_id"] != r["player_id"] and team_id and c["team_id"] == team_id[0] and pm.get(c["player_id"], 0) >= 15]
        before = [dict(x) for x in X.P.execute("""SELECT player_id, status FROM injury_status WHERE game_id=? AND origin='OFFICIAL' AND observed_at <= ?
                                                  AND (player_id=? ) ORDER BY observed_at DESC LIMIT 1""", (r["game_id"], r["snapshot_at"], r["player_id"]))]
        dec = decompose({**r, "actual": r["actual"] or 0.0}) if r["played"] else None
        causes, previsible = [], None
        if not r["played"]:
            causes.append("Lesiones" if own else "Información no disponible")
            previsible = bool(own)
        else:
            if r["real_starter"] is not None and r["real_starter"] != r["proj_starter"]:
                causes.append("Titularidad")
            if dec:
                tot = sum(abs(v) for v in dec.values()) or 1
                main = max(dec, key=lambda k_: abs(dec[k_]))
                lab = {"minutes": "Minutos", "opportunity": "Oportunidad", "efficiency": "Eficiencia", "rate": "Oportunidad/eficiencia"}[main]
                if abs(dec[main]) / tot >= 0.5:
                    causes.append(lab)
            if own or mates:
                causes.append("Lesiones")
            previsible = bool(own or mates)
        out.append({"date": r["date"], "game_id": r["game_id"], "player": r["player"], "team": r["team"], "market": "PTS",
                    "projected": round(r["proj"], 1), "actual": r["actual"], "difference": round(r["err"], 1),
                    "proj_min": round(r["proj_min"] or 0, 1), "real_min": round(r["real_min"], 1),
                    "proj_starter": r["proj_starter"], "real_starter": r["real_starter"], "source": r["source"],
                    "injury_status_at_snapshot": before[0]["status"] if before else None,
                    "injury_changes_after_snapshot": [{"player": X.names.get(c["player_id"], c["player_id"]), "status": c["status"], "at": c["observed_at"]}
                                                      for c in (own + mates)][:5],
                    "decomposition": {k_: round(v, 1) for k_, v in (dec or {}).items()},
                    "probable_causes": causes or ["Sin evidencia suficiente"], "knowable_before_tip": previsible,
                    "snapshot_window": r["window"]})
    return out


# ------------------------------------------------------------------ updates / windows / injuries
def reliability(X):
    out = {}
    for g in X.games:
        tip = _dt(g["tip_utc"])
        snaps = [_dt(r[0]) for r in X.P.execute("SELECT created_at FROM forecast_snapshots WHERE game_id=? AND created_at < ?", (g["game_id"], g["tip_utc"]))]
        jobs = [dict(r) for r in X.P.execute("SELECT started_at, status FROM job_runs WHERE job=? AND started_at < ?", (f"refresh:{g['game_id']}", g["tip_utc"]))]
        ok = snaps + [_dt(j["started_at"]) for j in jobs if j["status"] in ("OK", "SKIPPED")]
        d = out.setdefault(g["game_date_et"], {"games": 0, "with_prediction": 0, "refresh_failed": 0, "refresh_ok": 0,
                                               "windows_missed": {"90M": 0, "30M": 0, "15M": 0}, "injury_news_late": 0,
                                               "injury_news_not_incorporated_before_tip": 0})
        d["games"] += 1
        d["with_prediction"] += int(bool(snaps))
        if not snaps:
            continue                                  # no prediction at all: counted above, not as missed windows
        d["refresh_failed"] += sum(1 for j in jobs if j["status"] == "FAILED")
        d["refresh_ok"] += sum(1 for j in jobs if j["status"] in ("OK", "SKIPPED"))
        for w, off in (("90M", 90), ("30M", 30), ("15M", 15)):
            if not any(e >= tip - timedelta(minutes=off) for e in ok):
                d["windows_missed"][w] += 1
        # REAL official status changes (a re-published identical status is not news) not evaluated within 45 min / before tip
        last = {}
        for c in injury_changes(X.P, g["game_id"], "", g["tip_utc"]):
            if last.get(c["player_id"]) == c["status"]:
                continue
            first_seen = c["player_id"] not in last
            last[c["player_id"]] = c["status"]
            t = _dt(c["observed_at"])
            if first_seen and snaps and t <= min(snaps):
                continue                              # known before the first forecast: already used
            if t < tip - timedelta(minutes=15) and not any(t <= e < tip for e in ok):
                d["injury_news_not_incorporated_before_tip"] += 1     # the page showed a forecast without it at tip
                break
            if t >= tip - timedelta(hours=6):         # inside the last 6 h: must be evaluated within 45 min
                deadline = min(tip, t + timedelta(minutes=45))
                if (deadline - t) >= timedelta(minutes=15) and not any(t <= e <= deadline for e in ok):
                    d["injury_news_late"] += 1
                    break
    return out


def stack_compare(X, stacks=None):
    """Champion vs shadows on IDENTICAL observations: same games, same players, each stack's own last pregame snapshot
    (its published/primary scenario). Minutes and PTS/REB/AST absolute error. No stack is promoted from this."""
    dbs = {"STACK_V2_ENV (Champion)": X.P}
    stacks = stacks or sorted(f[7:-3] for f in os.listdir(os.path.join(X.D, "live")) if f.startswith("shadow_") and f.endswith(".db"))
    for st in stacks:
        p_ = os.path.join(X.D, "live", f"shadow_{st}.db")
        if os.path.exists(p_):
            c_ = sqlite3.connect(f"file:{p_}?mode=ro", uri=True); c_.row_factory = sqlite3.Row
            dbs[st] = c_
    proj, tots = {}, {}
    for name, c_ in dbs.items():
        d_, t_ = {}, {}
        for g in X.games:
            if g["game_id"] not in X.boxes:
                continue
            s_ = c_.execute("SELECT snapshot_id FROM forecast_snapshots WHERE game_id=? AND created_at < ? ORDER BY created_at DESC LIMIT 1",
                            (g["game_id"], g["tip_utc"])).fetchone()
            if not s_:
                continue
            gm_ = c_.execute("SELECT payload FROM game_market_forecasts WHERE snapshot_id=?", (s_[0],)).fetchone()
            if gm_ and g["game_id"] in X.scores:
                pay_ = json.loads(gm_[0]); mk_ = pay_[published_label(c_, s_[0], "GAME") or sorted(pay_)[0]]["markets"]
                t_[g["game_id"]] = mk_["projected_home"] + mk_["projected_away"]
            lab = published_label(c_, s_[0], "PROPS") or (sorted({r[0] for r in c_.execute("SELECT DISTINCT scenario FROM prop_forecasts WHERE snapshot_id=?", (s_[0],))}) or [None])[0]
            for r in c_.execute("SELECT player_id, market, mean, minutes_mean FROM prop_forecasts WHERE snapshot_id=? AND scenario=? AND market IN ('PTS','REB','AST')",
                                (s_[0], lab)):
                d_[(g["game_id"], r["player_id"], r["market"])] = (r["mean"], r["minutes_mean"])
        proj[name] = d_
        tots[name] = t_
    champ = "STACK_V2_ENV (Champion)"

    def errs(d_, keys):
        err = defaultdict(list)
        for (gid, pid, m) in keys:
            bp, _ = X.box_player(gid, pid)
            if bp is None or str(bp.get("played")) != "1":
                continue
            st_ = bp.get("statistics") or {}
            act = float(sum(st_.get(k) or 0 for k in STAT[m]))
            err[m].append(abs(d_[(gid, pid, m)][0] - act))
            if m == "PTS":
                err["MIN"].append(abs((d_[(gid, pid, m)][1] or 0) - (iso_duration_minutes(st_.get("minutes")) or 0)))
        return {k: {"n": len(v), "mae": round(float(np.mean(v)), 3)} for k, v in err.items() if v}
    out = {"rule": "each shadow vs the Champion on their COMMON observations (same games, same players)", "pairs": {}}
    for name, d_ in proj.items():
        if name == champ:
            continue
        common = set(d_) & set(proj[champ])
        ng = len({k[0] for k in common})
        cg = sorted(set(tots[name]) & set(tots[champ]))
        real_t = {gid: X.scores[gid]["home"] + X.scores[gid]["away"] for gid in cg}
        tot_cmp = {k_: {"n": len(cg), "mae": round(float(np.mean([abs(tots[k_][gid] - real_t[gid]) for gid in cg])), 2),
                        "bias": round(float(np.mean([tots[k_][gid] - real_t[gid] for gid in cg])), 2)} if cg else None for k_ in (champ, name)}
        out["pairs"][name] = {"games": ng, "observations": len(common), "champion": errs(proj[champ], common), "shadow": errs(d_, common),
                              "game_total": {"champion": tot_cmp[champ], "shadow": tot_cmp[name]},
                              "status": "OK" if ng >= 30 else ("NO GAMES YET" if ng == 0 else "INSUFFICIENT SAMPLE")}
    for name, c_ in dbs.items():
        if c_ is not X.P:
            c_.close()
    return out


def main(out_path, d0=None, d1=None):
    now = datetime.now(timezone.utc)
    today = (now - timedelta(hours=10)).date()          # ET game date whose games are finished
    _p = sqlite3.connect(f"file:{os.path.join(D, 'live', 'prospective.db')}?mode=ro", uri=True)
    first = _p.execute("SELECT MIN(g.game_date_et) FROM games g JOIN forecast_snapshots s ON s.game_id=g.game_id").fetchone()[0]
    _p.close()
    start = date.fromisoformat(first) if first else today - timedelta(days=30)        # the platform's first frozen forecast
    windows = {"7d": (today - timedelta(days=6), today), "30d": (max(start, today - timedelta(days=29)), today), "all": (start, today)}
    if d0:
        windows = {"custom": (date.fromisoformat(d0), date.fromisoformat(d1))}
    report = {"generated_at": now.isoformat(timespec="seconds"), "rules": __doc__.split("\n\n", 1)[1].strip(), "windows": {}}
    from nba_platform.results.prospective_eval import evaluate as _prospective
    report["prospective_challengers"] = _prospective(D)         # V25 pairwise, prospective period only
    try:                                                         # V30 Champion vs V14 vs V15, same observations (aggregates only)
        from nba_platform.results.three_way import evaluate as _three_way
        # V56: V15 is retired (its database stays compressed in the state branch): the last comparison is kept as it was
        _old = json.load(open(sys.argv[1])).get("three_way") if len(sys.argv) > 1 and os.path.exists(sys.argv[1]) else None
        if _old and _old.get("games") and not os.path.exists(os.path.join(D, "live", "shadow_STACK_V15_EST_RATES.db")):
            report["three_way"] = {**_old, "concluded": True}
        else:
            report["three_way"] = _three_way(D)
    except Exception as e:                                       # never blocks the report
        report["three_way"] = {"status": "ERROR", "error": f"{type(e).__name__}: {e}"}
    for name, (a, b) in windows.items():
        X = Data(D, a.isoformat(), b.isoformat())
        rows = props_rows(X)
        ds = decisions(X.ledger)
        gr = game_rows(X)
        rel = reliability(X)
        w = {"from": a.isoformat(), "to": b.isoformat(),
             "props": {m: prop_metrics([r for r in rows if r["market"] == m]) for m in MARKETS},
             "props_published_only": {m: prop_metrics([r for r in rows if r["market"] == m and r["published"]]) for m in ("PTS", "REB", "AST")},
             "props_by_role": {f"{m}:{lab}": prop_metrics([r for r in rows if r["market"] == m and f(r)]) for m in ("PTS", "REB", "AST")
                               for lab, f in (("proj_starter", lambda r: r["proj_starter"]), ("proj_bench", lambda r: not r["proj_starter"]),
                                              ("role_change_verified", lambda r: r["real_starter"] is not None and r["real_starter"] != r["proj_starter"]))},
             "ou": {m: ou_metrics([d for d in ds if d["market"] == m]) for m in sorted({d["market"] for d in ds})},
             "ou_all_props": ou_metrics([d for d in ds if d["kind"] == "PLAYER"]),
             "ou_by_probability": bands(ds, "p_pick", [0.5, 0.55, 0.6, 0.65, 0.7, 1.01], lambda a_, b_: f"{a_:.0%}-{min(b_, 1):.0%}"),
             "ou_by_edge": bands(ds, "edge", [0, 0.02, 0.05, 0.1, 1.0], lambda a_, b_: f"{a_:.0%}-{b_:.0%}"),
             "ou_high_probability": high_prob([d for d in ds if d["kind"] == "PLAYER"]),
             "ou_probability_bands": prob_bands([d for d in ds if d["kind"] == "PLAYER"]),
             "game_markets": game_metrics(gr),
             "stack_comparison": stack_compare(X),
             "updates": {"games": sum(v["games"] for v in rel.values()), "with_prediction": sum(v["with_prediction"] for v in rel.values()),
                         "refresh_ok": sum(v["refresh_ok"] for v in rel.values()), "refresh_failed": sum(v["refresh_failed"] for v in rel.values()),
                         "windows_missed": {w_: sum(v["windows_missed"][w_] for v in rel.values()) for w_ in ("90M", "30M", "15M")},
                         "injury_news_late_games": sum(v["injury_news_late"] for v in rel.values()),
                         "injury_news_not_incorporated_before_tip_games": sum(v["injury_news_not_incorporated_before_tip"] for v in rel.values())},
             "games": {"scheduled": len(X.games), "with_pregame_prediction": len(X.snap),
                       "with_verified_result": sum(1 for g in X.games if g["game_id"] in X.scores),
                       "with_player_box": sum(1 for g in X.games if g["game_id"] in X.boxes),
                       "with_real_quotes_before_tip": sum(1 for g in X.games if g["game_id"] in X.quoted)},
             "settlements": {"quote_sides": len(X.ledger), "independent_decisions": len(ds),
                             "pending_quote_groups": max(0, sum(X.pending_groups[g["game_id"]] for g in X.games) - len(X.ledger))}}
        if name in ("7d", "custom"):
            days = {}
            for d_ in sorted({g["game_date_et"] for g in X.games}):
                gs = [g for g in X.games if g["game_date_et"] == d_]
                ids = {g["game_id"] for g in gs}
                pr = [r for r in rows if r["date"] == d_]
                days[d_] = {"games": len(gs), "projected": sum(1 for g in gs if g["game_id"] in X.snap),
                            "published_props": len({r["game_id"] for r in pr if r["published"]}), "conditional_props": len({r["game_id"] for r in pr if not r["published"]}),
                            "verified_result": sum(1 for g in gs if g["game_id"] in X.scores), "player_box": sum(1 for g in gs if g["game_id"] in X.boxes),
                            "result_source": dict(Counter(X.scores[g["game_id"]]["source"][:24] for g in gs if g["game_id"] in X.scores)),
                            "with_real_quotes": sum(1 for g in gs if g["game_id"] in X.quoted),
                            "settled_quote_sides": sum(1 for r in X.ledger if r["game_id"] in ids),
                            "pending_quote_groups": max(0, sum(X.pending_groups[i] for i in ids) - sum(1 for r in X.ledger if r["game_id"] in ids)),
                            "insufficient_data": sum(1 for g in gs if g["game_id"] not in X.snap or g["game_id"] not in X.scores),
                            "props": {m: {k: prop_metrics([r for r in pr if r["market"] == m]).get(k) for k in ("n", "mae", "bias_proj_minus_real", "cover80")}
                                      for m in ("PTS", "REB", "AST", "PRA")},
                            "game_markets": {k: game_metrics([x for x in gr if x["date"] == d_]).get(k) for k in ("n", "winner_accuracy", "margin_mae", "total_mae")},
                            "ou": {k: ou_metrics([x for x in ds if x["date"] == d_]).get(k) for k in ("decisions", "hit_rate", "roi_hypothetical", "units")},
                            **rel.get(d_, {})}
            w["by_day"] = days
            w["top_errors"] = top_errors(X, rows)
            pl = [r for r in rows if r["market"] == "PTS" and r["played"] and (r["proj_min"] or 0) >= 25]
            w["key_players_overestimated"] = sorted(({"player": r["player"], "team": r["team"], "date": r["date"], "proj": round(r["proj"], 1), "actual": r["actual"],
                                             "proj_min": round(r["proj_min"], 1), "real_min": round(r["real_min"], 1)} for r in pl), key=lambda x: x["actual"] - x["proj"])[:8]
            w["key_players_underestimated"] = sorted(({"player": r["player"], "team": r["team"], "date": r["date"], "proj": round(r["proj"], 1), "actual": r["actual"],
                                              "proj_min": round(r["proj_min"], 1), "real_min": round(r["real_min"], 1)} for r in pl), key=lambda x: x["proj"] - x["actual"])[:8]
            best = sorted([r for r in rows if r["played"] and r["market"] == "PRA" and (r["proj_min"] or 0) >= 28], key=lambda r: abs(r["proj"] - r["actual"]))[:5]
            w["best_hits"] = [{"player": r["player"], "date": r["date"], "proj_PRA": round(r["proj"], 1), "actual_PRA": r["actual"]} for r in best]
            dec = defaultdict(list)
            for r in rows:
                if r["market"] == "PTS":
                    x = decompose(r)
                    if x:
                        for k_, v in x.items():
                            dec[k_].append(abs(v))
            w["pts_error_components_mean_abs"] = {k_: round(float(np.mean(v)), 2) for k_, v in dec.items()}
            w["game_rows"] = sorted(gr, key=lambda x: -abs(x["total_err"]))[:10]
            w["reliability_by_day"] = rel
        report["windows"][name] = w
    json.dump(report, open(out_path, "w"), indent=1, default=lambda o: o.item() if hasattr(o, "item") else str(o))
    return report


if __name__ == "__main__":
    a = sys.argv[1:]
    d0 = a[a.index("--from") + 1] if "--from" in a else None
    d1 = a[a.index("--to") + 1] if "--to" in a else None
    r = main(a[0], d0, d1)
    print(json.dumps({k: {kk: vv for kk, vv in v.items() if kk in ("games", "settlements", "game_markets")} for k, v in r["windows"].items()}, indent=1, default=str))
