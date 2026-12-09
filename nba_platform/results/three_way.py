"""V30: Champion vs STACK_V14_USAGE vs STACK_V15_EST_RATES on the SAME prospective observations. Read-only.

Sample: games on or after OOS_FROM (no game used to develop V14 or V15: their studies ended with November 2026) whose
three models each have a frozen snapshot created BEFORE tip. Each model is represented by its own last pregame
snapshot; projections are those of its published scenario. Only (game, player, market) observations that the three
models projected and the final box settles are compared, so every model faces exactly the same questions.

Real lines: the last pre-tip evaluation of each (game, book, player, market, line) with both sides priced. Each model is
scored with ITS OWN snapshot from the same refresh run and window as the snapshot the page used (Champion: that very
snapshot; a shadow that skipped the run because its inputs did not change keeps the one it had), through the same chain the page uses
(exact Monte Carlo counts -> P(over/under/push) -> BETA_MKT once, half lines only). The line the page shows is the one
with the most balanced prices per player and market.

Volume tiers: rank by (FGA + 0.44 FTA) per game, season to date, games strictly before the game date only (never
fame or later results): T1 top 30, T2 31-100, T3 rest.

Uncertainty: paired per-game differences with a game-clustered bootstrap 95% interval. Fewer than MIN_GAMES common
games -> PENDING. Nothing here changes a model or a probability, and nothing is promoted."""
from __future__ import annotations

import bisect
import json
import math
import os
import sqlite3
from collections import Counter, defaultdict
from datetime import datetime, timedelta

import numpy as np

from ..core.timeutil import iso_duration_minutes
from ..odds.value import beta_calibrate, dist_probs
from .finals import final_boxes
from .prospective_eval import CHAMP, _db

MODELS = {"CHAMPION": CHAMP, "V14": "STACK_V14_USAGE", "V15": "STACK_V15_EST_RATES"}
OOS_FROM = "2026-12-01"
MIN_GAMES = 30
RUN_SLACK_MIN = 30          # shadows of one cycle are frozen within minutes of the Champion
PROJ_MKTS = ("PTS", "REB", "AST", "3PM", "PRA", "FGA", "3PA", "FTA")
LINE_MKTS = ("PTS", "REB", "AST", "3PM", "PRA")
BOX = {"PTS": ("points",), "REB": ("reboundsTotal",), "AST": ("assists",), "3PM": ("threePointersMade",),
       "PRA": ("points", "reboundsTotal", "assists"), "FGA": ("fieldGoalsAttempted",), "3PA": ("threePointersAttempted",),
       "FTA": ("freeThrowsAttempted",)}
BANDS = ((0.0, 0.35), (0.35, 0.45), (0.45, 0.55), (0.55, 0.65), (0.65, 1.01))
DEVELOPMENT = {
    "note": "Resultados usados para desarrollar o elegir V14/V15 (no se mezclan con la evaluación prospectiva)",
    "V14": {"sample": "walk-forward, 395 partidos / 8,596 actuaciones no usados para elegir la corrección",
            "pts_crps_diff": -0.0149, "pts_crps_ci95": [-0.0204, -0.0095],
            "t1_bias": {"champion": -1.63, "challenger": -1.15}, "game_total_bias_diff": 0.11},
    "V15": {"sample": "V28 walk-forward, 193 partidos de noviembre 2026",
            "crps_diff_vs_stale_14d": -0.0201, "crps_diff_vs_full_data_14d": -0.0003},
}


def _r(x, k=3):
    return None if x is None or (isinstance(x, float) and not math.isfinite(x)) else round(float(x), k)


def _boot(per_game: dict, n=2000, seed=30):
    keys = [k for k, v in per_game.items() if len(v)]
    if len(keys) < 5:
        return None
    rng = np.random.default_rng(seed)
    arr = [np.asarray(per_game[k], float) for k in keys]
    vals = [np.concatenate([arr[i] for i in rng.integers(0, len(keys), len(keys))]).mean() for _ in range(n)]
    return [_r(np.percentile(vals, 2.5), 4), _r(np.percentile(vals, 97.5), 4)]


def _verdict(n_games, ci):
    if n_games < MIN_GAMES:
        return "PENDING"
    if ci and ci[1] < 0:
        return "IMPROVES"
    if ci and ci[0] > 0:
        return "WORSENS"
    return "NO CLEAR DIFFERENCE"


def _paired(d, ng):
    ci = _boot(d)
    return {"diff": _r(np.mean([x for v in d.values() for x in v]), 4), "ci95": ci, "verdict": _verdict(ng, ci)}


