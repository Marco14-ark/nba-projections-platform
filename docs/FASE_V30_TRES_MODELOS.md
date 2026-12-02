# V30: Champion vs V14 vs V15 con resultados reales

Estado al 2 dic 2026, 05:00 UTC. Los modelos, las probabilidades y los snapshots históricos no cambiaron. Nada se promueve automáticamente.

## Cómo se compara

| Periodo | Qué es | Dónde |
|---|---|---|
| **Backtest histórico** | Walk-forward 2025-26 y noviembre 2026 (V29) | `docs/FASE_V29_SESGO_UNDER.md` |
| **Desarrollo de V14/V15** | V14: 395 partidos no usados para elegir la corrección. V15: estudio V28, 193 partidos de noviembre | Mismo documento. Se muestra aparte y nunca se mezcla |
| **Prospectivo (fuera de muestra)** | Partidos desde el **1 dic 2026**. Ninguno se usó para ajustar V14 ni V15 | `nba_platform/results/three_way.py` |

**Reglas del prospectivo:**
- **Mismas preguntas para los tres:** se compara solo cada (partido, jugador, mercado) que los tres modelos proyectaron y que el box final liquida. Cada modelo usa su último snapshot congelado antes del inicio. Un snapshot creado después del inicio, o un partido sin alguno de los tres modelos, queda fuera.
- **Líneas reales:**
  - Se toma la última evaluación antes del inicio de cada línea con los dos lados cotizados.
  - La línea es la que muestra la página: la de precios más equilibrados por jugador y mercado.
  - El Champion usa exactamente el snapshot que usó la página. Cada shadow usa el suyo de la misma corrida y la misma ventana pregame.
  - La cadena es la misma que la de la página: conteos Monte Carlo exactos → P(over/under/push) → BETA_MKT una sola vez, solo en líneas .5.
- **Principales anotadores:** ranking por (FGA + 0.44·FTA) por partido en la temporada, solo con partidos anteriores a la fecha. T1 = top 30. Nunca se elige por puntos ya anotados.
- **Incertidumbre:** diferencias pareadas por partido con bootstrap agrupado por partido (IC 95%). Con menos de 30 partidos comunes, todo aparece como **PENDING**.
- **Dónde se publica:**
  - La comparación se recalcula en cada ciclo (`performance_report.json` → Results › Advanced Analysis), solo con agregados.
  - El detalle por jugador, con líneas, va al workflow privado `research-audit` (opción `three_way`, 14 días).

## 1. Recuperación de FTA

- **16 de 17 partidos recuperados:** 10 a las 00:10 UTC y 6 a las 00:23 UTC del 2 dic.
- Solo se guardaron campos que faltaban, y solo cuando todos los campos verificados coincidían.
- **El 0022600300 no se recuperó.** Al volver a consultarlo, Highlightly reporta otro total de rebotes para un jugador (P1628983) que el box ya verificado. La regla lo rechazó sin sobrescribir nada.
  - Se reintenta solo cada 20 h. Si la fuente mantiene la diferencia, el partido sigue fuera de las tasas de los tres modelos, igual que antes.
- **Corrección del contador:** el backfill reportaba "0 pendientes" porque no contaba los partidos en espera de reintento. Ahora los muestra con su motivo (`waiting_retry`).
- **V15 sí incorpora lo recuperado:** desde la fecha de pronóstico del 1 dic estima 21 de los 22 partidos verificados (todos menos el 0022600300). Sus snapshots finales del 1 dic (02:40 UTC) se generaron después de la recuperación.
- **Corrección de la huella de V15:** la huella de sus tasas no incluía qué partidos estima. Si entraban FTA nuevos sin otro cambio, el ciclo podía marcar "sin cambios" y no volver a pronosticar.
  - Ahora la incluye, solo cuando `pbp_estimate` está activo.
  - La huella del Champion sigue en `9de0a484995c0a49`.

## 2–3. Precisión y principales anotadores

**PENDING:** los 6 partidos del 1 dic con los tres modelos aún no tienen box final verificado.

Tendencia antes del partido, sin resultados todavía (top-30 de volumen con línea real):

