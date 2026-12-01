"""V28 STUDY (research only, nothing in production changes): can box-score estimates replace the play-by-play fields the
opportunity-rates model needs for recent games, without hurting the prop forecasts?

  python scripts/research/v28_rates_estimation.py DB OUT_JSON [--start 2026-11-10] [--end 2026-11-27] [--lags 7,14] [--sims 2000]

Ground truth = official play-by-play games (all before the official feed stopped). For every test date d and lag k:
  ORACLE     rates fitted on every official game before d (what the Champion would have with full data)
  STALE      rates fitted only on games before d-k (what production does today: recent games are dropped from rates)
  ESTIMATED  STALE + games in [d-k, d) rebuilt ONLY from fields a box score has (Highlightly gives exactly these),
             their play-by-play fields replaced by estimates:
               game possessions      FGA + 0.44*FTA - OREB + TOV per team (V25 estimator), mean of both teams
               on-court team context team totals (poss, FGA, FGM, misses, points) x minutes / game minutes
               on-court opp context  opponent totals x minutes / game minutes
               FT trips              FTA x the player's own trips-per-FTA from official games (shrunk to league)
               shot zones            2PA / 2PM split rim vs mid with the player's own official shares (zones keep
                                     their historical profile; only volume and 2P% come from the box)
The minutes engine gets every game in all three variants (as in production since V27): only the rates input differs.
Same games, same seeds, same players; scored by game-clustered paired bootstrap.

Part 1 checks each estimated field row by row against the official value."""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys

import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)

import nba_platform.sim.validate as V  # noqa: E402
from nba_platform.sim.rates import OpportunityRates  # noqa: E402

PBP = ["rim_fga", "rim_fgm", "mid_fga", "c3_fga", "ab3_fga", "ft_trips", "team_poss_on", "team_fga_on", "team_fgm_on",
       "team_miss_on", "opp_fga_on", "opp_miss_on", "team_pts_on", "opp_pts_on"]
MARKETS = ("PTS", "REB", "AST", "3PM", "PRA")


def load(db):
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    logs = pd.read_sql("SELECT * FROM player_game_logs", c)
    games = pd.read_sql("SELECT * FROM games WHERE status=3", c)
    c.close()
    if "source" in logs:
        logs = logs[logs["source"].isna()].drop(columns="source")     # official rows only (ground truth)
    logs = logs[logs["game_id"].isin(games["game_id"])]
    return logs, games


def _player_shares(hist: pd.DataFrame) -> pd.DataFrame:
    """Per-player trips/FTA and rim shares of 2PA / 2PM from official rows, shrunk toward league."""
    p = hist[(hist["played"] == 1)].dropna(subset=["ft_trips", "rim_fga"])
    p = p.assign(fg2a=p["fga"] - p["fg3a"], fg2m=p["fgm"] - p["fg3m"])
    S = p.groupby("player_id")[["ft_trips", "fta", "rim_fga", "fg2a", "rim_fgm", "fg2m"]].sum()
    L = S.sum()
    lg = {"trip": L.ft_trips / L.fta, "rima": L.rim_fga / L.fg2a, "rimm": L.rim_fgm / L.fg2m}
    out = pd.DataFrame(index=S.index)
    out["trip"] = (S.ft_trips + 20 * lg["trip"]) / (S.fta + 20)
    out["rima"] = (S.rim_fga + 40 * lg["rima"]) / (S.fg2a + 40)
    out["rimm"] = (S.rim_fgm + 30 * lg["rimm"]) / (S.fg2m + 30)
    return out, lg


