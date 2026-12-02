# V40: calidad de datos y validación prospectiva

Estado al 2 dic 2026, 19:10 UTC (ciclo real `46946098484`). No se modificó el Champion, V14, V15 ni los snapshots, y nada se promovió.

## 1. Resultados prospectivos (solo partidos desde el 1 dic)

**Muestra:** 5 partidos y 97 actuaciones. Cada modelo usa su snapshot congelado antes del inicio. Los intervalos son bootstrap agrupado por partido. Con menos de 30 partidos, todo queda PENDING.

**MAE y sesgo, todos los jugadores:**

| Mercado | Champion MAE / sesgo | V14 | V15 | V15 − Champion (Δ\|error\|, IC 95%) |
|---|---|---|---|---|
| PTS | 4.30 / −0.21 | 4.26 / −0.19 | 4.29 / −0.23 | −0.008 [−0.073, +0.032] |
| Minutos | 3.54 / −1.46 | 3.58 | 3.58 | +0.044 [−0.017, +0.147] |
| FGA | 2.57 / −0.43 | 2.55 | 2.59 | +0.017 [+0.011, +0.023] |
| 3PA | 1.38 / +0.03 | 1.35 | 1.39 | +0.006 [−0.001, +0.014] |
| REB | 1.71 | 1.70 | 1.70 | −0.005 |
| AST | 1.49 | 1.49 | 1.48 | −0.002 |
| 3PM | 0.92 | 0.91 | 0.92 | −0.002 |
| PRA | 5.41 | 5.37 | 5.38 | −0.029 |

**Por grupo (PTS):**

| Grupo | n | Champion | V14 | V15 | Lectura |
|---|---|---|---|---|---|
| Top 30 por volumen | 6 | 6.09 (sesgo −1.54) | 5.84 (−0.65) | 5.93 (−1.36) | Los dos reducen la subestimación. 3PA de V15: −0.057 [−0.109, −0.024]; de V14: −0.197 [−0.315, −0.001]. Son solo 6 casos. |
| CORE (rol pregame) | 41 | 5.19 | 5.19 | 5.25 | Sin diferencia. |
| ROTATION | 34 | 4.18 | 4.06 | 4.14 | V14 y V15 levemente mejor; IC con 0. |
| FRINGE | 22 | 2.82 | 2.83 | 2.75 | V15 −0.067 [−0.148, −0.026]. Sus minutos tienen sesgo de −4.1 en los tres modelos. |
| Equipo con baja importante | 67 (4 partidos) | 4.18 | 4.14 | 4.16 | Sin IC (menos de 5 partidos). |

- **Calibración:** cobertura del intervalo del 80% en PTS: Champion 0.80, V14 0.84, V15 0.81.
- **Líneas reales** (73 props liquidadas): Brier Champion 0.2446, V14 0.2422, V15 0.2453.
- **Mejora demostrada frente al Champion:** ninguna. Faltan 25 partidos para la primera revisión.

## 2. Causas del error (descomposición de PTS, mismos 97 casos)

Proyecciones contrafactuales del Champion:

| Paso | MAE de PTS |
|---|---|
| Proyección real | 4.30 |
| Con los minutos reales | 3.93 (ganancia 0.37, IC [−0.26, +1.02]) |
| Además con el volumen real (FGA + 0.44·FTA) | 2.82 (ganancia 1.11, IC [+0.72, +1.59]) |
| Lo que queda: eficiencia y azar | 2.82 |

- **Errores de 6 puntos o más (23):** eficiencia en 14, volumen de tiro en 7 y minutos en 2.
- **El componente corregible más grande es el volumen de tiro por minuto (reparto de uso).** El top 30 tiene sesgo de −4.1 FGA, y V14, que ataca exactamente eso, lo reduce a −3.4.
- **Los minutos importan menos en promedio,** salvo los suplentes de poca rotación (sesgo de −4.1 minutos en los tres modelos).
- **La eficiencia domina los errores grandes,** pero es sobre todo azar (por ejemplo, el 0 de 5 en triples de Dosunmu). No se ajusta.

