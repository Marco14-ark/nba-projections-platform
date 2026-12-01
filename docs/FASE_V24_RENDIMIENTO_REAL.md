# V24: rendimiento real, 24 al 30 de noviembre de 2026

## Fuentes y reglas

- **Qué se mide:** el último snapshot pregame del Champion en cada partido, es decir, lo que la página mostraba al inicio. Cada jugador y mercado cuenta como una sola observación.
- **Resultados:** box score oficial de la NBA del 24 al 27 de noviembre. Del 28 al 30, box de Highlightly verificado contra el oficial.
- **Cuotas:** las del ledger, en su revisión vigente, solo pregame y emparejadas con el snapshot en vigor al momento de capturarlas. Se toma una decisión por partido, jugador y mercado (la primera captura), nunca la mejor cuota.
- **Scripts:**
  - `scripts/eval/performance_report.py` publica `data/performance_report.json` (7 días, 30 días y todo) y `data/performance_nov24_30.json`;
  - `scripts/ci/actions_audit.py` publica `data/actions_audit.json`.

## Por día (Champion, publicado)

| Día | Partidos | Con resultado verificado | Error medio PTS / REB / AST | Ganador | Error total | Cuotas reales | Fallos de refresco | Ventanas perdidas 90/30/15 |
|---|---|---|---|---|---|---|---|---|
| 24 nov | 3 | 3 (oficial) | 4.21 / 1.58 / 1.25 | 2 de 3 | 24.3 | 0 | 0 | 0/0/0 |
| 25 nov | 9 | 9 (oficial) | 4.23 / 1.92 / 1.26 | 5 de 9 | 12.4 | 0 | 0 | 0/0/0 |
| 26 nov | sin partidos | — | — | — | — | — | — | — |
| 27 nov | 11 | 11 (oficial) | 3.88 / 1.83 / 1.36 | 6 de 11 | 18.1 | 0 | 0 | 0/0/0 |
| 28 nov | 5 | 5 (Highlightly) | 4.37 / 1.83 / 1.26 | 3 de 5 | 11.9 | 0 | 0 | 0/0/0 |
| 29 nov | 10 | 10 (Highlightly) | 4.45 / 1.80 / 1.35 | 4 de 10 | 12.5 | 4 | 40 | 8/10/10 |
| 30 nov | 7 | 2 hasta ahora | 4.62 / 1.97 / 1.88 | 2 de 2 | 8.6 | 7 | 11 | 0/0/2 |

## Calidad de las predicciones

### Player Props (848 jugadores-mercado, 40 partidos)

| Mercado | Error medio (IC 95%) | Sesgo | Cobertura 50% | Cobertura 80% |
|---|---|---|---|---|
| PTS | 4.22 (3.95–4.52) | −0.08 | 56% | 84% |
| REB | 1.83 | −0.26 | 64% | 85% |
| AST | 1.34 | −0.10 | 70% | 89% |
| 3PM | 0.84 | 0.00 | 78% | 94% |
| PRA | 5.52 | −0.44 | 53% | 82% |

- **Titulares contra suplentes:** el error medio de PTS es 5.14 en titulares proyectados y 3.42 en suplentes.
- **Composición del error de PTS (promedio absoluto):** minutos 2.0, oportunidad (tiros por minuto) 2.6, eficiencia (puntos por tiro) 2.8.

### Game Markets (40 partidos)

- **Ganador:** 55% de aciertos.
- **Margen:** error medio de 10.7.
- **Total:** error medio de 14.6, con **sesgo de +9.8 puntos** (el modelo proyecta totales demasiado altos). En el historial completo el sesgo es +4.1 en 101 partidos.
- **Cobertura del total:** 50% en el intervalo de 50% y 80% en el de 80%.
- **Ritmo contra eficiencia:** no se puede separar, porque los snapshots no guardan posesiones proyectadas.

### Over/Under contra las casas

- **Muestra:** 366 decisiones independientes de props, de solo 4 partidos con props liquidadas.
- **Resultados:** 183 ganadas, 176 perdidas y 7 anuladas. Acierto de 51.0%.
- **ROI hipotético:** −5.0% (−17.9 unidades).
- **Brier:** el del modelo (0.264) es peor que el no-vig de la casa (0.248).
- **Por probabilidad elegida:**

  | Rango | Acierto | ROI |
  |---|---|---|
  | 60–65% | 59% | +7% |
  | 70% o más | 43% | −26% |

  Las selecciones con probabilidad de 70% o más aciertan menos, así que el modelo está sobreconfiado en los extremos.
