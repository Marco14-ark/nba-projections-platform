"""V56 continuous audit of the main model V18-B: location error and dispersion error kept apart (read-only).

  python scripts/eval/v56_monitor.py OUT.json [DB]        (env NBA_DATA_DIR)

Unit: every player who PLAYED x market in the last snapshot frozen before tip of each final game (books void the rest). Each
number is given for the snapshot's distribution (`before`: simulations without the player counted as 0) and for the one the
page shows (`shown`: given that he plays, nba_platform/sim/conditional.py), on exactly the same rows.
  location     bias = mean(projection - actual), MAE of the median
  dispersion   sd_ratio = sd of the PIT over its ideal value sqrt(1/12) (< 1: intervals too wide, > 1: too narrow), coverage of
               the central 50% and 80%
  overall      CRPS; Brier and log loss of Over at a pregame reference line (median of his last 10 games + 0.5), after the
               page's calibration; the Over rate it gives and the real one
Integer outcomes use the mid-PIT with its uniform width, so no random draw is involved. CI: bootstrap by game.
Reference lines are not sportsbook lines: the comparison with books is scripts/eval/v53_role_lines.py. Decides nothing."""
import json, os, sqlite3, sys
from datetime import datetime, timezone
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
import numpy as np
import pandas as pd
from nba_platform.eval.roles import roles_on, usage_rows
from nba_platform.results.three_way import Model, page_probs
from nba_platform.sim.conditional import given_played

D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")
COL = {"PTS": ("pts",), "REB": ("reb",), "AST": ("ast",), "3PM": ("fg3m",), "PRA": ("pts", "reb", "ast"), "PR": ("pts", "reb"),
       "PA": ("pts", "ast"), "RA": ("reb", "ast"), "FGA": ("fga",), "FGM": ("fgm",), "3PA": ("fg3a",)}
SINCE = "2026-12-11"


def score(lo, counts, y):
    """(mean, median, crps, pit mean, pit second moment, in 50%, in 80%) of an integer distribution at outcome y"""
    c = np.asarray(counts, float)
    p = c / c.sum()
    x = np.arange(len(p)) + lo
    F = np.cumsum(p)
    crps = float(np.sum((F - (x >= y)) ** 2)) + (max(0, lo - y) if y < lo else max(0, y - x[-1]))
    k = int(y) - lo
    a = 0.0 if k <= 0 else float(F[min(k, len(F)) - 1])
    b = 0.0 if k < 0 else float(F[min(k, len(F) - 1)])
    q = lambda t: x[min(int(np.searchsorted(F, t - 1e-12)), len(x) - 1)]
    return float(p @ x), float(q(.5)), crps, (a + b) / 2, (a * a + a * b + b * b) / 3, q(.25) <= y <= q(.75), q(.1) <= y <= q(.9)


def rows(db, cal, since=SINCE):
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    L = pd.read_sql("SELECT game_id, player_id, team_id, game_date_et, played, minutes, fga, fgm, fta, tov, pts, reb, ast, fg3m, fg3a FROM player_game_logs "
                    "WHERE game_date_et >= '2026-07-01'", c)
    G = pd.read_sql("SELECT game_id, game_date_et, tip_utc FROM games WHERE game_date_et >= ? ORDER BY tip_utc", c, params=(since,))
    G = G[G.game_id.isin(set(L.game_id))]
    U, M = usage_rows(L), Model(c)
    P = L[(L.played == 1) & (L.minutes > 0)].sort_values("game_date_et")
    hist = {p: g for p, g in P.groupby("player_id")}
    by_game = {g: x.set_index("player_id") for g, x in P.groupby("game_id")}
    role, out = {}, []
    for g in G.itertuples():
        sid = M.snapshot_before(g.game_id, g.tip_utc)
        if not sid or g.game_id not in by_game:
            continue
        R = role.setdefault(g.game_date_et, None) or roles_on(U, g.game_date_et)
        role[g.game_date_et] = R
        lab, act = M.label(sid), by_game[g.game_id]
        dnp = dict(c.execute("SELECT player_id, p_dnp FROM prop_forecasts WHERE snapshot_id=? AND scenario=? AND market='PTS'", (sid, lab)).fetchall())
        for pid, mk, lo, cn in c.execute("SELECT player_id, market, lo, counts FROM prop_distributions WHERE snapshot_id=? AND scenario=?", (sid, lab)):
            if pid not in act.index or mk not in COL:
                continue
            x = act.loc[pid]
            y = float(sum(x[k] for k in COL[mk]))
            c0 = json.loads(cn)
            c1 = given_played(lo, c0, dnp.get(pid))
            h = hist[pid]
            h = h[h.game_date_et < g.game_date_et].tail(10)
            line = float(np.floor(np.median(sum(h[k] for k in COL[mk]))) + .5) if len(h) >= 5 else np.nan
            s0 = score(lo, c0, y)
            s1 = score(lo, c1, y) if c1 != c0 else s0
            o0 = o1 = np.nan
            if line == line:
                o0 = page_probs(cal, mk, lo, c0, line)["over"]
                o1 = page_probs(cal, mk, lo, c1, line)["over"] if c1 != c0 else o0
            out.append((g.game_id, R.get(pid, ("SIN_HISTORIA",))[0], mk, y, line, *s0, o0, *s1, o1))
    K = ["mean", "med", "crps", "u", "uu", "in50", "in80", "over"]
    return pd.DataFrame(out, columns=["g", "role", "mk", "y", "line", *(k + "0" for k in K), *(k + "1" for k in K)])


