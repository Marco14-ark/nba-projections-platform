# V14 — Datos NBA sin la Mac: fuentes verificadas, modo degradado y resultados alternos

## Diagnóstico (verificado 2026-11-28)
- Desde 06:03 UTC, cdn.nba.com (Akamai) responde 403 "Access Denied" a GitHub Actions: calendario, box scores y
  jugada por jugada. stats.nba.com hace timeout desde antes. El PDF oficial de lesiones (ak-static.cms.nba.com) sí responde.
- Desde un navegador real los datos cargan: el bloqueo es contra clientes automatizados. No se evade.

## Fuentes evaluadas
| Fuente | Acceso desde la nube | Qué da | Decisión |
|---|---|---|---|
| cdn.nba.com | 403 | todo (box, jugada por jugada, titulares) | principal cuando responde |
| PDF oficial de lesiones | 200 | lesiones | en uso |
| SportsGameOdds (gratis, con clave) | sí | marcadores finales y estadísticas por jugador (min, PTS, REB, AST, 3PM, FGA, FGM, 3PA), cuotas | resultados alternos con validación; sin jugada por jugada ni titulares |
| balldontlie (gratis) | sí | calendario y marcadores; estadísticas por jugador desde $9.99 USD/mes | no ($0) |
| shufinskiy/nba_data (Apache-2.0) | sí | jugada por jugada por temporada | sin 2026-27; actualización ~mensual |
| ESPN | — | — | términos prohíben acceso automatizado |
| MySportsFeeds | — | plan personal por solicitud, condiciones no publicadas | no verificable |
| Sports-Reference | — | políticas no legibles (403) | no |

## Qué funciona sin la Mac
- Ciclo cada 30 min, pronósticos congelados (Champion + 6 shadows, 10,000 simulaciones), lesiones oficiales en vivo,
  publicación: SÍ (modo DEGRADED cuando nba.com bloquea).
- Liquidación de partidos terminados: SÍ con SportsGameOdds, una vez configurada la clave y SOLO después de coincidir
  exactamente con ≥ 10 box scores oficiales (`scripts/alt_results_cycle.py`). Partidos con escenarios condicionales o con
  un jugador no identificable esperan el box oficial. Cada liquidación alterna queda en `live/settlement_audit.jsonl`.
- Historial de entrada del modelo (rotaciones, titulares, uso por jugada): NO. Requiere jugada por jugada oficial;
  ninguna fuente gratis y autorizada lo ofrece. Mientras dure el bloqueo, cada pronóstico declara
  "Estadísticas incompletas" con los partidos que no conocía.

## Frescura por pronóstico
Cada partido publica `forecast.freshness`: última estadística oficial disponible, reporte de lesiones, hora del
pronóstico, hora de las cuotas, estado de datos del ciclo (FULL / BROWSER_CAPTURE / DEGRADED) y calidad
(COMPLETE / STALE_STATS / DEGRADED_INPUTS), a partir de `live/data_quality_log.jsonl` (una línea por ciclo).
