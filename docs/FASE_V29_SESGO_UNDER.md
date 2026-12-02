# V29: auditoría del sesgo Under y del reparto de puntos (incluye los resultados de V28)

Esta fase no modificó el Champion ni los snapshots. La configuración del Champion conserva su huella `9de0a484995c0a49`.

## Fuentes de evidencia

| Evidencia | Qué es | Tamaño |
|---|---|---|
| **Líneas reales** | Workflow `research-audit`, en la nube. Cada prop es la última evaluación antes del inicio, con cuotas y snapshot previos al partido | 3,399 props en 9 partidos; 124 de PTS con la línea que muestra la página |
| **Backtest histórico** | Walk-forward con datos oficiales, sin cuotas (`scripts/research/v29_usage_tiers.py`) | 2025-26: 276 partidos. Noviembre 2026: 193 partidos |
| **Uso ofensivo** | Tasa de uso predicha frente a la real, sin simular (`scripts/research/v29_usage_shrink.py`) | 54 fechas, 8,900 actuaciones |
| **Validación del challenger** | Walk-forward en 395 partidos que no se usaron para elegir la corrección (`scripts/research/v29_compare.py`) | 8,596 actuaciones |

**Niveles de volumen:** el ranking se calcula con (FGA + 0.44·FTA) por partido en la temporada, usando solo partidos anteriores a la fecha, nunca fama ni resultados futuros.
- T1: los 30 primeros.
- T2: lugares 31 a 100.
- T3: el resto.

## 1. El problema medido con líneas reales

| Mercado (línea mostrada) | n | Favorece Over | Favorece Under | Proyección − línea | P(over) media | Over real (liquidadas) |
|---|---|---|---|---|---|---|
| PTS | 124 | **37.9%** (IC 32–43) | 62.1% | **+0.10** | 0.474 | 51.7% (IC 44–59) |
| REB | 119 | 42.9% | 57.1% | +0.13 | 0.478 | 36.0% |
| AST | 81 | 46.9% | 53.1% | +0.04 | 0.461 | 60.0% |
| 3PM | 86 | 34.9% | 65.1% | +0.05 | 0.448 | 46.9% |
| PRA | 106 | 34.0% | 66.0% | −0.26 | 0.472 | 44.6% |

**La paradoja:** en puntos, la proyección queda en promedio *por encima* de la línea (52% de las veces), y aun así el Under queda favorecido el 62% de las veces. El origen es la forma de la distribución, no una proyección baja:
- **Asimetría:** la distribución simulada de puntos es asimétrica. Su media supera a su mediana por 0.58 puntos.
- **Línea igual a la proyección:** P(over) es 0.469 en promedio. Para llegar a 50% la proyección tiene que superar la línea por 0.64 puntos. En REB hacen falta 0.32, en AST 0.28 y en 3PM 0.25.
- **Calibración BETA_MKT:** en 0.50 devuelve 0.491. Añade casi 1 punto porcentual hacia el Under.

**¿Es correcta esa asimetría?** Matemáticamente sí: con una línea en la media de una distribución sesgada a la derecha, el Under gana más seguido. Lo que no está probado es que el modelo tenga la asimetría *correcta*:
- Cuando la proyección estaba a ±0.5 de la línea, el Over real salió 55.6% frente al 46.9% que daba el modelo.
- Esa diferencia se apoya en solo 27 props de 9 partidos. No alcanza para corregir nada.

**Interfaz:** no es la causa. La página muestra Over y Under de la misma casa y la misma línea, elige la línea con precios más equilibrados y no filtra por lado. Las pruebas sintéticas confirman la cadena completa: Over y Under no se invierten, los pushes se manejan bien, la calibración se aplica una sola vez, la media y los percentiles salen de la misma distribución y el jugador debe estar en el snapshot.

**Integridad:** hubo 0 cotizaciones capturadas después del inicio y 0 jugadores ausentes del snapshot.

