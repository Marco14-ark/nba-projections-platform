"""V53 player role categories from PRE-GAME information only (never names, fame, lines or the game's own box score).

For a game dated d, a player's role uses his last N_GAMES played games strictly before d:
  mpg   mean minutes
  usg   usage rate, minute-weighted: sum_i u_i * (team_min_i / 5) / team_u_i  /  sum_i min_i,
        u = FGA + 0.44 FTA + TOV (the player's own box), team_u / team_min = the same sums over his team in game i
Categories (fixed 2026-12-11, before any V53 result was computed):
  ESTRELLA            mpg >= 28 and usg >= 0.25
  TITULAR_SECUNDARIO  mpg >= 24, not ESTRELLA
  ROL                 14 <= mpg < 24
  SUPLENTE            mpg < 14
  SIN_HISTORIA        fewer than MIN_GAMES played games before d
A KEY teammate is an ESTRELLA or TITULAR_SECUNDARIO on the same team; "key teammate out" = one of them is on the game's
official inactive list (published before tip)."""
from __future__ import annotations

import numpy as np
import pandas as pd

N_GAMES, MIN_GAMES = 10, 5
CATS = ("ESTRELLA", "TITULAR_SECUNDARIO", "ROL", "SUPLENTE")
KEY = ("ESTRELLA", "TITULAR_SECUNDARIO")


def category(mpg: float, usg: float, n: int) -> str:
    if n < MIN_GAMES or not np.isfinite(mpg):
        return "SIN_HISTORIA"
    if mpg >= 28 and usg >= 0.25:
        return "ESTRELLA"
    if mpg >= 24:
        return "TITULAR_SECUNDARIO"
    return "ROL" if mpg >= 14 else "SUPLENTE"


def usage_rows(logs: pd.DataFrame) -> pd.DataFrame:
    """Played rows with per-game usage pieces: u, w = team_min/5/team_u (so usg_i = u * w / min)."""
    p = logs[(logs["played"] == 1) & (logs["minutes"] > 0)].copy()
    p = p[~p.duplicated(["game_id", "player_id"])]
    for c in ("fga", "fta", "tov"):
        p[c] = pd.to_numeric(p[c], errors="coerce").fillna(0.0)
    p["u"] = p["fga"] + 0.44 * p["fta"] + p["tov"]
    t = p.groupby(["game_id", "team_id"]).agg(team_min=("minutes", "sum"), team_u=("u", "sum")).reset_index()
    p = p.merge(t, on=["game_id", "team_id"], how="left")
    p["uw"] = np.where(p["team_u"] > 0, p["u"] * (p["team_min"] / 5.0) / p["team_u"], 0.0)
    return p.sort_values("game_date_et")[["player_id", "game_date_et", "minutes", "uw"]]


def roles_on(U: pd.DataFrame, d: str) -> dict:
    """{player_id: (category, mpg, usg, n)} from usage_rows() rows strictly before d."""
    h = U[U["game_date_et"] < d].groupby("player_id").tail(N_GAMES)
    g = h.groupby("player_id").agg(m=("minutes", "sum"), uw=("uw", "sum"), n=("minutes", "size"))
    out = {}
    for pid, r in g.iterrows():
        mpg = r.m / r.n
        usg = r.uw / r.m if r.m > 0 else 0.0
        out[pid] = (category(mpg, usg, int(r.n)), float(mpg), float(usg), int(r.n))
    return out


def key_out(roles: dict, team_inactive: list) -> tuple[int, float]:
    """(number of KEY teammates inactive, their summed usg x mpg - the opportunity that must be redistributed)."""
    k, load = 0, 0.0
    for pid in team_inactive:
        c = roles.get(pid)
        if c and c[0] in KEY:
            k += 1
            load += c[1] * c[2]
    return k, load
