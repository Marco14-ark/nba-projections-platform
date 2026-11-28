"""V13 Market Opportunities ranking.

The ranking never turns a row into a recommendation: the decision (VALUE / NO_BET, research flag)
comes from value.evaluate. This module only orders priced sides by conservative EV discounted by
data quality, and labels the confidence of the comparison.

quality = freshness(odds) x age(forecast) x calibration(market) x player_certainty x injury_risk, each in [0, 1].
score   = conservative EV x quality   (a negative conservative EV stays negative)
"""
from __future__ import annotations

from .value import STALE_MINUTES

STALE_FORECAST_MIN = 24 * 60     # a frozen forecast older than this never feeds an opportunity (research or value)
RISKY_STATUS = {"QUESTIONABLE", "DOUBTFUL", "GAME_TIME_DECISION", "PROBABLE"}


def factors(row: dict, forecast_age_min: float | None, minutes: dict | None = None, p_dnp: float | None = None,
            own_status: str | None = None) -> dict:
    age = row.get("odds_age_min")
    f_fresh = 0.0 if age is None else max(0.0, 1.0 - max(0.0, age) / STALE_MINUTES)
    # forecast age: full weight within 2 h of the snapshot, linear decay to 0.4 at 14 h
    if forecast_age_min is None:
        f_age = 0.5
    else:
        h = max(0.0, forecast_age_min) / 60
        f_age = 1.0 if h <= 2 else max(0.4, 1.0 - 0.05 * (h - 2))
    unc = row.get("uncertainty")
    f_cal = 0.5 if unc is None else max(0.3, 1.0 - 8.0 * unc)      # 0.01 -> 0.92, 0.04 -> 0.68, 0.05 -> 0.6
    f_player = 1.0
    if row.get("kind") == "PLAYER":
        m = (minutes or {}).get("mean") or 0.0
        width = ((minutes or {}).get("p90") or m) - ((minutes or {}).get("p10") or m)
        rel = width / m if m > 0 else 1.0
        f_player = max(0.2, 1.0 - 2.0 * (p_dnp or 0.0) - 0.3 * max(0.0, rel - 0.5))
    f_inj = 1.0
    if "LATE_STATUS_CHANGE" in (row.get("blockers") or []):
        f_inj = 0.3
    elif own_status in RISKY_STATUS:
        f_inj = 0.6 if own_status != "PROBABLE" else 0.9
    if "CONDITIONAL_FORECAST" in (row.get("blockers") or []):
        f_inj = min(f_inj, 0.6)
    q = f_fresh * f_age * f_cal * f_player * f_inj
    return {"fresh": round(f_fresh, 3), "forecast_age": round(f_age, 3), "calibration": round(f_cal, 3),
            "player": round(f_player, 3), "injury": round(f_inj, 3), "quality": round(q, 3)}


def confidence(quality: float) -> str:
    return "ALTA" if quality >= 0.7 else "MEDIA" if quality >= 0.45 else "BAJA"


def status(row: dict) -> str:
    """VALUE (validated, conservative edge, no blocker) | RESEARCH (only blocker: market not yet validated) | NO_BET."""
    if row.get("decision") == "VALUE":
        return "VALUE"
    return "RESEARCH" if row.get("research") else "NO_BET"


def annotate(row: dict, **kw) -> dict:
    f = factors(row, **kw)
    evc = row.get("ev_conservative")
    row["quality"] = f
    row["confidence"] = confidence(f["quality"])
    row["status"] = status(row)
    row["score"] = None if evc is None else round(evc * f["quality"] if evc > 0 else evc, 4)
    return row


STATUS_ORDER = {"VALUE": 0, "RESEARCH": 1, "NO_BET": 2}


def sort_key(row: dict):
    return (STATUS_ORDER.get(row.get("status"), 3), -(row["score"] if row.get("score") is not None else -9),
            row.get("odds_age_min") if row.get("odds_age_min") is not None else 9e9)


def block_stale(row: dict, forecast_age_min: float | None) -> dict:
    """Old forecasts (e.g. a 3-day-old INITIAL snapshot vs today's line) are not comparable to a current price."""
    if forecast_age_min is not None and forecast_age_min > STALE_FORECAST_MIN:
        row["blockers"] = list(row.get("blockers") or []) + ["STALE_FORECAST"]
        row["decision"], row["research"] = "NO_BET", False
    return row