def _ci(d, g, B=1000):
    a = pd.DataFrame({"d": np.asarray(d, float), "g": np.asarray(g)}).groupby("g").d.agg(["sum", "size"]).to_numpy(float)
    i = np.random.default_rng(56).integers(0, len(a), (B, len(a)))
    return [round(float(v), 4) for v in np.percentile(a[i, 0].sum(1) / a[i, 1].sum(1), [2.5, 97.5])]


def _ll(p, y):
    p = np.clip(p, 1e-4, 1 - 1e-4)
    return -(y * np.log(p) + (1 - y) * np.log(1 - p))


def summary(q):
    r = {"n": int(len(q)), "games": int(q.g.nunique())}
    l = q[q.line.notna()]
    yo = (l.y > l.line).astype(float)
    for s, name in (("0", "before"), ("1", "shown")):
        u = q["u" + s]
        r[name] = {"bias": round(float((q["mean" + s] - q.y).mean()), 3), "mae": round(float((q["med" + s] - q.y).abs().mean()), 3),
                   "crps": round(float(q["crps" + s].mean()), 4), "sd_ratio": round(float(np.sqrt(max(q["uu" + s].mean() - u.mean() ** 2, 0) * 12)), 3),
                   "pit_mean": round(float(u.mean()), 3), "cov50": round(float(q["in50" + s].mean()), 3), "cov80": round(float(q["in80" + s].mean()), 3)}
        if len(l):
            p = l["over" + s]
            b = pd.cut(p, [0, .35, .45, .55, .65, 1.0])
            r[name].update({"p_over": round(float(p.mean()), 4), "brier": round(float(((p - yo) ** 2).mean()), 4), "logloss": round(float(_ll(p, yo).mean()), 4),
                            "bands": [{"band": str(k), "n": int(len(z)), "pred": round(float(z.mean()), 3), "real": round(float(yo[z.index].mean()), 3)}
                                      for k, z in p.groupby(b, observed=True)]})
    r["real_over"] = round(float(yo.mean()), 4) if len(l) else None
    if r["games"] >= 10:
        r["diff"] = {"crps": round(float((q.crps1 - q.crps0).mean()), 4), "crps_ci95": _ci(q.crps1 - q.crps0, q.g)}
        r["bias_shown_ci95"] = _ci(q.mean1 - q.y, q.g)
        if len(l):
            d = _ll(l.over1, yo) - _ll(l.over0, yo)
            r["diff"].update({"logloss": round(float(d.mean()), 4), "logloss_ci95": _ci(d, l.g)})
    return r


def main(out, db=None):
    cal = json.load(open(os.path.join(ROOT, "models", "calibration_beta_mkt.json")))
    q = rows(db or os.path.join(D, "live", "shadow_STACK_V18B_ROLE.db"), cal)
    res = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "model": "V18B", "since": SINCE, "rule": __doc__.split("\n\n", 1)[1].strip(),
           "all": summary(q), "by_market": {m: summary(z) for m, z in q.groupby("mk")}, "by_role": {m: summary(z) for m, z in q.groupby("role")},
           "by_role_market": {f"{a}|{b}": summary(z) for (a, b), z in q[q.mk.isin(["PTS", "REB", "AST", "3PM", "PRA"])].groupby(["role", "mk"])}}
    json.dump(res, open(out, "w"), indent=1)
    f = lambda k, r: print(f"{k:24s} n={r['n']:6d} g={r['games']} real%O={r['real_over']} | " + " | ".join(
        f"{s}: bias {r[s]['bias']:+.2f} mae {r[s]['mae']:.2f} crps {r[s]['crps']:.3f} sdr {r[s]['sd_ratio']:.2f} c50 {r[s]['cov50']:.2f} c80 {r[s]['cov80']:.2f} pO {r[s].get('p_over')} LL {r[s].get('logloss')} Br {r[s].get('brier')}"
        for s in ("before", "shown")) + f" | d {r.get('diff')} biasCI {r.get('bias_shown_ci95')}")
    f("ALL", res["all"])
    for part in ("by_role", "by_market", "by_role_market"):
        for k, r in res[part].items():
            f(k, r)


if __name__ == "__main__":
    main(*sys.argv[1:3])