def _implied(a):
    return 100 / (a + 100) if a > 0 else -a / (-a + 100)


def _decimal(a):
    return 1 + (a / 100 if a > 0 else 100 / -a)


# ------------------------------------------------------------------------------------------------ model access
class Model:
    def __init__(self, c):
        self.c = c
        self.snaps = defaultdict(list)                       # game -> [(created_at, sid, window)] ascending
        for gid, ca, sid, w in c.execute("SELECT game_id, created_at, snapshot_id, refresh_window FROM forecast_snapshots ORDER BY created_at"):
            self.snaps[gid].append((ca, sid, w))
        self._proj, self._dist, self._lab = {}, {}, {}

    def same_run(self, gid, ref_created, ref_window, tip, at):
        """The snapshot this model froze in the same refresh run as the reference (same window, shadows run a few
        minutes after the Champion); otherwise the one it had standing when the page evaluated the quote."""
        lo = ref_created[:19]
        hi = (datetime.fromisoformat(ref_created) + timedelta(minutes=RUN_SLACK_MIN)).isoformat()
        for ca, sid, w in self.snaps.get(gid) or []:
            if w == ref_window and lo <= ca[:19] and ca <= hi and ca < tip:
                return sid
        return self.snapshot_before(gid, at, inclusive=True)          # the one standing when the page evaluated

    def snapshot_before(self, gid, t, inclusive=False):
        s = self.snaps.get(gid) or []
        k = (bisect.bisect_right if inclusive else bisect.bisect_left)([x[0] for x in s], t) - 1   # created before (or at) t
        return s[k][1] if k >= 0 else None

    def label(self, sid):
        if sid not in self._lab:
            lab = None
            for q in ("SELECT published_label FROM forecast_publications WHERE snapshot_id=? AND component='PROPS' AND team_id=0",
                      "SELECT published_label FROM forecast_publications WHERE snapshot_id=? AND component='PROPS'"):
                try:
                    x = self.c.execute(q, (sid,)).fetchone()
                except sqlite3.Error:
                    x = None
                if x and x[0]:
                    lab = x[0]
                    break
            if lab is None:
                labs = [r[0] for r in self.c.execute("SELECT DISTINCT scenario FROM prop_forecasts WHERE snapshot_id=?", (sid,))]
                lab = "BASE" if "BASE" in labs else (sorted(labs)[0] if labs else None)
            self._lab[sid] = lab
        return self._lab[sid]

    def proj(self, sid):
        """{(player, market): (mean, p10, p90)} incl. MIN; plus team of each player."""
        if sid not in self._proj:
            lab, out, team = self.label(sid), {}, {}
            for pid, tid, mk, mean, p10, p90, mins in self.c.execute(
                    "SELECT player_id, team_id, market, mean, p10, p90, minutes_mean FROM prop_forecasts WHERE snapshot_id=? AND scenario=?", (sid, lab)):
                out[(pid, mk)] = (mean, p10, p90)
                out.setdefault((pid, "MIN"), (mins, None, None))
                team[pid] = tid
            for pid, p10, p90 in self.c.execute("SELECT player_id, p10, p90 FROM minutes_forecasts WHERE snapshot_id=? AND scenario=?", (sid, lab)):
                if (pid, "MIN") in out:
                    out[(pid, "MIN")] = (out[(pid, "MIN")][0], p10, p90)
            self._proj[sid] = (out, team)
        return self._proj[sid]

    def pregame(self, sid, pid):
        """What the model knew before tip about this player: injury status in the snapshot context, role and P(DNP)."""
        ctx = {}
        try:
            r = self.c.execute("SELECT context FROM forecast_snapshots WHERE snapshot_id=?", (sid,)).fetchone()
            st = (json.loads(r[0]) or {}).get("statuses") or {} if r else {}
            ctx["status"] = {**(st.get("home") or {}), **(st.get("away") or {})}.get(pid)
        except (sqlite3.Error, ValueError, TypeError, AttributeError):
            ctx["status"] = None
        try:
            r = self.c.execute("SELECT role_tier, p_dnp FROM minutes_forecasts WHERE snapshot_id=? AND player_id=? AND scenario=?",
                               (sid, pid, self.label(sid))).fetchone()
        except sqlite3.Error:
            r = None
        ctx["role"], ctx["p_dnp"] = (r[0], _r(r[1])) if r else (None, None)
        return ctx

    def dist(self, sid, pid, mk):
        k = (sid, pid, mk)
        if k not in self._dist:
            r = self.c.execute("SELECT lo, counts FROM prop_distributions WHERE snapshot_id=? AND player_id=? AND scenario=? AND market=?",
                               (sid, pid, self.label(sid), mk)).fetchone()
            self._dist[k] = (r[0], json.loads(r[1])) if r else None
        return self._dist[k]


