# V20: datos completos y props VALID reales

## 1. Diagnóstico (estado publicado el 2026-11-29 a las 06:58 UTC)

| Código | Props | Tipo de problema | Qué se hizo |
|---|---|---|---|
| A_DEGRADED_INPUTS | 7,513 | Validación demasiado general: marcaba todo el modo degradado | Se reemplazó por tres controles concretos: partidos faltantes del equipo, calendario guardado con más de 72 h y plantillas con más de 7 días. Los titulares no confirmados pasan a ser incertidumbre. |
| C_PARTIAL_DATA | 6,446 | Información disponible pero no procesada (el 95 % era "reporte de lesiones ausente" antes de que venciera el plazo de la liga) | Cada flag del snapshot congelado se juzga con lo que se sabe ahora: el reporte llegó después (resuelto), aún no vence (incertidumbre) o venció y falta (CAUTION). |
| B_LOW_MINUTES | 4,554 | Incertidumbre, no defecto | Pasa a `U_LOW_MINUTES` y se sigue mostrando |
| B_DOUBTFUL_PARTICIPATION | 3,377 | Mezclaba la designación oficial de duda con el riesgo normal de rotación | CAUTION solo con designación oficial (questionable/doubtful/GTD); el riesgo de rotación pasa a `U_ROTATION_RISK` |
| A_FORECAST_OUTDATED | 2,728 | Frescura: snapshots INITIAL de 28 h que nadie volvía a revisar | Nueva ventana RECHECK cada 12 h: recalcula los hashes de insumos. Si nada cambió, la revisión revalida el snapshot; si algo cambió, congela un snapshot nuevo. Los anteriores no se borran. |
| B_CONDITIONAL | 1,870 | Real: escenarios sin probabilidad justificada | Se mantiene como CAUTION |
| A_STATS_INCOMPLETE | 1,859 | Real: faltan box scores de partidos jugados | Se mantiene, y ahora se mide hasta este momento y no hasta la hora del snapshot (es más estricto) |
| D_STALE_QUOTE / D_MIXED_CAPTURE | 50 | Pertenece al eje de mercado | Pasa al eje MARKET (STALE) y ya no contamina el estado de los datos |

## 2. Tres ejes independientes

- **DATA**: VALID, CAUTION o BLOCKED. Mide si la proyección pregame es operativamente íntegra para su momento. No indica valor de apuesta.
- **MARKET**: VALID, STALE o NO_MARKET_DATA.
  - VALID: par Over/Under de la misma casa, verificado y con menos de 90 minutos.
  - STALE: la línea es real pero antigua o se capturó en momentos distintos. Nunca se muestra como vigente.
- **MODEL**:
  - VALIDATED solo si el mercado cumple todo esto con cuotas reales liquidadas:
    - Al menos 300 decisiones en 30 o más partidos.
    - ECE de hasta 0.03, con un IC95 superior de hasta 0.05.
    - Log loss que no sea peor que la probabilidad no-vig (IC95 superior de la diferencia de hasta 0.005).
  - Si no hay suficiente muestra: INSUFFICIENT_DATA. Si hay muestra pero no cumple: NOT_VALIDATED.
  - Nunca se valida un mercado contando apuestas ganadas.
- **Incertidumbre (U_*)**: titulares esperados, pocos minutos, riesgo de rotación y reporte de lesiones que aún no vence. Se conserva y se muestra, pero no cambia el estado de DATA.

## 3. Resultados autónomos (sin Mac ni Claude)

`scripts/results_cycle.py` corre en GitHub Actions dentro de nba-cycle.

| Proveedor | Plan | Términos revisados |
|---|---|---|
| Highlightly NBA API (principal) | Basic $0, 100 solicitudes/día, sin tarjeta. Ofrece box score por jugador y alineaciones. | Sección 6.1: permite guardar y mostrar los datos en tu propio sitio. Prohíbe entregarlos a terceros como dataset, feed o archivo, o hacer de espejo. |
| DunkAPI (respaldo y verificación cruzada) | Free $0, 500 créditos/mes, sin tarjeta. Box score con titular y DNP explícitos. | Sección 7.3: mostrar los datos en tu sitio está permitido. Prohíbe redistribuirlos como feed, archivo o API, y prohíbe el scraping. |

Descartados:
- balldontlie: el plan gratis no incluye estadísticas por partido.
- SportsGameOdds: cobra.
- ESPN, Sports-Reference, Kalshi y Polymarket: sus términos lo impiden.
- cdn.nba.com y stats.nba.com: bloquean a GitHub, y no se evade el bloqueo.

