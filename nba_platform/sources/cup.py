"""NBA Cup (Emirates NBA Cup) identification.

Official facts (NBA schedule, scheduleLeagueV2): every Cup game carries gameLabel 'Emirates NBA Cup' and a gameSubLabel
('East Group A' ... 'West Group C', 'East Quarterfinal', 'West Semifinal', 'Championship'); group games have
gameSubtype 'in-season', knockout games 'in-season-knockout'. Group, quarterfinal and semifinal games are REGULAR-SEASON
games (gameId 002...) and count in the standings; the Championship is its own game type (gameId 006...) and does NOT
count toward the regular season. Knockout games are created with undetermined teams (teamId 0) and filled when the
previous round ends.

Sources, in order: the schedule row itself (cl / csl / cst / neu fields kept by the captures), then the official
reference copy models/nba_cup_<season>.json (read from the NBA schedule in a browser on www.nba.com), then the gameId
type (006 = Championship). Nothing is guessed from team names or dates."""
from __future__ import annotations

import functools
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PHASE_ES = {"GROUP": "Fase de grupos", "QUARTERFINAL": "Cuartos de final", "SEMIFINAL": "Semifinal", "FINAL": "Final"}
CONF_ES = {"East": "Este", "West": "Oeste"}


@functools.lru_cache(maxsize=4)
def reference(season: str = "2026-27") -> dict:
    p = os.path.join(ROOT, "models", f"nba_cup_{season[:4]}.json")
    try:
        return json.load(open(p))
    except (OSError, ValueError):
        return {"games": {}}


def _phase(sub_label: str | None) -> str | None:
    s = (sub_label or "").lower()
    if "group" in s:
        return "GROUP"
    if "quarter" in s:
        return "QUARTERFINAL"
    if "semi" in s:
        return "SEMIFINAL"
    if "champion" in s or s.strip() == "final":
        return "FINAL"
    return None


def classify(game_id: str, row: dict | None = None, season: str = "2026-27") -> dict | None:
    """Cup info for a game, or None if it is not an NBA Cup game."""
    row = row or {}
    label, sub, neutral = row.get("cl"), row.get("csl"), row.get("neu")
    src = "schedule"
    if not (label and "cup" in str(label).lower()):
        ref = reference(season)["games"].get(str(game_id))
        if ref:
            sub, neutral, src = ref.get("sub_label"), ref.get("neutral"), "reference"
        elif str(game_id).startswith("006"):
            sub, neutral, src = "Championship", None, "game_id"
        else:
            return None
    phase = _phase(sub) or ("FINAL" if str(game_id).startswith("006") else None)
    if phase is None:
        return None
    conf = next((c for c in CONF_ES if str(sub or "").startswith(c)), None)
    group = str(sub).split("Group", 1)[1].strip() if phase == "GROUP" and "Group" in str(sub) else None
    label_es = PHASE_ES[phase] + (f" · Grupo {CONF_ES[conf]} {group}" if group else f" · {CONF_ES[conf]}" if conf and phase != "GROUP" else "")
    return {"competition": "NBA_CUP", "phase": phase, "conference": conf, "group": group, "sub_label": sub,
            "knockout": phase in ("QUARTERFINAL", "SEMIFINAL", "FINAL"), "neutral": bool(neutral) if neutral is not None else None,
            "counts_regular_season": str(game_id).startswith("002"), "label": "NBA CUP", "phase_label": label_es, "source": src}


def competition_key(game_id: str, row: dict | None = None) -> str:
    """REGULAR | NBA_CUP_GROUP | NBA_CUP_KNOCKOUT | OTHER (for evaluations by competition and phase)."""
    c = classify(game_id, row)
    if c:
        return "NBA_CUP_KNOCKOUT" if c["knockout"] else "NBA_CUP_GROUP"
    return "REGULAR" if str(game_id).startswith("002") else "OTHER"
