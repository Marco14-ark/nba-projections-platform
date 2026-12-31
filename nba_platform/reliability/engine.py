"""Projection Reliability Engine (V20): three independent axes, never merged into one score.

DATA (operational integrity of the frozen pregame projection for its moment):
  VALID    every check that is ENFORCEABLE at this moment passed: forecast evaluated in the current window,
           every official injury observation incorporated, roster verified, recent results present in the stats,
           official injury reports present once the league deadline has passed. NOT a claim of betting value.
  CAUTION  usable as a reference with a real, named data gap (e.g. a team game missing from the stats,
           an official doubtful designation, scenario weights not justified, schedule/roster copy too old).
  BLOCKED  must not be presented as current (outdated forecast, injury not incorporated, roster conflict,
           inconsistent snapshot, no pregame snapshot).
MARKET (the sportsbook quote shown next to it): VALID (verified two-sided same-book pair, recent),
           STALE (real line but too old / sides captured at different times / move not verified), NO_MARKET_DATA.
MODEL (prospective evidence per market, from settled pregame quotes): VALIDATED only when the evidence rule in
           nba_platform/reliability/model_evidence.py is met; otherwise NOT_VALIDATED / INSUFFICIENT_DATA.

Inherent uncertainty that is NOT a data defect is kept separately in `uncertainty` (U_* codes) and shown as such:
expected (not yet confirmed) starters, low projected minutes, rotation DNP risk without an injury designation,
injury report not yet due. These never change the DATA state, and they are never hidden.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

BLOCK, CAUTION = "BLOCKED", "CAUTION"
ET = ZoneInfo("America/New_York")
TXT = {
    "A_FORECAST_OUTDATED": "pronóstico con más de 24 h sin revisar",
    "A_REFRESH_PENDING": "proyección vigente; falta la siguiente revisión programada antes del partido",
    "A_INJURY_NOT_INCORPORATED": "lesión oficial posterior que el modelo aún no incorporó",
    "A_STATS_INCOMPLETE": "tasas de tiro y uso sin los partidos recientes del equipo (no hay jugada por jugada oficial)",
    "A_SCHEDULE_STALE": "calendario guardado con más de 72 h",
    "A_ROSTER_STALE": "plantillas oficiales con más de 7 días",
    "B_ROSTER_CONFLICT": "el jugador aparece en otro equipo o sin registro oficial",
    "B_PLAYER_STATUS_CHANGED": "cambió el estatus del jugador después del pronóstico",
    "B_DOUBTFUL_PARTICIPATION": "designación oficial de duda (questionable/doubtful)",
    "B_TRADE_UNCONFIRMED": "traspaso anunciado sin confirmación oficial",
    "B_CONDITIONAL": "depende de jugadores en duda sin probabilidad justificada (escenarios)",
    "C_NO_PREGAME_SNAPSHOT": "sin snapshot previo al inicio",
    "C_NO_DISTRIBUTION": "sin simulación completa para este mercado",
    "C_INCONSISTENT_MARKETS": "mercados relacionados inconsistentes",
    "C_PARTIAL_DATA": "snapshot con datos parciales",
    "C_INJURY_REPORT_MISSING": "reporte oficial de lesiones ausente después del plazo de la liga",
    "C_SCENARIO_APPROX": "un jugador en duda de su equipo no se modeló como escenario",
    # market axis
    "D_QUOTE_REJECTED": "cuota rechazada por validación",
    "D_STALE_QUOTE": "cuota con más de 90 minutos",
    "D_MIXED_CAPTURE": "Over y Under capturados en momentos distintos",
    "D_ABNORMAL_MOVE": "movimiento anormal de línea pendiente de verificar",
    # uncertainty (not defects)
    "U_LINEUP_EXPECTED": "titulares esperados por el modelo (la liga aún no los confirma)",
    "U_LOW_MINUTES": "pocos minutos proyectados",
    "U_ROTATION_RISK": "riesgo de no jugar por rotación (sin designación de lesión)",
    "U_INJURY_REPORT_NOT_DUE": "el reporte oficial de lesiones aún no vence",
}
SEVERITY = {"A_FORECAST_OUTDATED": BLOCK, "A_INJURY_NOT_INCORPORATED": BLOCK, "B_ROSTER_CONFLICT": BLOCK,
            "B_PLAYER_STATUS_CHANGED": BLOCK, "C_NO_PREGAME_SNAPSHOT": BLOCK, "C_INCONSISTENT_MARKETS": BLOCK,
            "D_QUOTE_REJECTED": BLOCK}
MARKET_STALE_CODES = {"D_STALE_QUOTE", "D_MIXED_CAPTURE", "D_ABNORMAL_MOVE"}
DOUBT = {"QUESTIONABLE", "DOUBTFUL", "GAME_TIME_DECISION", "GTD"}
SCHEDULE_MAX_H = 72
ROSTER_MAX_D = 7


def is_uncertainty(code: str) -> bool:
    return code.startswith("U_")


def state_of(codes: list[str]) -> str:
    """DATA state from DATA codes (market D_* and uncertainty U_* codes are ignored here by construction)."""
    data = [c for c in codes if not c.startswith(("D_", "U_"))]
    if any(SEVERITY.get(c) == BLOCK for c in data):
        return BLOCK
    return CAUTION if data else "VALID"


def market_state(quote: dict | None) -> str:
    """quote: None when no verified two-sided same-book pair exists; else {'codes': [...]} from quote validation."""
    if not quote:
        return "NO_MARKET_DATA"
    codes = set(quote.get("codes") or [])
    if "D_QUOTE_REJECTED" in codes:
        return "NO_MARKET_DATA"
    return "STALE" if codes & MARKET_STALE_CODES else "VALID"


def injury_report_due(tip_utc: datetime, back_to_back: bool) -> datetime:
    """League rule: teams report by 5 p.m. local time the day before the game, or by 1 p.m. on game day for the
    second game of a back-to-back. Conservative clock: 8 p.m. ET the day before (5 p.m. Pacific) / 1:30 p.m. ET."""
    d = tip_utc.astimezone(ET).date()
    if back_to_back:
        return datetime(d.year, d.month, d.day, 13, 30, tzinfo=ET)
    p = d - timedelta(days=1)
    return datetime(p.year, p.month, p.day, 20, 0, tzinfo=ET)


def classify_flags(data_flags: list[str], coverage_now: dict, due: dict, now: datetime, team_of: dict) -> dict:
    """Frozen snapshot data flags -> codes, using what is known NOW (the snapshot itself is never changed).
    coverage_now: team_id -> latest official coverage {'submitted': 0/1} or None. due: team_id -> datetime.
    team_of: player_id -> team_id. Returns {'game': [...], 'team': {team_id: [...]}, 'uncertainty': [...]}"""
    out = {"game": [], "team": {}, "uncertainty": []}
    for f in data_flags or []:
        kind, _, arg = f.partition(":")
        if kind in ("NO_OFFICIAL_INJURY_REPORT", "INJURY_REPORT_NOT_SUBMITTED"):
            try:
                t = int(arg)
            except ValueError:
                out["game"].append("C_PARTIAL_DATA"); continue
            cov = coverage_now.get(t)
            if cov and cov.get("submitted"):
                continue          # the team's report is in now; any material change is caught by the injury check
            if due.get(t) is not None and now < due[t]:
                out["uncertainty"].append("U_INJURY_REPORT_NOT_DUE")
            else:
                out["game"].append("C_INJURY_REPORT_MISSING")
        elif kind == "UNCERTAIN_NOT_ENUMERATED":
            t = team_of.get(arg)
            if t is None:
                out["game"].append("C_SCENARIO_APPROX")
            else:
                out["team"].setdefault(t, []).append("C_SCENARIO_APPROX")
                out.setdefault("game_markets", []).append("C_SCENARIO_APPROX")
        else:
            out["game"].append("C_PARTIAL_DATA")
    return out


def game_codes(validity: dict | None, freshness: dict | None, flag_codes: list[str] | str | None, has_snapshot: bool,
               now: datetime | None = None, rosters_captured_at: str | None = None) -> list[str]:
    """Game-level DATA codes. flag_codes: classified snapshot flag codes (classify_flags()['game']); for backwards
    compatibility the raw snapshot flag string 'PARTIAL_DATA' is still accepted."""
    codes = []
    if not has_snapshot:
        return ["C_NO_PREGAME_SNAPSHOT"]
    reasons = (validity or {}).get("reasons") or []
    if any(r.startswith("OUTDATED_AGE") for r in reasons):
        codes.append("A_FORECAST_OUTDATED")
    elif any(r.startswith(("REFRESH_PENDING", "OUTDATED_WINDOW")) for r in reasons):
        # V56: a scheduled re-check not run yet is not a wrong projection. Replay Dec 14-31: 12.3% of the published time of
        # the last 90 minutes was blocked this way with forecasts 42 min old (median). New official news still blocks.
        codes.append("A_REFRESH_PENDING")
    if any(r.startswith("INJURY_AFTER_SNAPSHOT") for r in reasons):
        codes.append("A_INJURY_NOT_INCORPORATED")
    if any(r.startswith("ROSTER_UNCERTAIN") for r in reasons):
        codes.append("B_ROSTER_CONFLICT")
    if "CONDITIONAL" in reasons:
        codes.append("B_CONDITIONAL")
    fr = freshness or {}
    if fr.get("missing_games"):
        codes.append("A_STATS_INCOMPLETE")
    if now is not None:
        sc = fr.get("schedule_captured_at")
        sv = fr.get("schedule_verified_at")                   # V38: re-verified for this game against independent sources
        fresh = max((_dt(x) for x in (sc, sv) if x), default=None)
        if sc and fresh is not None and (now - fresh).total_seconds() > SCHEDULE_MAX_H * 3600:
            codes.append("A_SCHEDULE_STALE")
        if rosters_captured_at and (now - _dt(rosters_captured_at)).total_seconds() > ROSTER_MAX_D * 86400:
            codes.append("A_ROSTER_STALE")
    if flag_codes == "PARTIAL_DATA":
        codes.append("C_PARTIAL_DATA")
    elif isinstance(flag_codes, list):
        codes += flag_codes
    return sorted(set(codes))


def prop_codes(game: list[str], player: dict, market: str, invalid_status: str | None, quote: dict | None,
               own_status: str | None = None, team_codes: list[str] | None = None) -> list[str]:
    """DATA codes + market D_* codes of one prop (market codes are evaluated separately by market_state()).
    player: exported player row (minutes, p_dnp, markets, dist, rotation)."""
    codes = [c for c in game if c != "B_ROSTER_CONFLICT"]            # roster conflicts are player-specific below
    codes += team_codes or []
    if invalid_status == "ROSTER_UNCERTAIN":
        codes.append("B_ROSTER_CONFLICT")
    elif invalid_status:
        codes.append("B_PLAYER_STATUS_CHANGED")
    if (own_status or "").upper() in DOUBT:
        codes.append("B_DOUBTFUL_PARTICIPATION")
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


def prop_uncertainty(player: dict, own_status: str | None, lineup_confirmed: bool, game_unc: list[str]) -> list[str]:
    u = list(game_unc)
    if not lineup_confirmed:
        u.append("U_LINEUP_EXPECTED")
    if player.get("rotation") == "SECONDARY":
        u.append("U_LOW_MINUTES")
    if (player.get("p_dnp") or 0) >= 0.25 and (own_status or "").upper() not in DOUBT:
        u.append("U_ROTATION_RISK")
    return sorted(set(u))


def explain(codes: list[str]) -> list[str]:
    return [TXT.get(c, c) for c in codes]


def _dt(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


# V21 root-cause categories (diagnosis only; states never depend on this mapping)
ROOT_CAUSE = {
    "A_FORECAST_OUTDATED": "datos_desactualizados", "A_REFRESH_PENDING": "datos_desactualizados", "A_SCHEDULE_STALE": "datos_desactualizados", "A_ROSTER_STALE": "datos_desactualizados",
    "A_INJURY_NOT_INCORPORATED": "lesiones_sin_incorporar", "B_PLAYER_STATUS_CHANGED": "lesiones_sin_incorporar",
    "U_LINEUP_EXPECTED": "titulares_no_anunciados",
    "A_STATS_INCOMPLETE": "estadisticas_recientes_faltantes",
    "D_STALE_QUOTE": "cuotas_antiguas", "D_MIXED_CAPTURE": "cuotas_antiguas", "D_ABNORMAL_MOVE": "cuotas_antiguas",
    "B_ROSTER_CONFLICT": "problemas_de_plantilla",
    "C_PARTIAL_DATA": "errores_o_huecos_del_snapshot", "C_INCONSISTENT_MARKETS": "errores_o_huecos_del_snapshot",
    "C_NO_DISTRIBUTION": "errores_o_huecos_del_snapshot", "C_NO_PREGAME_SNAPSHOT": "errores_o_huecos_del_snapshot",
    "C_INJURY_REPORT_MISSING": "errores_o_huecos_del_snapshot", "C_SCENARIO_APPROX": "errores_o_huecos_del_snapshot",
    "B_DOUBTFUL_PARTICIPATION": "participacion_dudosa_oficial", "B_CONDITIONAL": "escenarios_sin_probabilidad",
    "U_LOW_MINUTES": "incertidumbre_minutos", "U_ROTATION_RISK": "incertidumbre_minutos", "U_INJURY_REPORT_NOT_DUE": "reporte_aun_no_vence",
}