- **Conclusión:** la muestra es insuficiente y no hay evidencia de ventaja.

## Titulares

- **Champion:** 95.5% en 224 quintetos. Solo con proyección, 85.5% en 62.
- **Por semana:** W46 88.2%, W47 97.1%, W48 97.1%. Con solo proyección: 83.6%, 85.6% y 88.9%.
- **Highlightly `/lineups`:** después del partido, 40 de 40 quintetos idénticos al oficial. Todavía no hay capturas antes del inicio: las primeras son de esta noche.
- **V11 y V12:** empezaron el 1 de diciembre; todavía no tienen partidos terminados.
- **V10:** 12 partidos, con error de minutos de 4.39 contra 4.94 del Champion, pero más error en PTS (4.52 contra 4.48). La muestra es insuficiente.

## Confiabilidad

- **Ciclos programados (23 al 30 de noviembre):** de 432 previstos, GitHub inició 156 (36%). Hubo 170 ciclos enviados por el temporizador y el watchdog.
- **Ejecuciones:** 5 fallidas y 320 exitosas.
- **Incidente del 29 de noviembre:** todas las ejecuciones aparecían como exitosas mientras el Champion no podía refrescar (51 refrescos fallidos). Hubo 10 partidos con lesiones sin incorporar al inicio y ventanas perdidas de 90/30/15 min: 8/10/12.
- **Cobertura:** 45 de 45 partidos tuvieron predicción antes del inicio (100%). Solo 11 de 45 (24%) tuvieron cuotas reales antes del inicio: el registro de cuotas empezó el 28 de noviembre.

## Ledger bajo protección

- **Protección:** activa desde 2026-12-01 04:30Z. La última escritura fue a las 04:02Z, antes de la protección.
- **Estado de la verificación:** PENDING. El paso `ledger_save` ahora verifica en cada ciclo que el remoto apunte al commit, que el archivo se descifre, que las filas sean idénticas y que no haya duplicados (`data/live/ledger_checks.jsonl`). El monitor de salud alerta si falla.

## Challenger de totales `STACK_V13_TOTALS` (solo shadow)

- **Diagnóstico (101 partidos con box oficial):** la suma de los PTS proyectados de los jugadores coincide exactamente con el total del equipo, así que el sesgo no viene de las props. Viene del nivel general de anotación:

  | Periodo | Partidos | Total proyectado | Total real | Puntos reales por posesión | Posesiones |
  |---|---|---|---|---|---|
  | 13–20 nov | 46 | 228.5 | 228.6 | 1.144 | 100.0 |
  | 20–24 nov | 32 | 227.8 | 223.7 | 1.130 | 98.8 |
  | 24–27 nov | 23 | 227.0 | 214.4 | 1.091 | 98.3 |

  La anotación real bajó y el modelo se quedó atrás: su ajuste de entorno usa toda la temporada, encogido con un peso de 60 partidos.
- **Cambio:** el entorno de anotación se mide con los **últimos 50 partidos de la liga**, encogido con un peso de 10 partidos (`RatesConfig(env_recent_games=50, k_env_games=10)`). Las fórmulas son las mismas.
- **Backtest:** con el mismo pronóstico publicado, ajustado por el cambio de entorno y usando solo fechas previas:

  | | Champion | Challenger |
  |---|---|---|
  | Error medio del total | 16.27 | 16.02 |
  | Sesgo | +4.13 | +3.95 |
  | Sesgo desde el 20 nov | +7.7 | +6.3 |
  | Sesgo del 13 al 20 nov | −0.1 | +1.2 |

  Antes del 20 de noviembre empeora un poco el sesgo.
- **Elección de la variante:** las variantes más reactivas bajan algo más el sesgo reciente, pero se eligió una intermedia para no sobreajustar a 101 partidos.
- **Conclusión:** la mejora es modesta y **no elimina el sesgo**. La evaluación prospectiva, comparada contra el Champion en los mismos partidos (sección `stack_comparison.game_total` del reporte), decide.
- **Otros shadows:** ninguno de los existentes corrige el sesgo. V3 a V9 tienen el mismo error del total que el Champion, ±0.3.
- **Champion:** su configuración de tasas tiene la misma huella (`9de0a484995c0a49`) y su simulación da el mismo resultado byte a byte.