def estimate(rows: pd.DataFrame, games: pd.DataFrame, shares: pd.DataFrame, lg: dict) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Rebuild the play-by-play fields of `rows` from box fields only. Returns (rows, games with estimated possessions)."""
    r = rows.copy()
    r[PBP] = np.nan
    pl = r[r["played"] == 1]
    team = pl.groupby(["game_id", "team_id"]).agg(fga=("fga", "sum"), fgm=("fgm", "sum"), fta=("fta", "sum"),
                                                  oreb=("oreb", "sum"), tov=("tov", "sum"), pts=("pts", "sum")).reset_index()
    team["poss"] = team.fga + 0.44 * team.fta - team.oreb + team.tov
    gp = team.groupby("game_id")["poss"].mean().rename("gposs")
    team = team.join(gp, on="game_id")
    opp = team.rename(columns={c: "o_" + c for c in ("fga", "fgm", "pts", "team_id")})[["game_id", "o_team_id", "o_fga", "o_fgm", "o_pts"]]
    tt = team.merge(opp, on="game_id")
    tt = tt[tt.team_id != tt.o_team_id]
    g = games.set_index("game_id")
    tt["gmin"] = 48 + 5 * (tt["game_id"].map(g["periods"]).fillna(4) - 4)
    m = r.merge(tt[["game_id", "team_id", "gposs", "fga", "fgm", "pts", "o_fga", "o_fgm", "o_pts", "gmin"]]
                .rename(columns={"fga": "T_fga", "fgm": "T_fgm", "pts": "T_pts"}), on=["game_id", "team_id"], how="left")
    on = (m["minutes"] / m["gmin"]).where(m["played"] == 1)
    sh = m["player_id"].map(shares["trip"]).fillna(lg["trip"])
    ra = m["player_id"].map(shares["rima"]).fillna(lg["rima"])
    rm = m["player_id"].map(shares["rimm"]).fillna(lg["rimm"])
    fg2a, fg2m = m["fga"] - m["fg3a"], m["fgm"] - m["fg3m"]
    est = pd.DataFrame({
        "team_poss_on": m.gposs * on, "team_fga_on": m.T_fga * on, "team_fgm_on": m.T_fgm * on,
        "team_miss_on": (m.T_fga - m.T_fgm) * on, "opp_fga_on": m.o_fga * on, "opp_miss_on": (m.o_fga - m.o_fgm) * on,
        "team_pts_on": m.T_pts * on, "opp_pts_on": m.o_pts * on,
        "ft_trips": m["fta"] * sh,
        "rim_fga": fg2a * ra, "rim_fgm": np.minimum(fg2m * rm, fg2a * ra), "mid_fga": fg2a * (1 - ra),
    })                                                   # positional (m keeps r's row order)
    est.loc[(m["played"] != 1).to_numpy(), :] = np.nan
    assert len(est) == len(r)
    for c in est:
        r[c] = est[c].to_numpy()
    gg = games.copy().astype({"home_poss": float, "away_poss": float})
    pos = gg["game_id"].map(gp)
    sel = gg["game_id"].isin(rows["game_id"])
    gg.loc[sel, "home_poss"] = pos[sel]
    gg.loc[sel, "away_poss"] = pos[sel]
    return r, gg


def field_check(logs, games, start, end):
    """Part 1: estimated vs official, player-games in [start, end]."""
    test = logs[(logs.game_date_et >= start) & (logs.game_date_et <= end) & (logs.played == 1)].dropna(subset=["team_poss_on"])
    shares, lg = _player_shares(logs[logs.game_date_et < start])
    est, gg = estimate(test, games, shares, lg)
    out = {}
    for c in ("team_poss_on", "team_miss_on", "opp_miss_on", "team_fgm_on", "ft_trips", "rim_fga", "rim_fgm"):
        a, b = test[c].to_numpy(float), est[c].to_numpy(float)
        ok = np.isfinite(a) & np.isfinite(b)
        out[c] = {"n": int(ok.sum()), "official_mean": round(float(a[ok].mean()), 3), "mae": round(float(np.abs(a[ok] - b[ok]).mean()), 3),
                  "bias": round(float((b[ok] - a[ok]).mean()), 3), "corr": round(float(np.corrcoef(a[ok], b[ok])[0, 1]), 4)}
    og = games[games.game_id.isin(test.game_id)].set_index("game_id")
    eg = gg[gg.game_id.isin(test.game_id)].set_index("game_id")
    offi = (og.home_poss + og.away_poss) / 2
    d = (eg.home_poss - offi).dropna()
    out["game_possessions"] = {"n": int(len(d)), "mae": round(float(d.abs().mean()), 3), "bias": round(float(d.mean()), 3)}
    return out


def make_rates_factory(mode, lag, all_logs, all_games):
    class _R(OpportunityRates):
        def __init__(self, hist, ghist, d, cfg=None):
            if mode == "ORACLE":
                return super().__init__(hist, ghist, d, cfg)
            cut = (pd.Timestamp(d) - pd.Timedelta(days=lag)).strftime("%Y-%m-%d")
            old, recent = hist[hist.game_date_et < cut], hist[hist.game_date_et >= cut]
            g = ghist.copy()
            rg = g.game_date_et >= cut
            if mode == "STALE":
                rr = recent.copy()
                rr[PBP] = np.nan                     # production today: recent rows carry no play-by-play fields
                g.loc[rg, ["home_poss", "away_poss"]] = np.nan
                return super().__init__(pd.concat([old, rr]), g, d, cfg)
            shares, lg = _player_shares(old)
            rr, g2 = estimate(recent, g, shares, lg)
            return super().__init__(pd.concat([old, rr]), g2, d, cfg)
    return _R


def run_variant(mode, lag, logs, games, dates, sims):
    V.OpportunityRates = make_rates_factory(mode, lag, logs, games)
    try:
        props, gms = V.walk_forward(logs, games, dates, n_sims=sims, seed=17)
    finally:
        V.OpportunityRates = OpportunityRates
    props["variant"], gms["variant"] = mode, mode
    return props, gms


def _logloss(p, y):
    p = np.clip(p, 1e-4, 1 - 1e-4)
    return -(y * np.log(p) + (1 - y) * np.log(1 - p))


def paired(a: pd.DataFrame, b: pd.DataFrame, col: str, reps=2000, seed=5):
    """mean(b - a) on the same player-game-market, CI by game-clustered bootstrap. Negative = b better (lower)."""
    k = ["game_id", "player_id", "market"]
    m = a[k + [col]].merge(b[k + [col]], on=k, suffixes=("_a", "_b")).dropna()
    m["d"] = m[col + "_b"] - m[col + "_a"]
    gsum = m.groupby("game_id")["d"].agg(["sum", "count"])
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(gsum), (reps, len(gsum)))
    s, n = gsum["sum"].to_numpy()[idx].sum(1), gsum["count"].to_numpy()[idx].sum(1)
    bs = s / n
    return {"n": int(len(m)), "games": int(len(gsum)), "delta": round(float(m.d.mean()), 4),
            "ci95": [round(float(np.percentile(bs, 2.5)), 4), round(float(np.percentile(bs, 97.5)), 4)]}


def score(props: dict[str, pd.DataFrame]) -> dict:
    for df in props.values():
        df["ll"] = _logloss(df["p_over"], df["over"]) if "p_over" in df else np.nan
        df["abs_err"] = (df["mean"] - df["actual"]).abs()
    out = {}
    for mk in MARKETS + ("ALL",):
        sel = {k: (v if mk == "ALL" else v[v.market == mk]) for k, v in props.items()}
        r = {k: {"crps": round(float(v.crps.mean()), 4), "mae": round(float(v.abs_err.mean()), 4),
                 "bias": round(float((v["mean"] - v.actual).mean()), 4), "logloss": round(float(v.ll.mean()), 4)} for k, v in sel.items()}
        for x, y in (("STALE", "ESTIMATED"), ("ORACLE", "ESTIMATED"), ("ORACLE", "STALE")):
            r[f"{y}_minus_{x}"] = {"crps": paired(sel[x], sel[y], "crps"), "logloss": paired(sel[x], sel[y], "ll")}
        out[mk] = r
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("db"), ap.add_argument("out")
    ap.add_argument("--start", default="2026-11-10"), ap.add_argument("--end", default="2026-11-27")
    ap.add_argument("--lags", default="7,14"), ap.add_argument("--sims", type=int, default=2000)
    ap.add_argument("--every", type=int, default=1)
    a = ap.parse_args()
    logs, games = load(a.db)
    games = games[games.game_id.isin(logs.dropna(subset=["team_poss_on"]).game_id)]   # official play-by-play games only
    logs = logs[logs.game_id.isin(games.game_id)]
    dates = sorted(d for d in games.game_date_et.unique() if a.start <= d <= a.end)[::a.every]
    res = {"dates": dates, "n_games": int(games.game_date_et.isin(dates).sum()), "sims": a.sims,
           "field_check": field_check(logs, games, a.start, a.end), "by_lag": {}}
    print(json.dumps(res["field_check"], indent=1), flush=True)
    oracle, _ = run_variant("ORACLE", 0, logs, games, dates, a.sims)
    for lag in [int(x) for x in a.lags.split(",")]:
        props = {"ORACLE": oracle}
        for mode in ("STALE", "ESTIMATED"):
            props[mode], _ = run_variant(mode, lag, logs, games, dates, a.sims)
            print(f"lag {lag} {mode}: {len(props[mode])} rows", flush=True)
        res["by_lag"][str(lag)] = score(props)
        print(json.dumps({lag: res["by_lag"][str(lag)]["ALL"]}, indent=1), flush=True)
        json.dump(res, open(a.out, "w"), indent=1)
    json.dump(res, open(a.out, "w"), indent=1)


if __name__ == "__main__":
    main()