def page_probs(cal, mk, lo, counts, line):
    """The page's chain: exact counts -> raw P -> BETA_MKT once on half lines (evaluate.build)."""
    d = dist_probs(lo, counts, line)
    co = beta_calibrate(cal, mk, d["over"], line) if d["push"] == 0 else None
    if co is not None:
        return {"over": co, "under": 1 - co, "push": 0.0, "raw_over": d["over"]}
    return {"over": d["over"], "under": d["under"], "push": d["push"], "raw_over": d["over"]}


def volume_ranks(c):
    rows = c.execute("""SELECT player_id, game_date_et, fga, fta FROM player_game_logs
                        WHERE played=1 AND game_date_et >= '2026-10-01' AND fga IS NOT NULL ORDER BY game_date_et""").fetchall()
    dates = sorted({d for _, d, *_ in rows})
    acc, ranks, i = defaultdict(lambda: [0.0, 0]), {}, 0
    for d in dates + ["9999-99-99"]:
        while i < len(rows) and rows[i][1] < d:
            pid, _, fga, fta = rows[i]
            acc[pid][0] += (fga or 0) + 0.44 * (fta or 0)     # missing FTA counts nothing (never invented)
            acc[pid][1] += 1
            i += 1
        vol = sorted(((v[0] / v[1], p) for p, v in acc.items() if v[1] >= 5), reverse=True)
        ranks[d] = {p: k + 1 for k, (_, p) in enumerate(vol)}
    return ranks


def tier(rank):
    return "T3" if rank is None else ("T1" if rank <= 30 else ("T2" if rank <= 100 else "T3"))


def _actual(st, mk):
    if mk == "MIN":
        return iso_duration_minutes(st.get("minutes")) or 0.0
    ks = BOX[mk]
    return float(sum(st[k] for k in ks)) if all(st.get(k) is not None for k in ks) else None


# ------------------------------------------------------------------------------------------------ V40 segments
SEG_MKTS = ("MIN", "PTS", "REB", "AST", "3PM", "PRA", "FGA", "3PA")
INJ_MIN = 20.0            # a teammate OUT before tip who averaged >= 20 min in their last 10 games marks the team as affected


def _recent_minutes(c):
    """player -> sorted [(date, minutes)] of played games (pregame use: only dates strictly before the game)."""
    out = defaultdict(list)
    for pid, d, m in c.execute("SELECT player_id, game_date_et, minutes FROM player_game_logs WHERE played=1 AND minutes IS NOT NULL "
                               "AND game_date_et >= '2026-10-01' ORDER BY game_date_et"):
        out[pid].append((d, m))
    return out


def _avg_before(rm, pid, d, n=10):
    xs = [m for dd, m in rm.get(pid, []) if dd < d][-n:]
    return sum(xs) / len(xs) if xs else 0.0


def _segments(pid, team, tr, model, sid, date, rm):
    """Segments known BEFORE tip: volume tier, the Champion's pregame role, and whether the team was missing a regular."""
    segs = ["ALL"] + (["T1"] if tr == "T1" else [])
    pre = model.pregame(sid, pid)
    if pre.get("role"):
        segs.append("ROLE_" + pre["role"])
    try:
        r = model.c.execute("SELECT context FROM forecast_snapshots WHERE snapshot_id=?", (sid,)).fetchone()
        ctx = json.loads(r[0]) if r else {}
    except (sqlite3.Error, ValueError):
        ctx = {}
    for side in ("home", "away"):
        t = ctx.get(side) or {}
        if int(t.get("team_id") or 0) == int(team) and any(_avg_before(rm, o, date) >= INJ_MIN for o in (t.get("out") or [])):
            segs.append("INJURY_AFFECTED")
    return segs


def _segment_report(seg, M):
    out = {}
    for (sg, mk), mods in seg.items():
        ch = mods.get("CHAMPION") or {}
        n = sum(len(v) for v in ch.values())
        if not n:
            continue
        r = {"n": n, "games": len(ch), "models": {}}
        for k in M:
            xs = [x for v in mods[k].values() for x in v]
            r["models"][k] = {"mae": _r(np.mean(np.abs(xs))), "bias": _r(np.mean(xs))}
        for k in ("V14", "V15"):
            d = {gid: [abs(a) - abs(b) for a, b in zip(mods[k][gid], ch[gid])] for gid in ch}
            r["models"][k]["vs_champion"] = _paired(d, len(ch))
        out.setdefault(sg, {})[mk] = r
    return out


