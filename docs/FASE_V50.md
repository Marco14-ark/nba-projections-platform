# V50 — precisión (2026-12-10)

## Diagnóstico Over/Under (prospectivo, snapshots congelados, líneas reales mostradas)
| | V14 (688 líneas, 36 partidos) | Champion (mismas líneas) |
|---|---|---|
| Pendiente de (real − línea) sobre (media del modelo − línea) | 0.29 | 0.13 |
| Correlación | 0.08 | 0.04 |
| Lado correcto | 52.9% | 52.0% |
| PIT sd (uniforme = 0.289) | 0.301 | 0.302 |
| Cobertura del intervalo 80% | 0.804 | 0.801 |
| Log loss (la casa: 0.689) | 0.699 | 0.703 |

**El ancho está bien.** El error es de **ubicación**: cuando el modelo se aparta de la línea, casi siempre es ruido. Ensanchar no lo arregla (WIDEN −0.003). Lo que arregla son mejores medias; la calibración sobre resultados (PLATT) sigue prerregistrada.

## Causa en las medias: priors hacia la media de la liga
Cada tasa de jugador se encogía hacia la media de la liga, que está dominada por los titulares. Con pocas posesiones, el suplente heredaba uso y tiro de titular: PTS por posesión de los jugadores con menos de 15 min/partido salía en +10.1% (dadas sus posesiones reales).

`RatesConfig.role_prior` (apagado por defecto; huellas de Champion y V14 sin cambio) encoge hacia la media de la franja de minutos.

Backtest walk-forward (solo tasas, oportunidad real; 2026-11-01..12-08; 254 partidos; 5,545 jugador-partido):

| Mercado | MAE V14+rol − V14 | IC 95% |
|---|---|---|
| PTS | −0.0088 | [−0.0163, −0.0010] |
| FGA | −0.0038 | [−0.0063, −0.0013] |
| FTA | −0.0059 | [−0.0083, −0.0036] |
| AST | −0.0090 | [−0.0126, −0.0056] |
| 3PA | +0.0015 | [+0.0004, +0.0026] |
| REB | +0.0001 | n.s. |

Sesgo de PTS por jugador-partido: +0.268 → +0.198 (≈ −1.5 pts de total por partido). Suplentes: +10.1% → +2.5%.

**STACK_V18_ROLE** (shadow) = V14 + role_prior. Prerregistro (`scripts/eval/v18_compare.py`):
- 30 partidos o más.
- PTS y PRA: CI superior < 0 frente a V14.
- FGA, FTA, 3PA, REB, AST y MIN: CI superior ≤ +0.02.
- Total: CI superior ≤ +0.25.

## Shadows existentes frente al Champion (mismos snapshots)
Ninguno mejora el log loss de las líneas de forma significativa. V14 sigue siendo el mejor en PTS (−0.083 [−0.133, −0.034]) y PRA (−0.098) en 39 partidos.