**Casas:** Bovada concentra líneas antiguas o alternativas: su proyección − línea en PTS es −2.9 y su no-vig de Over, 0.33. Con todas las líneas, el Over favorecido en PTS baja a 31.8%. La página no se ve afectada porque elige la línea equilibrada.

**Ventanas:** en las evaluaciones EVENT, P(over) − P(under) promedia −0.13; en 30M, −0.08; en 15M, +0.12 (n=78). Es efecto de composición (líneas tempranas); no es una causa.

**Calidad del modelo frente a la casa (PTS):** Brier de 0.260 contra 0.251 de la casa; el modelo acierta el lado en el 48.3% de los casos. Con 9 partidos, nada de esto es concluyente.

## 2. Principales anotadores

**Con líneas reales:** en T1 apenas el 5.9% de las props favorece el Over, con la proyección 1.09 puntos debajo de la línea (n=17, todavía sin muestra liquidada suficiente). No hay jugador individual con al menos 3 partidos liquidados.

**En el backtest histórico, que no depende de cuotas, el sesgo es real:**

| Periodo | Nivel | n | Puntos proy. | Puntos reales | Sesgo (IC 95%) | FGA | FTA | Minutos |
|---|---|---|---|---|---|---|---|---|
| 2025-26 | T1 | 458 | 24.0 | 25.1 | **−1.08** (−1.94 a −0.27) | −0.79 | −0.11 | +0.34 |
| 2025-26 | T3 | 5,463 | 8.5 | 8.2 | **+0.30** (+0.18 a +0.41) | +0.16 | +0.08 | +0.10 |
| Nov 2026 | T1 | 327 | 22.7 | 24.8 | **−2.05** (−2.97 a −1.19) | −1.23 | −0.53 | −0.20 |
| Nov 2026 | T3 | 3,188 | 7.5 | 7.0 | **+0.45** (+0.30 a +0.61) | +0.24 | +0.11 | −0.07 |

**Descomposición exacta del error de T1** (log real/proyectado, en %):

| Periodo | Minutos | Volumen de tiro | Eficiencia |
|---|---|---|---|
| 2025-26 | −1.0 | **+5.1** | +0.3 |
| Nov 2026 | +0.6 | **+6.6** | +1.4 |

**El error viene del volumen de tiros, no de los minutos ni de la eficiencia.**

**Con pseudo-líneas** (construidas solo con datos previos):
- T1: el modelo da P(over) de 0.38 a 0.40 cuando el Over real sale 0.46 a 0.48.
- T3: el modelo da 0.46 cuando el real es 0.41. Ahí el modelo favorece de más al Over.

## 3. Reparto ofensivo dentro del equipo

| | T1 proyectado | T1 real | T3 proyectado | T3 real |
|---|---|---|---|---|
| Participación en los puntos del equipo, 2025-26 | 24.8% | 25.9% | 61.6% | 60.3% |
| Ídem, noviembre 2026 | 23.3% | 25.5% | 54.2% | 51.6% |
| Ídem, líneas reales (18 equipo-partidos) | 23.9% | 25.4% | 54.6% | 51.8% |

- **Suma de jugadores = total del equipo:** se cumple en el simulador (cuadre contable) y en los box reales (100%).
- **Componente responsable:** la tasa de uso. Antes de cualquier simulación, el Champion predice para T1 un uso de **0.340** cuando el real es **0.352**: 0.87 usos menos por partido (IC −1.28 a −0.47). En T3 sobra uso (+0.07). Es una doble regresión: el prior de uso es la media de toda la liga (k = 150 posesiones), con memoria larga (45 partidos y la temporada anterior). Sube a los suplentes y baja a las figuras.
- **Ausencias y regresos:** se redistribuyen en proporción al uso de quien está en cancha. Un uso comprimido reparte de más hacia los suplentes.
- **Tasas atrasadas:** perjudican más a T1 (ver la sección 5).