Estas ganancias son cotas teóricas: muestran dónde está el error, no cuánto se puede recuperar. No se ajustó nada para explicar partidos ya terminados.

## 3. Calendario autónomo

- **Verificación** (V38): en cada ciclo, contra la lista gratuita de eventos de The Odds API, más Highlightly cuando le sobra cupo.
- **Hoy:** 13 partidos verificados y 3 sin listar (WAS@MIA, CLE@CHI y UTA@POR, el 3 dic). Esos 3 conservan el aviso.
- **Partidos nuevos:** se detectan como «sin programar» si una fuente lista un partido NBA que no está guardado. Hoy: 0. No se les puede asignar un identificador oficial, así que no se pronostican y se publican en `data/schedule_check.json`.
- **Qué falta para descubrir y modelar partidos nuevos de forma autónoma:** una fuente con el identificador oficial (`gameId`). Solo lo da nba.com, que responde 403 a GitHub Actions. Highlightly y The Odds API usan identificadores propios.

## 4. Capas de datos (por partido, en `freshness.data_layers`)

| Capa | Contenido | Hasta |
|---|---|---|
| Oficial verificada | Jugada por jugada y box oficial | 28 nov (`cdn.nba.com` responde 403) |
| Alternativa verificada | Box de Highlightly cotejado con el oficial: minutos, PTS, REB, AST, FGA, FGM, 3PA, 3PM, FTA, FTM, pérdidas | 1–2 dic |
| Estimada | Tasas de uso y tiro desde esos boxes. Solo en V15; el Champion no las usa | — |
| Faltante | Zonas de tiro, posesiones en cancha por jugador, y los minutos de 2 partidos (UTA@GSW por Cam Thomas, y uno de PHI) | — |

«Estadísticas incompletas» se mantiene en los 17 partidos. Ahora muestra su impacto medido: con los datos recuperados, los puntos cambian en promedio 0.29 y como máximo 5.35.

## 5. Líneas (V37), reporte diario `data/lines_report.json`

| Día (ET) | Partidos | Con PTS | Con mercados de partido | Jugadores | Anticipación de la 1.ª línea | Emparejamiento | Créditos |
|---|---|---|---|---|---|---|---|
| 29 nov | 10 | 5 | 9 | PTS 72 y todos los mercados | 1.3–1.5 h | 100% | 107 |
| 30 nov | 7 | 7 | 6 | PTS 94, REB 90 | 0.3–1.8 h | 100% | 92 |
| 1 dic | 8 | 6 | 6 | PTS 86 | 0.3–2.5 h | 100% | 14 |
| **2 dic (V37)** | **11** | **11** | **11** | **PTS 132, REB 55** | **7.0–10.5 h** | **100%** | **21** |

Quedan 449 créditos según el contador del proveedor. Nada del modelo se acerca a las casas: las líneas no entran en las proyecciones.

## 6. Pendientes y siguiente experimento

- **Pendientes:**
  - 25 partidos prospectivos para la primera revisión.
  - La jugada por jugada oficial sigue bloqueada.
  - El partido 0022600326 (Cam Thomas) sigue sin box.
  - 3 partidos del 3 dic aún no están en ninguna fuente de verificación.
  - En los partidos con escenarios condicionales no hay P(Over/Under).
- **Siguiente experimento recomendado** (aislado y registrado antes de ver resultados): **reparto de volumen de tiro**.
  - Hipótesis: el error corregible más grande es FGA y FTA por minuto en los jugadores de mayor uso. V14 ya apunta ahí.
  - Métrica principal: Δ\|error\| pareado de PTS y FGA en el top 30 y en todos los jugadores, contra el Champion, sin empeorar minutos ni totales.
  - Muestra: 30 partidos prospectivos.
  - Además, vigilar el sesgo de minutos de los suplentes de poca rotación (−4.1). Hoy no hay evidencia suficiente para un cambio, así que no se crea un modelo nuevo.
