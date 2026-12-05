"""V43 Monte Carlo audit of the Champion's joint game simulator (read-only; research-audit 'v43_mc').

Works on a TEMPORARY COPY of the Champion database: nothing is written to the real state. For recent finished games the
pregame inputs are rebuilt as of the Champion's last snapshot time (logs strictly before the game date, injury rows
observed before that time), the all-available scenario is simulated with the Champion's minutes engine, opportunity
rates and joint config (default JointConfig; the margin anchor is the engine's point-differential rating, not the
production rating blend, so values differ slightly from the published ones - the audit is about the simulator's
mechanics, not about re-scoring).

Per game:
  accounting    accounting_check on every run (points, events, rebounds <= misses, assists <= teammates' makes,
                makes <= attempts, minutes = 240 + 25*OT)
  reproduce     same seed -> identical draws; different seed -> different draws
  convergence   5 seeds x n in (1000, 2500, 5000, 10000): spread across seeds of P(home win), P(total > reference median),
                mean margin / total, top scorer P(PTS > reference median) and PTS p90, vs a 40,000-draw reference;
                effective sample size of the importance resampling (ESS / n)
  dependence    correlations inside the 10,000-draw run: team score vs top scorer PTS, two top scorers of a team,
                PTS vs AST of a player, margin vs the leading team's starter minutes, total vs FGA, rebounds vs misses
  extremes      possessions at the 60 floor, team score min/max, excess kurtosis of the total, P(|margin| >= 20),
                assist clipping share, raw vs target SD of margin and total (importance tilt)"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
from datetime import datetime, timezone

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from nba_platform.db.store import Store  # noqa: E402
from nba_platform.lineups.resolve import expected_starters  # noqa: E402
from nba_platform.pipeline.autopilot import Autopilot  # noqa: E402
from nba_platform.sim.game_sim import GameSimulator, JointConfig, TeamInput, accounting_check  # noqa: E402

D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")
N_GAMES = int(os.environ.get("V43_MC_GAMES", "6"))
SIZES, SEEDS, REF_N = (1000, 2500, 5000, 10000), (11, 22, 33, 44, 55), 40000


def _r(x, k=4):
    return None if x is None or not np.isfinite(x) else round(float(x), k)


def corr(a, b):
    a, b = np.asarray(a, float), np.asarray(b, float)
    return _r(np.corrcoef(a, b)[0, 1], 3) if a.std() > 0 and b.std() > 0 else None


def main(path):
    tmp = tempfile.mkdtemp()
    db = os.path.join(tmp, "p.db")
    shutil.copyfile(os.path.join(D, "live", "prospective.db"), db)
    s = Store(db)
    pilot = Autopilot(s, with_sim=True, sim_n=10000)
    c = sqlite3.connect(db)
    rows = c.execute("""SELECT g.game_id, g.game_date_et, g.tip_utc, g.home_team_id, g.away_team_id, MAX(f.created_at)
                        FROM games g JOIN forecast_snapshots f ON f.game_id=g.game_id AND f.created_at < g.tip_utc
                        WHERE g.home_score IS NOT NULL GROUP BY g.game_id ORDER BY g.tip_utc DESC LIMIT ?""", (N_GAMES,)).fetchall()
    out = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "games": []}
    for gid, date, tip, h, a, snap_at in rows:
        g = {"game_id": gid, "game_date_et": date, "tip_utc": tip, "home_team_id": h, "away_team_id": a}
        t0 = time.time()
        home, away, _, eng = pilot.inputs(g, snap_at)
        sim = GameSimulator(eng, pilot.rates_for(date), JointConfig())
        ti = []
        for ctx in (home, away):
            av = ctx.available()
            ti.append(TeamInput(ctx.team_id, av, expected_starters(av, eng.start_scores(ctx.team_id, av), ctx.confirmed_starters),
                                ctx.minutes_caps, bool(ctx.confirmed_starters) and len(ctx.confirmed_starters) == 5))
        run = lambda n, seed: sim.simulate(ti[0], ti[1], n=n, seed=seed)  # noqa: E731
        ref = run(REF_N, 999)
        acc_ok = all(accounting_check(ref).values())
        # top scorers by reference mean
        H = ref.home
        order = np.argsort(-H.stats["pts"].mean(0))
        k1, k2 = int(order[0]), int(order[1])
        ref_tot_med = float(np.median(ref.total))
        ref_pts_med = float(np.median(H.stats["pts"][:, k1]))

        def metrics(gs):
            hp = gs.home.stats["pts"][:, k1]
            return {"p_home": float(np.mean(gs.margin > 0) + 0.5 * np.mean(gs.margin == 0)),
                    "p_total_over_ref_median": float(np.mean(gs.total > ref_tot_med)),
                    "mean_margin": float(gs.margin.mean()), "mean_total": float(gs.total.mean()),
                    "top_p_over_ref_median": float(np.mean(hp > ref_pts_med)), "top_p90": float(np.percentile(hp, 90)),
                    "ess_over_n": float(gs.meta["ess"] / len(gs.margin))}
        R = metrics(ref)
        conv = {}
        for n in SIZES:
            ms = []
            for sd in SEEDS:
                gs = run(n, sd)
                acc_ok = acc_ok and all(accounting_check(gs).values())
                ms.append(metrics(gs))
            conv[str(n)] = {k: {"sd_across_seeds": _r(np.std([m[k] for m in ms], ddof=1)),
                                "mean_abs_vs_ref": _r(np.mean([abs(m[k] - R[k]) for m in ms]))} for k in R}
            conv[str(n)]["ess_over_n_mean"] = _r(np.mean([m["ess_over_n"] for m in ms]), 3)
        a1, a2 = run(2500, 11), run(2500, 11)
        b1 = run(2500, 12)
        repro = {"same_seed_identical": bool(np.array_equal(a1.margin, a2.margin) and np.array_equal(a1.home.stats["pts"], a2.home.stats["pts"])),
                 "different_seed_differs": not bool(np.array_equal(a1.margin, b1.margin))}
        g10 = run(10000, 11)
        Hs, As = g10.home.stats, g10.away.stats
        lead = Hs if g10.home.score.mean() >= g10.away.score.mean() else As
        st_idx = np.argsort(-lead["minutes"].mean(0))[:5]
        sgn = 1 if lead is Hs else -1
        dep = {"home_score_vs_top_scorer_pts": corr(g10.home.score, Hs["pts"][:, k1]),
               "top_two_scorers_pts": corr(Hs["pts"][:, k1], Hs["pts"][:, k2]),
               "top_scorer_pts_vs_ast": corr(Hs["pts"][:, k1], Hs["ast"][:, k1]),
               "top_scorer_pts_vs_minutes": corr(Hs["pts"][:, k1], Hs["minutes"][:, k1]),
               "leading_team_margin_vs_starter_minutes": corr(sgn * g10.margin, lead["minutes"][:, st_idx].sum(1)),
               "total_vs_fga": corr(g10.total, Hs["fga"].sum(1) + As["fga"].sum(1)),
               "home_reb_vs_all_misses": corr(Hs["reb"].sum(1), g10.home.misses + g10.away.misses),
               "starter_minutes_sd_mean": _r(np.mean(lead["minutes"][:, st_idx].std(0)), 2),
               "top_scorer_pts_sd": _r(Hs["pts"][:, k1].std(), 2)}
        tot = g10.total.astype(float)
        ext = {"possessions_at_floor_share": _r(np.mean(g10.possessions <= 60), 5),
               "team_score_min_max": [int(min(g10.home.score.min(), g10.away.score.min())), int(max(g10.home.score.max(), g10.away.score.max()))],
               "total_excess_kurtosis": _r(((tot - tot.mean()) ** 4).mean() / tot.var() ** 2 - 3, 3),
               "p_abs_margin_ge_20": _r(np.mean(np.abs(g10.margin) >= 20), 3), "p_overtime": _r(np.mean(g10.n_ot > 0), 3),
               "assist_clip_share": [_r(g10.home.assist_clip, 5), _r(g10.away.assist_clip, 5)],
               "raw_sd_margin": _r(g10.meta["raw_sd_margin"], 2), "target_sd_margin": _r(g10.meta["target_sd_margin"], 2),
               "raw_sd_total": _r(g10.meta["raw_sd_total"], 2), "target_sd_total": _r(g10.meta["target_sd_total"], 2),
               "tilt_applied": g10.meta["tilt_applied"], "corr_latent_final": _r(g10.meta["corr_latent_final"], 3), "ess": _r(g10.meta["ess"], 0)}
        out["games"].append({"game_id": gid, "date": date, "accounting_all_runs_ok": acc_ok, "reference": {k: _r(v) for k, v in R.items()},
                             "convergence": conv, "reproducibility": repro, "dependence": dep, "extremes": ext,
                             "seconds": round(time.time() - t0, 1)})
        print(gid, round(time.time() - t0, 1), "s", flush=True)
    shutil.rmtree(tmp, ignore_errors=True)
    json.dump(out, open(path, "w"), indent=1, default=str)
    print(json.dumps(out, indent=1, default=str)[:3000])


if __name__ == "__main__":
    os.makedirs(os.path.dirname(os.path.abspath(sys.argv[1])), exist_ok=True)
    main(sys.argv[1])