def _decompose(pj, pid, st):
    """PTS error split into minutes, shot volume (FGA + 0.44 FTA) and efficiency: counterfactual projections that take
    the ACTUAL minutes (then the actual volume) and keep everything else projected. Diagnostic only."""
    g = lambda mk: (pj.get((pid, mk)) or (None,))[0]
    pm, pp, pf, pt = g("MIN"), g("PTS"), g("FGA"), g("FTA")
    am, ap, af, at = (_actual(st, "MIN"), _actual(st, "PTS"), _actual(st, "FGA"), _actual(st, "FTA"))
    if None in (pm, pp, pf, pt, am, ap, af, at) or pm <= 0:
        return None
    pu, au = pf + 0.44 * pt, af + 0.44 * at
    cf_min = pp * am / pm                                   # minutes right, per-minute rates as projected
    cf_vol = pp * au / pu if pu > 0 else cf_min            # volume right, efficiency as projected
    return {"proj": pp, "actual": ap, "cf_min": cf_min, "cf_vol": cf_vol, "pmin": pm, "amin": am, "puse": pu, "ause": au}


def _decomposition_report(dec, big=6.0):
    out = {}
    for k, rows in dec.items():
        if not rows:
            continue
        e0 = [abs(r["proj"] - r["actual"]) for _, r in rows]
        e1 = [abs(r["cf_min"] - r["actual"]) for _, r in rows]
        e2 = [abs(r["cf_vol"] - r["actual"]) for _, r in rows]
        dom = Counter()
        for _, r in rows:
            if abs(r["proj"] - r["actual"]) < big:
                continue
            parts = {"MINUTES": abs(r["cf_min"] - r["proj"]), "VOLUME": abs(r["cf_vol"] - r["cf_min"]), "EFFICIENCY": abs(r["actual"] - r["cf_vol"])}
            dom[max(parts, key=parts.get)] += 1
        by_game = defaultdict(lambda: [[], [], []])
        for gid, r in rows:
            by_game[gid][0].append(abs(r["proj"] - r["actual"]) - abs(r["cf_min"] - r["actual"]))
            by_game[gid][1].append(abs(r["cf_min"] - r["actual"]) - abs(r["cf_vol"] - r["actual"]))
        out[k] = {"n": len(rows), "mae_pts": _r(np.mean(e0)), "mae_if_minutes_exact": _r(np.mean(e1)), "mae_if_minutes_and_volume_exact": _r(np.mean(e2)),
                  "gain_minutes": {"mean": _r(np.mean(e0) - np.mean(e1)), "ci95": _boot({g_: v[0] for g_, v in by_game.items()})},
                  "gain_volume": {"mean": _r(np.mean(e1) - np.mean(e2)), "ci95": _boot({g_: v[1] for g_, v in by_game.items()})},
                  "remaining_efficiency_and_noise": _r(np.mean(e2)),
                  "big_errors": {"threshold": big, "n": sum(dom.values()), "dominant_component": dict(dom)},
                  "minutes_mae": _r(np.mean([abs(r["pmin"] - r["amin"]) for _, r in rows])),
                  "volume_mae": _r(np.mean([abs(r["puse"] - r["ause"]) for _, r in rows]))}
    return out