| Jugador | Rank | Champion | V14 | V15 | P(Over) C / V14 / V15 |
|---|---|---|---|---|---|
| Scottie Barnes | 5 | 22.0 | 23.2 | 22.0 | 0.36 / 0.42 / 0.37 |
| Jalen Brunson | 7 | 24.9 | 25.3 | 24.7 | 0.41 / 0.43 / 0.40 |
| Giannis Antetokounmpo | 8 | 26.1 | 26.4 | 26.1 | 0.37 / 0.39 / 0.38 |
| Devin Booker | 13 | 23.8 | 24.5 | 23.7 | 0.40 / 0.44 / 0.40 |
| Deni Avdija | 20 | 17.2 | 18.6 | 18.0 | 0.25 / 0.31 / 0.28 |
| Nickeil Alexander-Walker | 26 | 19.9 | 21.1 | 20.0 | 0.44 / 0.50 / 0.45 |

Las líneas de cada jugador son datos licenciados: están solo en el artefacto privado de `research-audit`.

- **Distancia a la línea:** proyección − línea de −2.37 en el Champion, −1.48 en V14 y −2.24 en V15.
- **Qué falta:** los puntos reales. Sin ellos no se sabe si las líneas están altas o si los modelos se quedan cortos.
- **Antecedente histórico** (contra resultados, no contra líneas): el Champion sí se queda corto con T1 en −1.08 (2025-26) y −2.05 (noviembre). V14 lo redujo en desarrollo (−1.63 → −1.15).
- **Error corregido durante la auditoría:** la primera versión daba 9.0 puntos de V15 para Avdija.
  - **Causa:** se tomaba el snapshot más reciente en el momento de la cuota. Los shadows se congelan minutos después del Champion, así que a V15 le tocaba uno de 2.5 h antes, con contexto viejo.
  - **No era un error de V15:** sus tasas para Avdija son casi idénticas a las del Champion (uso 0.3397 vs 0.3401).
  - **Corrección:** cada modelo usa su snapshot de la misma corrida. Hay una prueba que falla sin la corrección.

## 4. Reparto de oportunidades

**PENDING** (sin box finales en la muestra prospectiva). El módulo mide por nivel minutos, FGA, 3PA, FTA, uso (FGA + 0.44·FTA), REB y AST, proyectado contra real, y la parte de T1 en los FGA del equipo. El diagnóstico histórico (V29) sigue vigente: el Champion da a T1 menos uso del real (0.340 vs 0.352) y le sobra a T3.

## 5. Auditoría Over/Under (86 props de PTS, 6 partidos, antes del inicio)

| Modelo | Over favorecido | Under favorecido | P(Over) media | Proyección − línea |
|---|---|---|---|---|
| Champion | 43.0% | 57.0% | 0.487 | +0.32 |
| V14 | 41.9% | 58.1% | 0.488 | +0.36 |
| V15 | 45.3% | 54.7% | 0.486 | +0.31 |

- **Acierto real, Brier, ROI y calibración por rangos:** PENDING (0 props liquidadas).
- **Por qué persiste la inclinación al Under:** con la proyección ligeramente por encima de la línea (+0.3), los tres siguen favoreciendo el Under en 55–58% de los casos. Es lo que V29 atribuyó a la asimetría de la distribución de puntos (mediana < media) más BETA_MKT (≈ −1 pp en 0.5).
  - Ninguno de los dos challengers cambia eso, porque no tocan la forma de la distribución ni la calibración.
  - V14 sube a las estrellas pero baja a los secundarios, así que el balance global apenas se mueve.
- **La página no oculta Overs:**
  - Al recalcular el Champion se obtienen exactamente las probabilidades que mostró la página (86 de 86, diferencia máxima 0.0).
  - Se muestran los dos lados.
  - No se usó ninguna cuota posterior al inicio.
  - No es un error de presentación.

## 6. Qué falta para considerar cambiar el Champion

1. **Muestra mínima:** 30 partidos prospectivos comunes con box final. Es solo la primera revisión, no una autorización.
2. **PTS:** IC 95% del Δ|error| pareado por debajo de 0, sin empeorar minutos, REB, AST, 3PM, PRA ni totales. Ojo con V14, que en desarrollo empeoraba el total en +0.11.
3. **Principales anotadores:** proyección − real de T1 más cerca de 0, con IC que excluya el sesgo del Champion.
4. **Volumen:** FGA, 3PA y FTA de T1 más cerca de lo real, sin inflar a los secundarios.
5. **Líneas reales:** Brier igual o mejor que el del Champion, calibración por rangos sin desviaciones mayores, y ROI hipotético solo como dato descriptivo.
6. **Decisión:** aprobación manual explícita del usuario.