Controles del ciclo:
1. **Presupuesto**: Highlightly hasta 90 solicitudes por día UTC; DunkAPI hasta 450 créditos por mes. Cada partido pendiente se reintenta como máximo cada 2 h.
2. **Verificación**: antes de liquidar, cada proveedor se compara contra box scores oficiales que ya tenemos, en al menos 10 partidos.
   - Se compara el marcador exacto; puntos, rebotes, asistencias, triples, FGM, FGA y 3PA exactos; y minutos con tolerancia de 1.
   - El proveedor queda VERIFIED si al menos el 95 % de los partidos coincide exactamente.
3. **Aceptación por partido**: el partido debe ser final.
   - Debe identificarse por personId a todo jugador con minutos.
   - Los minutos de cada equipo deben sumar 240 + 25 por cada tiempo extra.
   - El marcador debe coincidir con el del partido.
   - Si los dos proveedores tienen el partido, deben coincidir exactamente.
4. **Sin duplicados**: `alt_boxes` tiene una fila por partido, es append-only (con triggers) y cada liquidación se registra una vez por partido y base de datos.
5. **Liquidación**: se liquida el Champion, los siete shadows y el challenger STACK_V10_MINUTES, además de las cuotas pregame (`pregame_settled.db`), la auditoría de props y el historial de resultados.
   - Las publicaciones CONDITIONAL no se liquidan con estos proveedores, porque hace falta la lista oficial de inactivos.
6. **Almacenamiento**: los datos de los proveedores solo viven en `data/odds/alt_results.db`, que va cifrado con ODDS_STATE_KEY en la rama `state`. La web publica únicamente resultados derivados.

## 4. Lo que sigue faltando

- **Play-by-play oficial**: el modelo construye sus insumos con stints, posesiones en cancha y zonas de tiro, que salen del PBP oficial. Ninguna fuente gratuita y autorizada lo entrega desde la nube.
  - Por eso los box scores alternos liquidan resultados, pero no alimentan el historial del modelo, para no mezclar insumos incompletos. Mientras siga el bloqueo, cada equipo que juegue sumará `A_STATS_INCOMPLETE` (CAUTION) hasta que vuelva el PBP oficial. La captura desde el navegador de tu Mac sigue disponible como plan B opcional.
- **Titulares oficiales**: el box pregame de cdn.nba.com está bloqueado. Las alineaciones de Highlightly no traen una marca de "confirmado", así que no se presentan como confirmadas.
- **Inactivos oficiales**: los proveedores no publican la lista de inactivos, así que los escenarios CONDITIONAL esperan el box oficial.
- **Activación**: los proveedores necesitan que tú crees la clave gratuita y la guardes en GitHub Secrets como `HIGHLIGHTLY_API_KEY` y, opcionalmente, `DUNKAPI_KEY`. Sin clave, el ciclo informa NO_KEY y no descarga nada.

## 5. Decisión del 2026-11-29: marcadores de The Odds API

- **Highlightly**: la clave dio HTTP 401 y el usuario no quiere planes con créditos ni cuentas nuevas. El secreto se eliminó y el código queda inactivo (NO_KEY).
- **Marcadores**: se usa `/v4/sports/basketball_nba/scores` con la clave existente `ODDS_API_KEY`, desde `scripts/odds/scores_cycle.py`.
  - Cada llamada cuesta 2 créditos y trae los últimos 3 días.
  - Solo se llama si hay partidos pendientes, si ya terminaron todos los de esa noche (3.5 h después del último inicio) y si pasaron al menos 12 h desde la llamada anterior.
  - Consumo esperado: unos 60 créditos al mes de los 500 gratuitos.
- **Verificación**: cada marcador se compara con el box score oficial cuando existe. Un solo desacuerdo desactiva la fuente.
  - Solo se aceptan eventos `completed` que coincidan con un único partido programado.
  - La tabla `final_scores` es append-only y tiene una fila por partido.
- **Qué liquida**: los Game Markets de las cuotas pregame (moneyline, spread, total y team totals). En la web, el partido aparece como FINAL con su marcador.
- **Qué no liquida**:
  - Player props y minutos, porque estos marcadores no traen estadísticas por jugador.
  - La liquidación de distribuciones del Champion y los shadows, que se deja intacta para que el box oficial pueda liquidar todos los componentes después.