## 4. Relación con V13 (totales altos)

El modelo **sí** subestima a los anotadores principales y sobreestima a los secundarios al mismo tiempo. El sesgo de totales no viene de las figuras: viene de T3 y del entorno (+1.1 a +1.2 puntos por equipo).

Bajar los puntos de todos por igual empeoraría a T1. No se propone.

Las tasas atrasadas también inflan los totales: en noviembre, el sesgo del total por partido pasa de +3.4 con datos completos a +5.0 con 14 días de atraso.

## 5. Resultados de V28 (tasas estimadas desde el box score)

**Campos estimados frente a los oficiales (noviembre, 4,296 actuaciones):**

| Campo | Correlación | Error medio |
|---|---|---|
| Posesiones en cancha | 0.995 | 1.7 |
| Viajes al tiro libre | 0.98 | — |
| Fallos del equipo en cancha | 0.97 | — |
| Tiros al aro | 0.84 | — |
| Posesiones del partido | — | 1.28 |

**Proyecciones de props** (193 partidos, CRPS de todos los mercados):

| Atraso | Datos completos | Atrasadas (hoy) | Estimadas | Estimadas − atrasadas (IC) | Estimadas − completas (IC) |
|---|---|---|---|---|---|
| 7 días | 1.9851 | 1.9926 | 1.9853 | −0.0074 (−0.0105 a −0.0042) | +0.0001 (−0.0020 a +0.0022) |
| 14 días | 1.9851 | 2.0050 | 1.9848 | −0.0201 (−0.0257 a −0.0146) | −0.0003 (−0.0027 a +0.0021) |
| 21 días | 1.9851 | 2.0189 | 1.9841 | −0.0349 (−0.0437 a −0.0267) | −0.0011 (−0.0034 a +0.0013) |

- **Resultado:** las tasas estimadas igualan a las oficiales completas. La ventaja frente a las atrasadas crece con el atraso, en PTS, REB, AST y 3PM por igual.
- **Principales anotadores:** con 14 días de atraso, el sesgo de T1 en puntos es −2.25 con tasas atrasadas, −2.05 con completas y −2.02 con estimadas.
  - V28 elimina el daño del atraso: en T3, +0.56 baja a +0.45, y en el total por partido, +5.0 baja a +3.5.
  - **No corrige el sesgo de fondo**, que existe incluso con datos completos.
- **Sin información futura:** solo se usan partidos anteriores a la fecha y campos que trae un box score. Las proporciones por jugador (viajes por FTA, tiros al aro) salen solo de partidos oficiales anteriores.
- **Requisito encontrado:** Highlightly no tiene FTA en 355 de sus 459 actuaciones guardadas, porque se procesaron antes de V25 y el payload original no se guardó. Un shadow de tasas estimadas necesita FTA. Hay que volver a consultar esos box scores (cuota gratuita) o limitarlo a los partidos con FTA.

## 6. Corrección propuesta: `STACK_V14_USAGE` (solo shadow, creado en esta fase)

Corrige solo el componente responsable, el prior de uso ofensivo:
- k_use pasa de 150 a 50.
- La memoria de uso baja a 20 partidos (`hl_use_games`).

No agrega puntos. El Champion no cambia.

**Selección:** se probaron 6 variantes del prior en 54 fechas. La elegida reduce el sesgo de uso de T1 de −0.87 a −0.46 y baja el error cuadrático en todos los niveles.

**Validación en 395 partidos que no se usaron para elegirla** (8,596 actuaciones, diferencia challenger − Champion):

| Mercado | CRPS | IC 95% | Log loss (pseudo-línea) | Cobertura P10–P90 |
|---|---|---|---|---|
| PTS | **−0.0149** | −0.0204 a −0.0095 | −0.0029 (IC −0.0040 a −0.0018) | 0.821 → 0.823 |
| PRA | **−0.0110** | −0.0169 a −0.0049 | −0.0026 | 0.787 → 0.789 |
| FGA | **−0.0131** | −0.0173 a −0.0090 | −0.0037 | 0.843 → 0.845 |
| 3PA | −0.0017 | −0.0036 a 0.0002 | — | — |
| REB, AST, 3PM, FTA | Sin cambio significativo | — | — | — |