# ------------------------------------------------------------------------------------------------ evaluation
def evaluate(D, detail=False, cal=None):
    dbs = {k: _db(D, v) for k, v in MODELS.items()}
    out = {"rule": __doc__.split("\n\n")[1].strip(), "oos_from": OOS_FROM, "min_games": MIN_GAMES, "development": DEVELOPMENT}
    missing = [k for k, c in dbs.items() if c is None]
    if missing:
        out.update({"status": "PENDING", "reason": f"sin base de datos: {', '.join(missing)}", "games": 0})
        return out
    if cal is None:
        p = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "models", "calibration_beta_mkt.json")
        cal = json.load(open(p)) if os.path.exists(p) else None
    M = {k: Model(c) for k, c in dbs.items()}
    P = dbs["CHAMPION"]
    boxes = final_boxes(D)
    names = dict(P.execute("SELECT player_id, full_name FROM players"))
    games = [dict(r) for r in P.execute("SELECT game_id, tip_utc, game_date_et FROM games WHERE game_date_et >= ? ORDER BY tip_utc", (OOS_FROM,))]
    ranks = volume_ranks(P)
    rdates = sorted(ranks)

    def rank_of(pid, d):
        k = bisect.bisect_right(rdates, d) - 1
        rk = ranks.get(d) or (ranks[rdates[k]] if k >= 0 else {})
        return rk.get(pid)

    # ---------------- projections vs results (same observations for the three models)
    err = defaultdict(lambda: defaultdict(list))             # market -> model -> signed errors
    cov = defaultdict(lambda: defaultdict(list))
    pg = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))   # market -> pair -> game -> |e_a|-|e_b|
    by_tier = defaultdict(lambda: defaultdict(lambda: {"proj": [], "act": []}))   # (tier, market) -> model
    t1_pts = defaultdict(lambda: defaultdict(list))          # model -> game -> proj-actual (T1 PTS)
    share = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0]))   # (model) -> (gid, team) -> [T1 proj FGA, team proj FGA]
    share_act = defaultdict(lambda: [0.0, 0.0])
    player_rows, obs, used_pg = {}, {}, set()
    seg = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))   # (segment, market) -> model -> game -> signed errors
    dec = defaultdict(list)                                            # model -> per player-game PTS decomposition rows
    recent_min = _recent_minutes(P)
    common_games, snap_of, considered = set(), {}, 0
    for g in games:
        gid, b = g["game_id"], boxes.get(g["game_id"])
        if not b:
            continue
        considered += 1
        sids = {k: M[k].snapshot_before(gid, g["tip_utc"]) for k in M}
        if not all(sids.values()):
            continue
        snap_of[gid] = sids
        pj = {k: M[k].proj(s)[0] for k, s in sids.items()}
        box = {f"P{p['personId']}": (p, int(b[side]["teamId"])) for side in ("homeTeam", "awayTeam") for p in b[side]["players"]}
        used = False
        for pid, (bp, team) in box.items():
            if str(bp.get("played")) != "1":
                continue
            st = bp.get("statistics") or {}
            tr = tier(rank_of(pid, g["game_date_et"]))
            if detail and all((pid, "PTS") in pj[k] for k in M):
                obs[(gid, pid)] = {"game_id": gid, "date": g["game_date_et"], "player": names.get(pid, pid), "player_id": pid, "team": team,
                                   "rank": rank_of(pid, g["game_date_et"]), "tier": tr, "started": str(bp.get("starter")) == "1",
                                   "actual": {mk: _actual(st, mk) for mk in ("MIN",) + PROJ_MKTS},
                                   "proj": {k: {mk: _r(pj[k][(pid, mk)][0], 2) for mk in ("MIN",) + PROJ_MKTS if (pid, mk) in pj[k]} for k in M},
                                   "pregame": M["CHAMPION"].pregame(sids["CHAMPION"], pid)}
            segs = _segments(pid, team, tr, M["CHAMPION"], sids["CHAMPION"], g["game_date_et"], recent_min)
            for k in M:
                row = _decompose(pj[k], pid, st)
                if row:
                    dec[k].append((gid, row))
            for mk in ("MIN",) + PROJ_MKTS:
                if not all((pid, mk) in pj[k] and pj[k][(pid, mk)][0] is not None for k in M):
                    continue
                a = _actual(st, mk)
                if a is None:
                    continue
                used = True
                used_pg.add((gid, pid))
                e = {k: pj[k][(pid, mk)][0] - a for k in M}
                for k in M:
                    err[mk][k].append(e[k])
                    lo, hi = pj[k][(pid, mk)][1], pj[k][(pid, mk)][2]
                    if lo is not None and hi is not None:
                        cov[mk][k].append(lo <= a <= hi)
                    by_tier[(tr, mk)][k]["proj"].append(pj[k][(pid, mk)][0])
                by_tier[(tr, mk)]["_act"]["act"].append(a)
                for a_, b_ in (("V14", "CHAMPION"), ("V15", "CHAMPION"), ("V15", "V14")):
                    pg[mk][f"{a_}-{b_}"][gid].append(abs(e[a_]) - abs(e[b_]))
                for sg in segs:
                    for k in M:
                        seg[(sg, mk)][k][gid].append(e[k])
                if mk == "PTS" and tr == "T1":
                    for k in M:
                        t1_pts[k][gid].append(e[k])
                    player_rows[(gid, pid)] = {"game_id": gid, "date": g["game_date_et"], "player": names.get(pid, pid),
                                               "rank": rank_of(pid, g["game_date_et"]), "actual": a,
                                               "proj": {k: _r(pj[k][(pid, "PTS")][0], 1) for k in M}}
                if mk == "FGA":
                    for k in M:
                        s_ = share[k][(gid, team)]
                        s_[1] += pj[k][(pid, mk)][0]
                        if tr == "T1":
                            s_[0] += pj[k][(pid, mk)][0]
                    share_act[(gid, team)][1] += a
                    if tr == "T1":
                        share_act[(gid, team)][0] += a
        if used:
            common_games.add(gid)
    n_games = len(common_games)
    out.update({"games": n_games, "games_with_final_box": considered, "status": "OK" if n_games >= MIN_GAMES else "PENDING",
                "games_needed": max(0, MIN_GAMES - n_games)})

    acc = {}
    for mk in ("MIN",) + PROJ_MKTS:
        if not err[mk]["CHAMPION"]:
            acc[mk] = {"n": 0, "status": "PENDING"}
            continue
        ng = len({g for g in pg[mk]["V14-CHAMPION"]})
        acc[mk] = {"n": len(err[mk]["CHAMPION"]), "games": ng,
                   "models": {k: {"mae": _r(np.mean(np.abs(err[mk][k]))), "bias": _r(np.mean(err[mk][k])),
                                  "cover80": _r(np.mean(cov[mk][k])) if cov[mk][k] else None} for k in M},
                   "paired": {p: _paired(d, ng) for p, d in pg[mk].items()}}
    out["accuracy"] = acc

    out["segments"] = _segment_report(seg, M)
    out["decomposition"] = _decomposition_report(dec)

    # ---------------- opportunity distribution by tier
    opp = {}
    for (tr, mk), v in sorted(by_tier.items()):
        act = v["_act"]["act"]
        if not act:
            continue
        opp.setdefault(tr, {})[mk] = {"n": len(act), "actual": _r(np.mean(act), 2),
                                      **{k: _r(np.mean(v[k]["proj"]), 2) for k in M}}
    for tr in opp:                                            # usage proxy FGA + 0.44 FTA (same players for all)
        f, t = opp[tr].get("FGA"), opp[tr].get("FTA")
        if f and t and f["n"] == t["n"]:
            opp[tr]["USE"] = {"n": f["n"], **{k: _r(f[k] + 0.44 * t[k], 2) for k in ("actual",) + tuple(M)}}
    keys = [k for k in share_act if share_act[k][1] > 0]
    out["opportunities"] = {"by_tier": opp, "t1_share_of_team_fga": {
        "team_games": len(keys), "actual": _r(np.mean([share_act[k][0] / share_act[k][1] for k in keys])) if keys else None,
        **{m: (_r(np.mean([share[m][k][0] / share[m][k][1] for k in keys if share[m][k][1] > 0])) if keys else None) for m in M}}}

    # ---------------- top scorers (T1 by pre-game volume)
    out["top_scorers"] = {"players_games": sum(len(v) for v in t1_pts["CHAMPION"].values()),
                          "games": len(t1_pts["CHAMPION"]),
                          "proj_minus_actual": {k: {"mean": _r(np.mean([x for v in t1_pts[k].values() for x in v]), 2) if t1_pts[k] else None,
                                                    "ci95": _boot(t1_pts[k])} for k in M}}

    # ---------------- real lines
    out["lines"] = _lines(D, M, games, boxes, snap_of, cal, rank_of, player_rows, names)
    out["top_scorers"]["vs_line"] = out["lines"].pop("_t1", None)
    shown_lines = out["lines"].pop("_shown", {})
    out["player_games"] = len(used_pg)
    out["players_evaluated"] = len({p_ for _, p_ in used_pg})
    if detail:
        out["top_scorers"]["rows"] = sorted(player_rows.values(), key=lambda r: (r["date"], r["rank"] or 999))
        for k_, o in obs.items():
            o["lines"] = shown_lines.get(k_, {})
        out["observations"] = sorted(obs.values(), key=lambda r: (r["date"], r["game_id"], r["rank"] or 999))
    for c in dbs.values():
        c.close()
    return out


