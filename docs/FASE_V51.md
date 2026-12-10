# V51 — V18, V18-B y V14 en simulación Monte Carlo completa (2026-12-10)

## Qué se mide
`scripts/research/v51_full_mc.py` (workflow `v51-backtest`, GitHub Actions). Walk-forward con el modelo completo:
- Minutos, titulares esperados, posesiones, uso y oportunidades **simulados** antes del partido. Se ajustan solo con partidos anteriores a cada fecha.
- Ancla de rating de producción.
- 10,000 simulaciones por partido y variante, con las mismas semillas para las tres.
- Disponibilidad: la lista oficial de inactivos (se publica antes del salto).
- Nada del box del partido entra en la proyección.
- Las líneas reales solo se usan para puntuar.

Variantes:
- **V14**: k_use 50, hl_use 20.
- **V18**: V14 + prior por rol en todas las tasas.
- **V18-B**: V18, pero la proporción de triples (p3) conserva el prior de la liga.

## Separación (fijada antes de ver resultados)
| Periodo | Partidos | Uso |
|---|---|---|
| EXPLORATORIO 2026-11-01..12-08 | 254 | Selección. Son los mismos partidos con los que V50 diseñó el prior por rol: **no es validación independiente**. |
| HOLDOUT 2025-26 (5 ene..30 mar, 1 de cada 3 fechas) | 209 | Confirmación. Nunca se usó para diseñar V18 ni V18-B. |
| PROSPECTIVO (snapshots congelados) | 0 de 30 | Única evidencia válida para promover. |

## Resultado (MAE por jugador-partido; diferencia frente a V14 con IC 95% por partido)
| Mercado | V18 explor. | V18-B explor. | V18 holdout | V18-B holdout |
|---|---|---|---|---|
| PTS | −0.029 [−0.036, −0.022] | −0.029 [−0.036, −0.022] | −0.017 [−0.026, −0.007] | −0.017 [−0.027, −0.008] |
| PRA | −0.033 [−0.043, −0.023] | −0.032 [−0.041, −0.022] | −0.022 [−0.034, −0.008] | −0.022 [−0.034, −0.009] |
| FGA | −0.009 | −0.009 | −0.003 (n.s.) | −0.003 (n.s.) |
| FTA | −0.007 | −0.007 | −0.011 | −0.011 |
| AST | −0.009 | −0.009 | −0.007 | −0.007 |
| 3PA | **+0.003 [+0.001, +0.004]** | **−0.004 [−0.005, −0.003]** | **+0.004 [+0.003, +0.006]** | −0.001 (n.s.) |
| REB | +0.002 | +0.002 | +0.003 | +0.003 |
| MIN | 0.000 | 0.000 | +0.001 (n.s.) | +0.002 (n.s.) |
| Total | −0.15 [−0.28, −0.02] | −0.15 [−0.28, −0.02] | −0.02 (n.s.) | −0.02 (n.s.) |

**Sesgo del total:**
- Exploratorio: V14 +3.6, V18 +2.7, V18-B +2.7.
- Holdout: V14 +2.4, V18 +1.3, V18-B +1.3.

**Puntos de suplentes (<15 min), predicho/real:**
- Exploratorio: V14 1.099, V18 1.024, V18-B 1.024.
- Holdout: V14 1.081, V18 1.006, V18-B 1.007.

**Over/Under.** Las mejoras de log loss sobre pseudo-líneas son pequeñas (PTS −0.002). Sobre líneas reales solo hay 546 líneas de PTS en 45 partidos, y la diferencia no es significativa. Contra la casa, el modelo sigue perdiendo en PTS (0.707 frente a 0.694). El total contra la línea real es mejor que la casa (0.672 frente a 0.693), pero solo con 45 partidos.

**Coherencia en las tres variantes y los dos periodos:**
- Contabilidad 100%: puntos de equipo = suma de jugadores, minutos = 240 + OT.
- 0 jugadores inactivos con minutos.
- Minutos de todos los disponibles idénticos.
- Correlaciones sin cambio material: anotación del equipo con su máximo anotador 0.29–0.31, PTS con AST 0.18.

## Decisión
- La regla de selección prerregistrada de V18-B se cumple en el exploratorio (POTENTIAL).
- El holdout confirma la dirección: arregla el 3PA y conserva la mejora de PTS y PRA.
- Se registra **STACK_V18B_ROLE** como shadow independiente, con snapshots pregame en la ruta urgente y prerregistro propio (`scripts/eval/v18b_compare.py`). Usa los mismos criterios que V18 frente a V14 y cuenta solo partidos posteriores a su primer snapshot.
- El prerregistro de V18 no cambia.
- V14 sigue como modelo principal. El Champion no cambia (huella 9de0a484995c0a49).
- Pendiente: REB empeora ≈ +0.002–0.003 en ambas variantes. Está dentro del margen de +0.02, pero es la siguiente variante a probar (prior de liga también para rebote).
