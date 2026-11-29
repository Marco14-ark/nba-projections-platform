"""Projection Reliability Engine: operational integrity of each published prop / game market.

States (no percentages, no "confidence" scores):
  VALID    every operational check passed and nothing known blocks it. This is INTEGRITY, not proven betting value.
  CAUTION  may be shown as a reference, with a relevant uncertainty (e.g. conditional scenario, doubtful player,
           incomplete recent stats, low projected minutes, stale or mixed-time odds, abnormal line move).
  BLOCKED  must not be presented as current: material injury news not yet incorporated, roster conflict, invalid
           quote for the shown line, inconsistent snapshot, missing/forward-looking snapshot.
Statistical evidence (prospective error, calibration, sample size) is reported SEPARATELY and never changes the state.

Factor codes (A freshness, B personnel, C integrity, D market quality):"""
from __future__ import annotations

BLOCK, CAUTION = "BLOCKED", "CAUTION"
TXT = {
    "A_FORECAST_OUTDATED": "pronóstico anterior a la ventana actual o con más de 24 h",
    "A_INJURY_NOT_INCORPORATED": "lesión oficial posterior que el modelo aún no incorporó",
    "A_STATS_INCOMPLETE": "faltan partidos recientes en las estadísticas",
    "A_DEGRADED_INPUTS": "insumos en modo degradado (sin titulares confirmados)",
    "B_ROSTER_CONFLICT": "el jugador aparece en otro equipo o sin registro oficial",
    "B_PLAYER_STATUS_CHANGED": "cambió el estatus del jugador después del pronóstico",
    "B_DOUBTFUL_PARTICIPATION": "participación incierta (P no juega ≥ 25%)",
    "B_LOW_MINUTES": "pocos minutos proyectados",
    "B_CONDITIONAL": "depende de jugadores en duda (escenarios)",
    "C_NO_PREGAME_SNAPSHOT": "sin snapshot previo al inicio",
    "C_NO_DISTRIBUTION": "sin simulación completa para este mercado",
    "C_INCONSISTENT_MARKETS": "mercados relacionados inconsistentes",
    "C_PARTIAL_DATA": "snapshot con datos parciales",
    "D_QUOTE_REJECTED": "cuota rechazada por validación",
    "D_STALE_QUOTE": "cuota con más de 90 minutos",
    "D_MIXED_CAPTURE": "Over y Under capturados en momentos distintos",
    "D_ABNORMAL_MOVE": "movimiento anormal de línea pendiente de verificar",
}
SEVERITY = {"A_FORECAST_OUTDATED": BLOCK, "A_INJURY_NOT_INCORPORATED": BLOCK, "B_ROSTER_CONFLICT": BLOCK,
            "B_PLAYER_STATUS_CHANGED": BLOCK, "C_NO_PREGAME_SNAPSHOT": BLOCK, "C_INCONSISTENT_MARKETS": BLOCK,
            "D_QUOTE_REJECTED": BLOCK}


def state_of(codes: list[str]) -> str:
    if any(SEVERITY.get(c) == BLOCK for c in codes):
        return BLOCK
    return CAUTION if codes else "VALID"


def game_codes(validity: dict | None, freshness: dict | None, flag: str | None, has_snapshot: bool) -> list[str]:
    codes = []
    if not has_snapshot:
        return ["C_NO_PREGAME_SNAPSHOT"]
    reasons = (validity or {}).get("reasons") or []
    if any(r.startswith(("OUTDATED_WINDOW", "OUTDATED_AGE")) for r in reasons):
        codes.append("A_FORECAST_OUTDATED")
    if any(r.startswith("INJURY_AFTER_SNAPSHOT") for r in reasons):
        codes.append("A_INJURY_NOT_INCORPORATED")
    if any(r.startswith("ROSTER_UNCERTAIN") for r in reasons):
        codes.append("B_ROSTER_CONFLICT")
    if "CONDITIONAL" in reasons:
        codes.append("B_CONDITIONAL")
    if (freshness or {}).get("quality") == "STALE_STATS":
        codes.append("A_STATS_INCOMPLETE")
    if (freshness or {}).get("data_state") == "DEGRADED":
        codes.append("A_DEGRADED_INPUTS")
    if flag == "PARTIAL_DATA":
        codes.append("C_PARTIAL_DATA")
    return codes


def prop_codes(game: list[str], player: dict, market: str, invalid_status: str | None, quote: dict | None) -> list[str]:
    """player: exported player row (minutes, p_dnp, markets, dist, rotation). quote: displayed pair info or None."""
    codes = [c for c in game if c != "B_ROSTER_CONFLICT"]            # roster conflicts are player-specific below
    if invalid_status == "ROSTER_UNCERTAIN":
        codes.append("B_ROSTER_CONFLICT")
    elif invalid_status:
        codes.append("B_PLAYER_STATUS_CHANGED")
    if (player.get("p_dnp") or 0) >= 0.25:
        codes.append("B_DOUBTFUL_PARTICIPATION")
    if player.get("rotation") == "SECONDARY":
        codes.append("B_LOW_MINUTES")
    if market not in (player.get("dist") or {}):
        codes.append("C_NO_DISTRIBUTION")
    m = player.get("markets") or {}
    if market in ("PRA", "PR", "PA", "RA") and all(k in m for k in ("PTS", "REB", "AST")):
        parts = {"PRA": ("PTS", "REB", "AST"), "PR": ("PTS", "REB"), "PA": ("PTS", "AST"), "RA": ("REB", "AST")}[market]
        if abs((m[market].get("mean") or 0) - sum(m[k].get("mean") or 0 for k in parts)) > 0.5:
            codes.append("C_INCONSISTENT_MARKETS")
    if quote:
        codes += quote.get("codes") or []
    return sorted(set(codes))


def explain(codes: list[str]) -> list[str]:
    return [TXT.get(c, c) for c in codes]