def _lines(D, M, games, boxes, snap_of, cal, rank_of, player_rows, names, rows_out=None):
    ep = os.path.join(D, "odds", "pregame_evals.db")
    if not os.path.exists(ep):
        return {"status": "PENDING", "reason": "sin cuotas verificadas en este entorno"}
    E = sqlite3.connect(f"file:{ep}?mode=ro", uri=True)
    G = {g["game_id"]: g for g in games}
    last = {}
    for (gid, tip, book, pid, mk, side, line, pr, pro, cap, sid, sca, pm, pmo) in E.execute(
            """SELECT game_id, tip_utc, book, player_id, market, side, line, price, price_other, captured_at, snapshot_id,
                      snapshot_created_at, p_model, p_model_other FROM evals WHERE kind='PLAYER' AND tip_utc >= ? ORDER BY captured_at""", (OOS_FROM,)):
        if gid not in G or mk not in LINE_MKTS or side not in ("over", "under") or pr is None or pro is None:
            continue
        if cap >= tip or (sca or "") >= tip:
            continue
        po, pu = (pr, pro) if side == "over" else (pro, pr)
        k_ = (gid, book, pid, mk, line)
        at = max(cap, sca or cap)                          # the moment the page evaluated this quote
        if k_ in last and last[k_]["at"] > at:
            continue
        last[k_] = {"gid": gid, "tip": tip, "pid": pid, "mk": mk, "line": line, "cap": cap, "at": at, "po": po, "pu": pu, "sid": sid, "sca": sca,
                                            "stored_over": pm if side == "over" else pmo, "gap": abs(_implied(po) - _implied(pu))}
    E.close()
    shown = {}
    for x in last.values():
        k = (x["gid"], x["pid"], x["mk"])
        if k not in shown or x["gap"] < shown[k]["gap"]:
            shown[k] = x
    rows, chk, shown_out = [], [], defaultdict(dict)
    for x in shown.values():
        b = boxes.get(x["gid"])
        pr = {}
        ref_w = next((w for ca, s_, w in M["CHAMPION"].snaps.get(x["gid"], []) if s_ == x["sid"]), None)
        for k, m in M.items():
            if k == "CHAMPION" or ref_w is None:
                sid = x["sid"] if k == "CHAMPION" and ref_w is not None else m.snapshot_before(x["gid"], x["at"], inclusive=True)
            else:
                sid = m.same_run(x["gid"], x["sca"], ref_w, x["tip"], x["at"])      # same refresh run / window as the page's snapshot
            d = m.dist(sid, x["pid"], x["mk"]) if sid else None
            if d is None:
                break
            pr[k] = page_probs(cal, x["mk"], d[0], d[1], x["line"])
            pr[k]["proj"] = m.proj(sid)[0].get((x["pid"], x["mk"]), (None,))[0]
            if rows_out is not None:
                pr[k]["_dist"] = d          # research only (V49 calibration challengers); never exported
        if len(pr) < len(M):
            continue
        if x["stored_over"] is not None:
            chk.append(abs(pr["CHAMPION"]["over"] - x["stored_over"]))
        bp = None
        if b:
            bp = next((p for s in ("homeTeam", "awayTeam") for p in b[s]["players"] if f"P{p['personId']}" == x["pid"]), None)
        act = _actual(bp.get("statistics") or {}, x["mk"]) if bp is not None and str(bp.get("played")) == "1" else None
        rows.append({**x, "p": pr, "actual": act, "tier": tier(rank_of(x["pid"], G[x["gid"]]["game_date_et"]))})
        if x["mk"] == "PTS" and rows[-1]["tier"] == "T1" and (x["gid"], x["pid"]) not in player_rows:   # not settled yet
            d_ = G[x["gid"]]["game_date_et"]
            player_rows[(x["gid"], x["pid"])] = {"game_id": x["gid"], "date": d_, "player": names.get(x["pid"], x["pid"]),
                                                 "rank": rank_of(x["pid"], d_), "actual": act, "proj": {k: _r(pr[k]["proj"], 1) for k in M}}
        shown_out[(x["gid"], x["pid"])][x["mk"]] = {"line": x["line"], "price_over": x["po"], "price_under": x["pu"], "captured_at": x["cap"],
                                                   "p_over": {k: _r(pr[k]["over"]) for k in M}, "p_under": {k: _r(pr[k]["under"]) for k in M},
                                                   "proj": {k: _r(pr[k]["proj"], 2) for k in M}}
        pr_row = player_rows.get((x["gid"], x["pid"]))
        if pr_row is not None and x["mk"] == "PTS":
            pr_row["line"] = x["line"]
            pr_row["p_over"] = {k: _r(pr[k]["over"]) for k in M}
            pr_row["p_under"] = {k: _r(pr[k]["under"]) for k in M}
    if rows_out is not None:
        rows_out.extend(rows)
    n_games = len({r["gid"] for r in rows})
    res = {"instances_shown": len(rows), "games": n_games, "status": "OK" if n_games >= MIN_GAMES else "PENDING",
           "integrity": {"champion_recomputed_vs_stored_max_abs": _r(max(chk), 4) if chk else None, "n_checked": len(chk)},
           "markets": {}}
    for mk in LINE_MKTS + ("ALL",):
        R = [r for r in rows if mk == "ALL" or r["mk"] == mk]
        if not R:
            continue
        res["markets"][mk] = {"n": len(R), "games": len({r["gid"] for r in R}), "models": {k: _side_stats(R, k) for k in M}}
    t1 = [r for r in rows if r["mk"] == "PTS" and r["tier"] == "T1"]
    if t1:
        res["markets"]["PTS_T1"] = {"n": len(t1), "games": len({r["gid"] for r in t1}), "models": {k: _side_stats(t1, k) for k in M}}
    res["_t1"] = {"n": len(t1), "models": {k: {"proj_minus_line": _r(np.mean([r["p"][k]["proj"] - r["line"] for r in t1 if r["p"][k]["proj"] is not None]), 2) if t1 else None,
                                               "over_favoured": _r(np.mean([r["p"][k]["over"] > r["p"][k]["under"] for r in t1])) if t1 else None} for k in M},
                  "line_minus_actual": _r(np.mean([r["line"] - r["actual"] for r in t1 if r["actual"] is not None]), 2)
                  if any(r["actual"] is not None for r in t1) else None}
    res["_shown"] = dict(shown_out)
    return res


