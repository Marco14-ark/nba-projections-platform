# V25: validación prospectiva y control de rendimiento

## Qué se mide (`nba_platform/results/prospective_eval.py` → `performance_report.json → prospective_challengers`)

- **Periodo:** solo partidos que empezaron **después** del primer snapshot de cada challenger. Los backtests de desarrollo (V23 titulares, V24 totales) se reportan aparte y nunca se mezclan.
- **Pronóstico usado:** cada modelo se evalúa con su propio último snapshot pregame y su escenario publicado.
- **Comparación:** por parejas con el Champion, en las mismas observaciones. Ningún challenger necesita compartir partidos con otro.
- **Evidencia:** se calcula la diferencia de error (challenger − Champion) con un intervalo bootstrap del 95% por partido. Los estados posibles son: sin partidos, muestra insuficiente (menos de 30 partidos), mejora, empeora y sin diferencia clara. Nada se promueve automáticamente.

## Resultado al 1 de diciembre de 2026, 05:47Z

| Challenger | Desde | Partidos nuevos | Hallazgo |
|---|---|---|---|
| V10 minutos | 29 nov | 12 | Error de minutos 4.39 contra 4.94 del Champion (Δ −0.55, IC [−0.82, −0.31]). Titulares 92.7% contra 87.3% en 22 quintetos. PTS +0.04 (IC [−0.06, 0.16]), REB −0.02, AST −0.01. Total −0.18 (IC [−0.70, 0.24]). Muestra insuficiente: faltan 18 partidos. |
| V11 titulares | 1 dic 04:01Z | 0 | Faltan 30 partidos. |
| V12 alineaciones reportadas | 1 dic 03:55Z | 0 | Faltan 30 partidos. |
| V13 totales | 1 dic 05:21Z | 0 | Faltan 30 partidos. |

## Ritmo contra eficiencia

- **Lo que se guarda:** desde el 1 de diciembre, cada snapshot nuevo incluye `sim_meta.pace_eff`: posesiones proyectadas y su desviación, puntos por posesión de cada equipo y su desviación, total proyectado, ritmo esperado y factores de entorno. No se reconstruye nada histórico.
- **Posesiones reales:** se usa el PBP oficial cuando existe. Si no, se estiman con FGA + 0.44·FTA − OREB + TOV, un estimador validado contra el PBP oficial en 281 partidos (error medio 1.29 posesiones, sesgo +0.26).
- **Nuevos campos de Highlightly:** el box ahora guarda FTA, FTM, TOV, OREB y DREB, sin imputar nada. La versión del parser no cambia porque estos campos no entran en la verificación.
- **Partidos con desglose:** 0 por ahora; empiezan con los partidos de esta noche.

## Over/Under con probabilidad alta (últimos 7 días, props)

| Rango | Decisiones | Partidos | Probabilidad modelo | Acierto real | No-vig casa | Brier modelo / no-vig | ROI |
|---|---|---|---|---|---|---|---|
| ≥65% | 85 | 4 | 71.8% | 47.1% | 53.7% | 0.320 / 0.246 | −18.8% |
| ≥70% | 49 | 4 | 75.1% | 42.9% | 53.6% | 0.357 / 0.246 | −26.4% |

- **Lectura:** en estos rangos el modelo está mal calibrado (se confía de más) y la casa calibra mejor. Pero son solo 4 partidos, así que no se ajustó ninguna probabilidad.

## Cuota de Highlightly

- **Problema:** el ciclo de alineaciones ya había usado sus 40 consultas del día, y eso habría bloqueado las capturas pregame de esta noche.
- **Corrección:**
  - una sola cuota compartida de 95 consultas al día entre resultados y alineaciones;
  - cuota reservada para las capturas pregame que faltan en el día;
  - IDs de partido en caché, así que cada captura cuesta una consulta;
  - unas tres capturas por partido.
