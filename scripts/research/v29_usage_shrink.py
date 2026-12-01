"""V29 STUDY (research only): is the usage rate compressed toward the league mean (stars too low, bench too high)?

  python scripts/research/v29_usage_shrink.py DB OUT.json --start D --end D [--every 2]

For each test date d the opportunity-rates model is fitted on games strictly before d (walk-forward, same code as the
Champion) under several usage priors, and the predicted usage is compared with the usage each player actually had that day
(uses / team possessions on court, official play-by-play), by pre-game volume tier. No simulation, no sportsbook data.

Priors (only the usage prior changes; every other rate is the Champion's):
  CHAMPION       shrink toward the league mean, k_use = 150 on-court possessions
  K50            same prior, k_use = 50
  ROLE_PRIOR     shrink (k = 150) toward the mean usage of players in the same minutes-per-game band (pre-game), i.e. a
                 role-aware prior instead of one league-wide mean (removes the 'double regression' of high-usage players)
  ROLE_PRIOR_K50 role prior with k = 50
  K50_HL20/HL10  k = 50 and a shorter recency half-life for usage only (20 / 10 games; RatesConfig.hl_use_games, V10)
Metric: weighted (by on-court possessions) bias and MSE of usage, per tier, plus implied FGA bias = use error x poss on
court x share of uses that are FGA."""
from __future__ import annotations

import argparse
import json
import os
import sys

import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from nba_platform.sim.rates import OpportunityRates, RatesConfig, _eb  # noqa: E402
import v28_rates_estimation as V28  # noqa: E402
from v29_usage_tiers import tiers  # noqa: E402

BANDS = [0, 12, 20, 26, 30, 34, 60]


def role_prior_use(R: OpportunityRates, hist: pd.DataFrame, k: float) -> pd.Series:
    """Re-shrink the usage of every player toward the mean usage of his minutes band (from the same weighted sums)."""
    p = hist[hist.played == 1].dropna(subset=["team_poss_on", "ft_trips"]).copy()
    p["uses"] = p.fga + p.tov + p.ft_trips
    p = p.sort_values(["player_id", "game_date_et"])
    age = p.groupby("player_id").cumcount(ascending=False).to_numpy()
    w = np.power(0.5, age / R.cfg.hl_player_games)
    season = R.as_of[:4] if int(R.as_of[5:7]) >= 8 else str(int(R.as_of[:4]) - 1)
    old = np.array([(d[:4] if int(d[5:7]) >= 8 else str(int(d[:4]) - 1)) != season for d in p.game_date_et])
    p["w"] = np.where(old, w * R.cfg.prior_season_weight, w)
    S = p.assign(u=p.uses * p.w, po=p.team_poss_on * p.w, mw=p.minutes * p.w).groupby("player_id")[["u", "po", "mw", "w"]].sum()
    mpg = S.mw / S.w
    band = pd.cut(mpg, BANDS, labels=False, include_lowest=True)
    raw = S.u / S.po
    bmean = (S.u.groupby(band).sum() / S.po.groupby(band).sum())
    prior = band.map(bmean).fillna(R.L["use"])
    return _eb(S.u.clip(lower=0), S.po, prior, k)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("db"), ap.add_argument("out")
    ap.add_argument("--start", required=True), ap.add_argument("--end", required=True), ap.add_argument("--every", type=int, default=2)
    a = ap.parse_args()
    logs, games = V28.load(a.db)
    games = games[games.game_id.isin(logs.dropna(subset=["team_poss_on"]).game_id)]
    logs = logs[logs.game_id.isin(games.game_id)]
    dates = sorted(d for d in games.game_date_et.unique() if a.start <= d <= a.end)[::a.every]
    T = tiers(logs, dates)
    rows = []
    for d in dates:
        hist, gh = logs[logs.game_date_et < d], games[games.game_date_et < d]
        base = OpportunityRates(hist, gh, d, RatesConfig())
        k50 = OpportunityRates(hist, gh, d, RatesConfig(k_use=50.0))
        rp = role_prior_use(base, hist, 150.0)
        rp50 = role_prior_use(base, hist, 50.0)
        h20 = OpportunityRates(hist, gh, d, RatesConfig(k_use=50.0, hl_use_games=20.0))
        h10 = OpportunityRates(hist, gh, d, RatesConfig(k_use=50.0, hl_use_games=10.0))
        day = logs[(logs.game_date_et == d) & (logs.played == 1)].dropna(subset=["team_poss_on", "ft_trips"])
        for x in day.itertuples():
            if x.player_id not in base.P.index or x.team_poss_on <= 0:
                continue
            uses = x.fga + x.tov + x.ft_trips
            rows.append({"date": d, "game_id": x.game_id, "player_id": x.player_id, "poss": x.team_poss_on, "uses": uses,
                         "f_fga": base.P.at[x.player_id, "f_fga"], "tier_rank": T[d].get(x.player_id),
                         "CHAMPION": base.P.at[x.player_id, "use"], "K50": k50.P.at[x.player_id, "use"],
                         "ROLE_PRIOR": rp.get(x.player_id, np.nan), "ROLE_PRIOR_K50": rp50.get(x.player_id, np.nan),
                         "K50_HL20": h20.P.at[x.player_id, "use"], "K50_HL10": h10.P.at[x.player_id, "use"]})
        print(d, len(rows), flush=True)
    R = pd.DataFrame(rows).dropna(subset=["ROLE_PRIOR"])
    R["tier"] = np.where(R.tier_rank.isna(), "T3", np.where(R.tier_rank <= 30, "T1", np.where(R.tier_rank <= 100, "T2", "T3")))
    out = {"dates": [dates[0], dates[-1], len(dates)], "n": len(R), "variants": {}}
    for v in ("CHAMPION", "K50", "ROLE_PRIOR", "ROLE_PRIOR_K50", "K50_HL20", "K50_HL10"):
        o = {}
        for t, S in list(R.groupby("tier")) + [("ALL", R)]:
            pred_uses = S[v] * S.poss
            err = pred_uses - S.uses                                   # per player-game, in uses
            g = err.groupby(S.game_id).sum(); gn = err.groupby(S.game_id).size()
            rng = np.random.default_rng(2); idx = rng.integers(0, len(g), (1000, len(g)))
            bs = g.to_numpy()[idx].sum(1) / gn.to_numpy()[idx].sum(1)
            o[t] = {"n": len(S), "pred_use": round(float((S[v] * S.poss).sum() / S.poss.sum()), 4),
                    "actual_use": round(float(S.uses.sum() / S.poss.sum()), 4),
                    "uses_bias_per_game": round(float(err.mean()), 3), "ci95": [round(float(np.percentile(bs, 2.5)), 3), round(float(np.percentile(bs, 97.5)), 3)],
                    "implied_fga_bias": round(float((err * S.f_fga).mean()), 3),
                    "mse_uses": round(float((err ** 2).mean()), 3)}
        out["variants"][v] = o
    json.dump(out, open(a.out, "w"), indent=1)
    for v, o in out["variants"].items():
        print(v, {t: (x["pred_use"], x["actual_use"], x["uses_bias_per_game"], x["ci95"], x["mse_uses"]) for t, x in o.items()})


if __name__ == "__main__":
    main()