def _side_stats(R, k):
    po = np.array([r["p"][k]["over"] for r in R])
    pu = np.array([r["p"][k]["under"] for r in R])
    proj = [r["p"][k]["proj"] - r["line"] for r in R if r["p"][k]["proj"] is not None]
    S = [r for r in R if r["actual"] is not None and r["actual"] != r["line"]]
    s = {"over_favoured": _r(np.mean(po > pu)), "under_favoured": _r(np.mean(pu > po)), "mean_p_over": _r(po.mean()),
         "proj_minus_line": _r(np.mean(proj), 2) if proj else None, "settled": len(S),
         "pushes": sum(1 for r in R if r["actual"] is not None and r["actual"] == r["line"]),
         "players": len({r["pid"] for r in S}), "games_settled": len({r["gid"] for r in S})}
    if not S:
        return s
    y = np.array([float(r["actual"] > r["line"]) for r in S])
    q = np.array([r["p"][k]["over"] / max(1e-9, r["p"][k]["over"] + r["p"][k]["under"]) for r in S])
    nv = np.array([_implied(r["po"]) / (_implied(r["po"]) + _implied(r["pu"])) for r in S])
    pnl, pnl_ev, n_ev = [], [], 0
    for r, yy in zip(S, y):
        over = r["p"][k]["over"] > r["p"][k]["under"]
        price = r["po"] if over else r["pu"]
        won = yy == 1.0 if over else yy == 0.0
        pnl.append(_decimal(price) - 1 if won else -1.0)
        p_side = r["p"][k]["over"] if over else r["p"][k]["under"]
        if p_side * _decimal(price) - 1 > 0:
            n_ev += 1
            pnl_ev.append(_decimal(price) - 1 if won else -1.0)
    bands = []
    for lo, hi in BANDS:
        m = (q >= lo) & (q < hi)
        if m.any():
            bands.append({"band": [lo, min(hi, 1.0)], "n": int(m.sum()), "p_over": _r(q[m].mean()), "real_over": _r(y[m].mean())})
    fo = np.array([r["p"][k]["over"] > r["p"][k]["under"] for r in S])
    fu = np.array([r["p"][k]["under"] > r["p"][k]["over"] for r in S])
    pnl_a = np.array(pnl)
    sides = {}
    for nm, m_, win in (("over", fo, y == 1.0), ("under", fu, y == 0.0)):
        sides[nm] = {"favoured": int(m_.sum()), "won": int((m_ & win).sum()),
                     "hit_rate": _r((m_ & win).sum() / m_.sum()) if m_.any() else None,
                     "roi": _r(pnl_a[m_].mean()) if m_.any() else None}
    cal_gap = sum(b["n"] * abs(b["p_over"] - b["real_over"]) for b in bands) / len(S) if bands else None
    s.update({"sides": sides, "calibration_gap": _r(cal_gap), "real_over_rate": _r(y.mean()), "brier": _r(np.mean((q - y) ** 2), 4), "brier_book_novig": _r(np.mean((nv - y) ** 2), 4),
              "side_hit_rate": _r(np.mean((q > 0.5) == (y == 1.0))),
              "roi_favoured_side": _r(np.mean(pnl)), "roi_positive_ev": _r(np.mean(pnl_ev)) if pnl_ev else None, "n_positive_ev": n_ev,
              "calibration": bands})
    return s
