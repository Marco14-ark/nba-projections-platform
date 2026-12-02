"""PBP_ESTIMATE_V1 (V28 study, shadow STACK_V15_EST_RATES only): play-by-play fields estimated from box-score fields for
recent games that have no official play-by-play (rows with a non-NULL `source`, written from verified alternate boxes).

Validated walk-forward (docs/FASE_V29_SESGO_UNDER.md, section 5): with 7/14/21 days of missing play-by-play the
estimated rates match rates fitted on the full official data (prop CRPS difference within +-0.002) and beat the
stale rates the Champion uses today.

  game possessions       per team FGA + 0.44*FTA - OREB + TOV, mean of both teams (V25 estimator)
  periods                from the team minutes (240 + 25 per overtime)
  on-court context       team / opponent totals x player minutes / game minutes
  FT trips               FTA x the player's own trips per FTA from official games (shrunk to league)
  shot zones             2PA / 2PM split rim vs mid with the player's official shares (historical profile kept)

A game is estimated only when every played row of BOTH teams has fga, fgm, fg3a, fg3m, fta, oreb, tov and pts
(a missing stat is never 0); otherwise it stays out of the rates, exactly as for the Champion. Official rows are never
touched. Uses only the rows it is given (the caller passes games before the forecast date)."""
from __future__ import annotations

import numpy as np
import pandas as pd

PBP = ["rim_fga", "rim_fgm", "mid_fga", "c3_fga", "ab3_fga", "ft_trips", "team_poss_on", "team_fga_on", "team_fgm_on",
       "team_miss_on", "opp_fga_on", "opp_miss_on", "team_pts_on", "opp_pts_on"]
NEED = ["fga", "fgm", "fg3a", "fg3m", "fta", "oreb", "tov", "pts", "minutes"]


def shares(official: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    p = official[official["played"] == 1].dropna(subset=["ft_trips", "rim_fga", "rim_fgm"])
    p = p.assign(fg2a=p["fga"] - p["fg3a"], fg2m=p["fgm"] - p["fg3m"])
    S = p.groupby("player_id")[["ft_trips", "fta", "rim_fga", "fg2a", "rim_fgm", "fg2m"]].sum()
    L = S.sum()
    lg = {"trip": float(L.ft_trips / L.fta) if L.fta else 0.44, "rima": float(L.rim_fga / L.fg2a) if L.fg2a else 0.5,
          "rimm": float(L.rim_fgm / L.fg2m) if L.fg2m else 0.6}
    out = pd.DataFrame(index=S.index)
    out["trip"] = (S.ft_trips + 20 * lg["trip"]) / (S.fta + 20)
    out["rima"] = (S.rim_fga + 40 * lg["rima"]) / (S.fg2a + 40)
    out["rimm"] = (S.rim_fgm + 30 * lg["rimm"]) / (S.fg2m + 30)
    return out, lg


def estimate_missing(logs: pd.DataFrame, games: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, list[str]]:
    """-> (logs with estimated PBP fields on eligible verified rows, games with estimated possessions/periods, game ids)."""
    if "source" not in logs.columns or not logs["source"].notna().any():
        return logs, games, []
    alt = logs[logs["source"].notna()]
    pl = alt[alt["played"] == 1]
    ok_games = [g for g, d in pl.groupby("game_id") if d["team_id"].nunique() == 2 and d[NEED].notna().all().all()]
    if not ok_games:
        return logs, games, []
    sh, lg = shares(logs[logs["source"].isna()])
    sel = logs["game_id"].isin(ok_games) & logs["source"].notna()
    r = logs.loc[sel].copy()
    p = r[r["played"] == 1]
    team = p.groupby(["game_id", "team_id"]).agg(fga=("fga", "sum"), fgm=("fgm", "sum"), fta=("fta", "sum"), oreb=("oreb", "sum"),
                                                 tov=("tov", "sum"), pts=("pts", "sum"), mins=("minutes", "sum")).reset_index()
    team["poss"] = team.fga + 0.44 * team.fta - team.oreb + team.tov
    g = team.groupby("game_id").agg(gposs=("poss", "mean"), mins=("mins", "mean"))
    g["periods"] = (4 + np.clip(np.round((g["mins"] - 240.0) / 25.0), 0, None)).astype(int)
    team = team.join(g[["gposs", "periods"]], on="game_id")
    opp = team[["game_id", "team_id", "fga", "fgm", "pts"]].rename(columns={"team_id": "o_team_id", "fga": "o_fga", "fgm": "o_fgm", "pts": "o_pts"})
    tt = team.merge(opp, on="game_id")
    tt = tt[tt["team_id"] != tt["o_team_id"]]
    m = r[["game_id", "team_id", "player_id", "played", "minutes", "fga", "fgm", "fg3a", "fg3m", "fta"]].merge(
        tt[["game_id", "team_id", "gposs", "periods", "fga", "fgm", "pts", "o_fga", "o_fgm", "o_pts"]].rename(
            columns={"fga": "T_fga", "fgm": "T_fgm", "pts": "T_pts"}), on=["game_id", "team_id"], how="left")
    on = (m["minutes"] / (48 + 5 * (m["periods"] - 4))).where(m["played"] == 1)
    tr = m["player_id"].map(sh["trip"]).fillna(lg["trip"])
    ra = m["player_id"].map(sh["rima"]).fillna(lg["rima"])
    rm = m["player_id"].map(sh["rimm"]).fillna(lg["rimm"])
    fg2a, fg2m = m["fga"] - m["fg3a"], m["fgm"] - m["fg3m"]
    est = {"team_poss_on": m.gposs * on, "team_fga_on": m.T_fga * on, "team_fgm_on": m.T_fgm * on,
           "team_miss_on": (m.T_fga - m.T_fgm) * on, "opp_fga_on": m.o_fga * on, "opp_miss_on": (m.o_fga - m.o_fgm) * on,
           "team_pts_on": m.T_pts * on, "opp_pts_on": m.o_pts * on, "ft_trips": m["fta"] * tr,
           "rim_fga": fg2a * ra, "rim_fgm": np.minimum(fg2m * rm, fg2a * ra), "mid_fga": fg2a * (1 - ra)}
    played = (m["played"] == 1).to_numpy()
    out = logs.copy()
    idx = out.index[sel.to_numpy()]
    for c, v in est.items():
        if c not in out.columns:
            out[c] = np.nan
        out[c] = out[c].astype(float)
        out.loc[idx, c] = np.where(played, v.to_numpy(dtype=float), np.nan)
    gg = games.copy()
    for c in ("home_poss", "away_poss", "periods"):
        if c not in gg.columns:
            gg[c] = np.nan
        gg[c] = gg[c].astype(float)
    gm = gg["game_id"].isin(g.index) & gg["home_poss"].isna()
    gg.loc[gm, "home_poss"] = gg.loc[gm, "game_id"].map(g["gposs"]).to_numpy()
    gg.loc[gm, "away_poss"] = gg.loc[gm, "game_id"].map(g["gposs"]).to_numpy()
    pm = gg["game_id"].isin(g.index) & gg["periods"].isna()
    gg.loc[pm, "periods"] = gg.loc[pm, "game_id"].map(g["periods"]).to_numpy()
    return out, gg, ok_games