| Nivel | Sesgo PTS Champion → V14 | CRPS PTS | P(over) pseudo frente al real |
|---|---|---|---|
| T1 (539) | −1.63 → **−1.15** | −0.070 (IC −0.107 a −0.035) | 0.385 → 0.407 (real 0.460) |
| T2 (1,288) | −0.22 → −0.02 | sin diferencia | 0.444 → 0.454 (real 0.460) |
| T3 (6,769) | +0.34 → +0.27 | −0.013 (IC −0.017 a −0.007) | 0.463 → 0.457 (real 0.435) |

**Efectos secundarios:**
- La participación de T1 en los puntos del equipo pasa de 24.3% a 24.8% (real: 26.1%).
- El total por partido sube +0.11 (de +2.64 a +2.75): es un efecto pequeño, pero en contra.

**El sesgo de T1 baja casi a la mitad, pero no desaparece.** El resto está en FGA (−0.48) y FTA (−0.38) y requiere otro estudio.

## 7. Qué falta antes de tocar el Champion

1. **V14 prospectivo:** al menos 30 partidos nuevos con comparación pareada contra el Champion, con el IC del CRPS de PTS por debajo de 0 y sin empeorar REB, AST ni totales.
2. **Líneas reales:** al menos 300 props de PTS liquidadas y 100 de T1, para medir si el modelo frente a la casa mejora (Brier y log loss) y si la proporción Over/Under se acerca a la real.
3. **Asimetría de la distribución:** verificar con PIT prospectivo si la media − mediana de 0.58 en PTS es real o excesiva. Si es excesiva, es otro challenger, no un ajuste.
4. **Tasas estimadas (V28):** decidir cómo obtener FTA para los box de Highlightly antes de crear su shadow.

## 8. `STACK_V15_EST_RATES` y recuperación de FTA (aprobado el 1 dic)

**Shadow `STACK_V15_EST_RATES`** (solo shadow):
- Usa `RatesConfig(pbp_estimate=True)`.
- Los campos de jugada por jugada de los partidos verificados recientes se estiman desde su box score (`nba_platform/sim/pbp_estimate.py`). En los partidos oficiales no cambia nada.
- **Reglas de seguridad:**
  - Un partido se estima solo si **todas** las filas jugadas de **ambos** equipos tienen FGA, FGM, 3PA, 3PM, FTA, OREB, TOV y PTS. Un dato faltante nunca se toma como 0.
  - Solo se usan partidos anteriores a la fecha del pronóstico.
- **Comprobación:** con los mismos datos, el estimador de producción reproduce exactamente el del estudio V28. El error frente a los datos oficiales es idéntico, y en la tasa de uso es 6 veces menor que con tasas atrasadas.

**Recuperación de FTA** (`results_cycle.backfill`):
- **Qué recupera:** los box de Highlightly aceptados antes de V25 se vuelven a pedir con baja prioridad, después de los quintetos previos y de los resultados pendientes. El tope es de 12 consultas por corrida, dentro del presupuesto diario gratuito.
- **Qué guarda:** solo los campos que faltan, en la tabla append-only `alt_box_supplements`, y solo si todos los campos verificados de todos los jugadores son idénticos al box aceptado (minutos, PTS, REB, AST, 3PM, FGM, FGA, 3PA y si jugó).
- **Lo que nunca cambia:** el box aceptado no se modifica. `final_boxes` solo rellena campos ausentes y nunca sobrescribe uno existente.
- **Registros del modelo:** las filas verificadas ya escritas reciben solo los campos que tenían en NULL.
