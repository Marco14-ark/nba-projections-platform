"""Data completeness of a final game (V22).

A final can arrive from several sources with different content. Every calculation states the fields it needs
and receives only the games that carry them; missing values are never filled with zeros or averages.

  SCORE_ONLY           verified final score only. Settles game markets; feeds score/margin models only.
  PLAYER_BOX_COMPLETE  verified individual box (player logs) without possessions/periods. Settles player props and
                       feeds per-player calculations that need only box fields.
  GAME_STATS_COMPLETE  player box + possessions + periods (official play-by-play). Feeds pace and efficiency.
  INCOMPLETE           not even a usable final score.
"""
from __future__ import annotations

import math

import pandas as pd

SCORE_ONLY, PLAYER_BOX, GAME_STATS, INCOMPLETE = "SCORE_ONLY", "PLAYER_BOX_COMPLETE", "GAME_STATS_COMPLETE", "INCOMPLETE"
RANK = {INCOMPLETE: 0, SCORE_ONLY: 1, PLAYER_BOX: 2, GAME_STATS: 3}

# fields each calculation needs (games-table columns); a game lacking any of them is excluded from that calculation only
REQUIRES = {
    "margin_model": ("home_score", "away_score"),
    "score_residuals": ("home_score", "away_score", "periods"),
    "ot_prior": ("periods",),
    "pace": ("home_poss", "away_poss", "periods"),
    "team_efficiency": ("home_poss", "away_poss", "periods"),
}


def _ok(v) -> bool:
    if v is None:
        return False
    try:
        return not (isinstance(v, float) and math.isnan(v)) and not pd.isna(v)
    except (TypeError, ValueError):
        return True


def classify(game: dict, has_player_box: bool) -> str:
    if not (_ok(game.get("home_score")) and _ok(game.get("away_score"))):
        return INCOMPLETE
    if not has_player_box:
        return SCORE_ONLY
    if all(_ok(game.get(k)) for k in ("home_poss", "away_poss", "periods")):
        return GAME_STATS
    return PLAYER_BOX


def annotate(games: pd.DataFrame, logs: pd.DataFrame) -> pd.DataFrame:
    """Adds a `completeness` column (player box = at least one player log for the game)."""
    g = games.copy()
    boxed = set(logs["game_id"]) if len(logs) and "game_id" in logs else set()
    g["completeness"] = [classify(r, r["game_id"] in boxed) for r in g.to_dict("records")] if len(g) else []
    return g


def usable(games: pd.DataFrame, calc: str) -> pd.DataFrame:
    """Rows carrying every field `calc` requires (explicit; never imputed)."""
    need = [c for c in REQUIRES[calc] if c in games.columns]
    missing = [c for c in REQUIRES[calc] if c not in games.columns]
    if missing:
        return games.iloc[0:0]
    return games.dropna(subset=need)
