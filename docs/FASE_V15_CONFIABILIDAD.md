# V15 — Confiabilidad: vigencia de pronósticos, auditoría de cuotas, liquidación y evaluación prospectiva

## 1. Vigencia de cada pronóstico (export, sin tocar snapshots)
`forecast.validity.status`, en orden de prioridad:
- OUTDATED — ya corresponde una ventana posterior (6 h / 90 min / 30 min) a la del snapshot (salvo revalidación sin
  cambios), el snapshot tiene más de 24 h, o un reporte oficial posterior cambió a OUT/DOUBTFUL/QUESTIONABLE/GTD a un
  jugador que el snapshot esperaba con ≥ 12 min (ese jugador queda además invalidado individualmente).
- CONDITIONAL — publicación con escenarios condicionales (jugadores en duda).
- STALE_STATS — algún equipo jugó partidos cuyos resultados no estaban en los datos del pronóstico.
- CURRENT — actualizado y evaluable. Es el único estado que puede respaldar una oportunidad (investigación o valor).
Cualquier otro estado añade `FORECAST_NOT_CURRENT:<motivo>` a la cuota y la deja en NO BET.

## 2. Bovada
Términos de servicio (actualizados 3-ene-2024), cláusula 9.3: prohíbe incluir su contenido "in any other website" sin
consentimiento escrito; 9.9 prohíbe uso comercial sin licencia. Con la regla del dueño ("solo fuentes autorizadas"):
- recolección automática DESACTIVADA (solo se reactiva con `BOVADA_ENABLED=1` y permiso escrito);
- sus cuotas ya guardadas (cifradas) NO se publican; no se borran sin decisión del dueño;
- la auditoría `scripts/odds/audit_quotes.py` corre en cada ciclo sobre todo el historial y publica solo conteos.

## 3. Liquidación autónoma: fuentes probadas desde GitHub (sonda en cada ciclo)
| Fuente | Resultado desde GitHub | Qué permitiría |
|---|---|---|
| cdn.nba.com | 403 (Akamai) | todo — bloqueado |
| stats.nba.com | timeout | — |
| balldontlie (clave gratis) | 401 sin clave | marcadores finales → solo mercados de partido |
| SportsGameOdds | requiere pago para el dueño | — |
| ESPN | términos prohíben automatización | — |
Sin una fuente gratis y autorizada de box scores: props (PTS/REB/AST/3PM/PRA…) y minutos NO se liquidan solos;
quedan pendientes hasta un box oficial (nba.com o captura). Moneyline, spread, total y team totals podrían
liquidarse con marcadores finales de balldontlie si el dueño registra una clave gratis.

## 4. Evaluación prospectiva (`scripts/odds/prospective_ledger.py`)
Bitácora append-only (cifrada) por partido liquidado y cuota real: línea/cuota conocida al congelar el pronóstico,
línea/cuota de cierre (antes del inicio), probabilidad del modelo en la línea de decisión, EV, resultado
win/loss/push, error de proyección. Resumen público (solo agregados) en `results.json → market_ledger`: Brier, log loss
del modelo vs no-vig de decisión y de cierre (IC 95% bootstrap), calibración por deciles, ROI plano, división temporal.
Nunca usa cuotas posteriores a la congelación para la decisión. No promueve modelos.
