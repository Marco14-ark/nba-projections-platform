# Fase V47 — Precisión real de las proyecciones NBA

**Fuente:** `scripts/eval/v47_accuracy.py`, corrida de GitHub Actions `47939667002` (opción `v47`), 7 dic 2026. Desde esta fase también corre en cada ciclo no urgente, después del informe de rendimiento, y se publica como `data/v47_accuracy.json`.

**Muestra prospectiva:**
- 153 partidos de la NBA del 13 nov al 6 dic 2026, con box final verificado.
- Cada modelo se evalúa con **su propio último snapshot congelado antes del inicio** y su escenario publicado.
- No se usa ninguna información posterior al inicio.
- Los partidos del 7 dic se agregan solos cuando terminen.

**Separación:**
- **PROSPECTIVO** = error real de pronósticos congelados.
- **EXPLORATORIO** = descomposiciones contrafactuales (por ejemplo, "¿cuánto error queda si los minutos fueran los reales?"). No son pronósticos y no deciden nada.

No se modificó el Champion, ningún shadow, ningún snapshot, la interfaz ni los criterios prerregistrados. No se promovió ningún modelo.

---

## 1. Errores reales del Champion y de V17

### 1.1 Player Props (Champion, jugadores que jugaron, 3,288 actuaciones, 153 partidos)

| Mercado | MAE | Sesgo (proy. − real) | CRPS | Cobertura P10–P90 (nominal 80%) |
|---|---|---|---|---|
| Minutos | 4.64 | −1.05 | — | 81% |
| PTS | 4.41 | −0.24 | 3.11 | 83% |
| REB | 1.84 | −0.19 | 1.31 | 85% |
| AST | 1.32 | −0.12 | 0.91 | **89%** |
| 3PM | 0.89 | −0.05 | 0.59 | **92%** |
| FGA | 2.62 | −0.30 | 1.87 | 86% |
| 3PA | 1.51 | −0.16 | 1.05 | **90%** |
| FTA | 1.56 | +0.01 | — | **91%** |
| FGM | 1.68 | −0.12 | 1.18 | 87% |
| PRA | 5.74 | −0.55 | 4.10 | 80% |
| PR / PA / RA | 5.29 / 4.85 / 2.52 | −0.42 / −0.36 / −0.31 | 3.77 / 3.43 / 1.81 | 81% / 83% / 83% |

Cómo leer la tabla:
- **El sesgo negativo entre quienes juegan es esperado.** La media proyectada incluye la probabilidad de no jugar.
  - Con todos los proyectados, incluidos los que no jugaron, PTS tiene sesgo **+0.13** (MAE 4.06, CRPS 2.74, 3,890 filas).
- **Calibración de la distribución completa (PIT):** los extremos quedan cerca del 10% esperado. En PTS, 9.2% del lado bajo y 11.8% del alto.
  - El lado alto supera 12% en REB, PRA, PR y RA: más resultados altos que los previstos.
- **AST, 3PM, 3PA y FTA tienen distribuciones demasiado anchas** (cobertura 89–92%). Las de PTS, PRA y minutos están bien.

### 1.2 Game Markets (Champion, 153 partidos)

| Mercado | MAE | Sesgo | CRPS | Cobertura P10–P90 |
|---|---|---|---|---|
| Total | 15.4 | **+4.5** | 10.99 | **76%** (16% de resultados por debajo del P10) |
| Margen (local − visitante) | 10.3 | +0.98 | 7.16 | 85% |
| Puntos local | 9.7 | **+2.7** | 6.69 | 85% |
| Puntos visitante | 9.2 | **+1.8** | 6.44 | 81% |

**P(gana el local):**
- Brier 0.2346 y log loss 0.664. La probabilidad media es 54.0%; el local ganó el 50.3%.
- **Los favoritos claros están sobreestimados.** En la banda 65–80%, el modelo dio 72.0% y ganaron el 60.0% (45 partidos).

### 1.3 Probabilidades frente a líneas reales (registro pregame, 42 partidos con cuotas liquidadas)

| Lado | Log loss del modelo | Log loss de la casa sin vig | Diferencia, IC 95% |
|---|---|---|---|
| Props (Over/Under) | 0.711 | 0.683 | **[+0.007, +0.053] — el modelo es peor** |
| Moneyline | 0.679 | 0.681 | [−0.034, +0.030] — sin diferencia |
| Total del partido | 0.678 | 0.693 | [−0.11, +0.08] — sin diferencia |

**En props, las probabilidades del modelo son demasiado extremas:**
- Cuando el modelo da 74% al Under, sale el 58%.
- Cuando da 26% al Over, sale el 42%.

Por eso la página ya no marca ninguna cuota como VALOR. Medido por cuota de casa, no por apuesta, sobre 4,768 lados liquidados.

### 1.4 V17

V17 tiene **solo 3 partidos evaluables**: su primer snapshot fue el 6 dic a las 23:29 UTC. Su prueba prerregistrada sigue **PENDING** (faltan 27).

| | Champion | V17 | V17 − Champion |
|---|---|---|---|
| PTS MAE | 4.28 | 4.29 | +0.02 |
| FGA / 3PA MAE | 2.65 / 1.52 | 2.60 / 1.46 | −0.05 / −0.05 |
| REB / AST / MIN MAE | 1.78 / 1.32 / 4.95 | 1.89 / 1.26 / 4.80 | +0.11 / −0.05 / −0.15 |
| Total (MAE / sesgo) | 10.9 / +8.9 | 10.7 / +8.4 | −0.19 |

Con 3 partidos no hay intervalo de confianza. **No se puede decir si V17 mejora.**

---

## 2. Principales causas de los errores

### 2.1 Totales demasiado altos: el error más grande y sistemático

**1. Tasas de anotación por minuto demasiado altas.** Exploratorio, 3,288 actuaciones:
- Puntos por 36 min: proyectado **17.11** contra real **16.69** (+2.5%).
- Lo explican:
  - **Volumen:** tiros reales por 36 min (FGA + 0.44 FTA), 14.79 contra 14.56 (+1.5%).
  - **Eficiencia:** puntos por tiro, 1.157 contra 1.146 (+1.0%).
  - **Tiros libres:** FTA por 36 min, 3.57 contra 3.38 (+5.5%), el mayor desvío relativo.
- REB, AST y 3PM por 36 min coinciden con lo real (diferencia de 0.2% o menos).
- Sobre unos 23,000 minutos por partido, +2.5% equivale a unos **+4 puntos de total**, prácticamente todo el sesgo.

**2. Ritmo y eficiencia.** 29 partidos que guardan las posesiones simuladas:
- Posesiones: **+1.06 por equipo** (unos +2.4 puntos).
- Puntos por posesión: **+0.017 por equipo** (unos +3.3 puntos).
- La eficiencia explica el **67%** del error cuadrático del total y el ritmo el 33%.

**3. Entorno de liga cambiante.** Sesgo del total por semana:

| Semana | Partidos | Sesgo |
|---|---|---|
| W46 | 17 | −3.5 |
| W47 | 51 | +4.5 |
| W48 | 48 | +6.9 |
| W49 | 37 | +5.1 |

La anotación de la liga bajó a fines de noviembre y el modelo no se ajustó.

**4. Localía.** Los puntos del local se sobreestiman 1 punto más que los del visitante (+2.7 contra +1.8). Explica el sesgo del margen (+1.0) y parte de la sobreconfianza en el local.

**5. Lesiones.** En partidos con 7 o más jugadores en el reporte, el sesgo del total es +5.7 (119 partidos). Con 0–3, es −2.2 (9 partidos).
- Hipótesis, por comprobar: los suplentes que reciben los minutos libres se proyectan con tasas demasiado altas.

**6. Datos congelados.** Desde el 28 nov el play-by-play oficial está bloqueado:
- Sesgo del total: +5.2 (52 partidos) contra +4.1 antes (101).
- Minutos: sesgo −1.39 contra −0.88.
- PTS MAE: 4.50 contra 4.37.

### 2.2 Player Props: de dónde viene el error de PTS

Descomposición exploratoria (Shapley) del error cuadrático de PTS:

| Componente | Parte del error |
|---|---|
| Minutos | 26% |
| Volumen (tiros por minuto) | 33% |
| Eficiencia (puntos por tiro) | 35% |
| Participación (proyectados que no jugaron) | 4% |

**Por estadística:**
- REB: minutos 27%, tasa 68%.
- AST: minutos 16%, tasa 81%.
- 3PM: minutos 14%, tasa 84%.
- FGA: minutos 37%, tasa 56%.

**Cuánto es reducible** (cota exploratoria frente a un piso de ruido de conteo tipo Poisson): como máximo **30% del error de PTS**, 36% de REB, 27% de AST y 23% de 3PM. El resto es azar del partido.
- La eficiencia por tiro es en gran parte ruido (rachas de tiro).
- **Lo controlable primero:** minutos, volumen y el sesgo sistemático de tiros libres.

### 2.3 Minutos y participación

**Cambios de rol:** el 9.3% de los jugadores se desvía 10 o más minutos de lo proyectado y concentra el **27.7%** del error total de minutos.

**P(no juega):** Brier 0.086, pero mal calibrado en dos bandas:

| Probabilidad dada | Proyectados | No jugó realmente |
|---|---|---|
| 0.10–0.30 (media 0.187) | 334 | **27.2%** (subestimada) |
| 0.60–1.00 (media 0.726) | 246 | **62.6%** (sobreestimada) |

**Proyectados que no jugaron (602):**
- **570 sin ningún reporte oficial antes del inicio**: decisiones técnicas o bajas tardías. 70 de los 602 tenían 10 o más minutos proyectados.
- 31 estaban reportados antes del snapshot, y su P(no juega) ya lo incorporaba.
- **1** fue reportado después de nuestro snapshot y antes del inicio.
  - **Conclusión operativa:** las ventanas T−90/T−30/T−10 capturan casi toda la información oficial disponible. El problema no es de horario.
- Jugaron sin estar proyectados: 6 jugadores (102 min en total).

### 2.4 Distribuciones

- **Player props:** bien centradas. Demasiado anchas en AST, 3PM, 3PA y FTA; correctas en PTS, PRA y minutos.
- **Total:** demasiado alto, no demasiado estrecho. El 16% de los resultados cae debajo del P10 por el sesgo de +4.5.
- **Margen:** cobertura del 85%, algo ancha. D2 (encoger la media del margen) apunta justo ahí.

---

## 3. Qué componentes mejorar primero

1. **Entorno de anotación de la liga: tasas por minuto, tiros libres y eficiencia.** Explica el sesgo de +4.5 del total y de los team totals, y la sobreconfianza en el Over/Under del total. Es el error más grande y más sistemático.
2. **Volumen de tiro y uso de cada jugador.** Es el 33% del error de PTS y la parte más controlable. V14 ya muestra mejora (sección 5).
3. **Minutos y participación.** Cambios de rol (28% del error de minutos) y calibración de P(no juega) en las bandas 0.10–0.30 y 0.60+.

La eficiencia individual por tiro queda en último lugar: es en buena parte ruido, y ajustarla sin evidencia sería ajustar al azar.

---

## 4. Resultados prospectivos y tamaño de muestra

| Prueba | Muestra | Criterio | Estado |
|---|---|---|---|
| Champion (diagnóstico V47) | 153 partidos, 13 nov – 6 dic | Descriptivo | Actualizado en cada ciclo |
| V17 (prerregistro, 30 partidos) | **3** partidos | PTS, FGA y 3PA mejoran; REB, AST y MIN no empeoran; total ≤ +0.25 | **PENDING** (faltan 27) |
| D2, margen (prerregistro) | **6** partidos primarios | CRPS del margen IC < 0 **y** Brier ≤ 0 | **PENDING.** CRPS −0.75 [−1.38, −0.19]; Brier −0.004 [−0.022, +0.015] |
| A1, PTS por volumen (prerregistro) | **6** partidos primarios | MAE T1 IC < 0 y ALL ≤ +0.01 | **PENDING.** T1 −0.20 [−0.48, +0.15] |
| Challengers V25 (V10–V15), 30 partidos | 28–47 partidos | Mejora = IC completo < 0 | Ver sección 5 |

Exploratorio, con datos ya vistos en V43 (no decide nada):
- **D2:** CRPS del margen −0.12 [−0.27, +0.02] en 143 partidos.
- **A1:** T1 −0.057 [−0.096, −0.016].

---

## 5. Comparación con los shadows existentes

Diferencias pareadas contra el Champion, en los mismos partidos y jugadores, con IC 95% por bootstrap de partidos. Negativo = mejor.

| Shadow | Partidos | PTS MAE | PRA MAE | MIN MAE | Total MAE | Sesgo del total (shadow / Champion) | Veredicto |
|---|---|---|---|---|---|---|---|
| **V14 USAGE** | 30 | **−0.070 [−0.129, −0.008]** | **−0.097 [−0.176, −0.026]** | +0.10 [−0.01, +0.23] | +0.01 | +5.6 / +5.5 | **MEJORA en PTS y PRA** |
| **V13 TOTALS** | 30 | −0.03 [−0.08, +0.01] | −0.05 | +0.10 [−0.02, +0.22] | −0.39 [−1.88, +1.10] | **+1.2 / +5.5** | Corrige el sesgo; error sin diferencia clara |
| V15 EST_RATES | 28 | −0.01 | −0.05 | +0.11 | +0.15 | +4.2 / +4.8 | PENDING (28) |
| V10 MINUTES | 47 | +0.04 | +0.06 | −0.02 | −0.05 | +5.3 / +5.4 | Sin diferencia |
| V11 STARTERS | 30 | +0.00 | −0.01 | +0.08 | +0.09 | +5.6 / +5.5 | Sin diferencia |
| V12 LINEUPS | 30 | −0.02 | −0.05 | +0.12 | +0.06 | +5.6 / +5.5 | Sin diferencia (3PA peor, +0.021) |
| V16 A2 STARTERS | 23 | +0.04 | +0.06 | **+0.17 [−0.00, +0.34]** | +0.01 | +4.1 / +4.0 | PENDING; casi empeora minutos |
| V17 BOX_VOLUME | 3 | +0.02 | +0.03 | −0.15 | −0.19 | +8.4 / +8.9 | PENDING |
| V5 PACE | 150 | +0.005 | — | — | **+0.18 [+0.06, +0.29]** | +5.0 / +4.4 | **EMPEORA el total** |
| V9 COHERENT | 114 | — | — | — | — | — | **EMPEORA margen y Brier** |
| V3, V4, V6, V8 | 114–153 | ±0.005 | — | — | — | — | Sin diferencia útil |
| V7 SCRIPT | 16 | +0.18 | +0.50 | +1.93 | +0.40 | — | **EMPEORA** (inactivo) |

**Lectura:**
- **V14 es el primer shadow que mejora PTS y PRA con 30 partidos y un intervalo completo bajo cero.** No empeora REB, AST, el total ni el Brier.
  - Minutos +0.10, sin significancia: hay que vigilarlo.
- **V13 casi elimina el sesgo del total** (+5.5 → +1.2), pero con 30 partidos su error absoluto aún no es mejor de forma significativa (−0.39 [−1.88, +1.10]). Hay que dejarlo acumular.
- **Ningún shadow de minutos** (V10, V11, V12, V16) mejora los minutos. Ese problema sigue sin solución.
- V5 (ritmo) y V9 empeoran. Confirma que el problema del total es la eficiencia y el entorno de liga, no el ritmo.

---

## 6. Correcciones implementadas y verificadas

| Corrección | Tipo | Verificación | Reversión |
|---|---|---|---|
| **Diagnóstico V47 automático:** todos los modelos, MAE, sesgo, CRPS, PIT, cobertura, P(no juega), probabilidad de victoria, pareado contra el Champion, descomposiciones exploratorias | Operativa (solo lectura) | Corrida `47939667002` correcta, 16 modelos en 46 s; pruebas en `tests/test_v47_accuracy.py` (CRPS exacto contra la definición, Shapley exacto, posesiones) | Quitar la línea del paso Performance en `nba-cycle.yml` |
| **Evaluación tras cada partido:** `v47_accuracy.py` corre en cada ciclo no urgente, después de liquidar resultados, y se publica en `data/v47_accuracy.json` | Operativa | Corre después del congelado. Las corridas urgentes cerca del inicio la saltan, así que nunca retrasa T−10 | Igual |
| **Comprobación de la información de lesiones antes del snapshot:** solo 1 de 602 bajas se reportó después de nuestro snapshot | Verificación | Medida en el diagnóstico | — |

**No encontré ningún defecto operativo que empeore la precisión.**
- Las ventanas capturan los reportes oficiales a tiempo.
- La publicación y el congelado funcionan.
- Los errores grandes son **estadísticos**: entorno de anotación, volumen y minutos. Según tus reglas, esos se resuelven con los shadows existentes y sus pruebas prospectivas, no tocando el Champion.

---

## 7. Cambios que siguen pendientes de evidencia

| Cambio | Evidencia hoy | Qué falta |
|---|---|---|
| **Promover V14** (uso) | Mejora en PTS (−0.070) y PRA (−0.097) con 30 partidos, sin empeorar el resto | **Tu decisión.** Cumple el criterio V25 en PTS y PRA. No se promueve solo |
| **V13** (entorno de liga en totales) | Sesgo +1.2 contra +5.5; MAE y CRPS sin diferencia significativa | Más partidos; el intervalo del MAE incluye una mejora de hasta −1.9 |
| **V17** (volumen con box verificado) | 3 partidos | 27 partidos más (aproximadamente 2 semanas) |
| **D2** (encoger la media del margen) | CRPS −0.75 en 6 partidos primarios | 24 partidos más con su prerregistro; ataca la sobreconfianza en favoritos |
| **A1** (eficiencia frente a volumen) | 6 partidos primarios, sin conclusión | 24 partidos más |
| **Recalibrar P(no juega)** en las bandas 0.10–0.30 y 0.60+ | 3,480 proyecciones; desvío de +8.5 pp y −10 pp | Diseñar y prerregistrar una prueba walk-forward de solo lectura (no hay shadow que la cubra). **Requiere tu autorización** |
| **Recalibrar las probabilidades de props en líneas reales** (demasiado extremas) | Log loss peor que la casa sin vig, IC [+0.007, +0.053], 42 partidos | Prueba walk-forward prerregistrada sobre los resultados (no sobre las líneas). **Requiere tu autorización** |
| Tasas de los suplentes con muchas bajas | Sesgo del total +5.7 con 7 o más en el reporte, contra −2.2 con 0–3 (9 partidos) | Hipótesis: ver si V13 y V14 la corrigen antes de crear algo nuevo |

---

## 8. Plan para mejorar la precisión sin romper la plataforma

1. **Ahora, con tu autorización:** decidir sobre **V14**.
   - **Decisión del 7 dic 2026: dejarlo acumular más partidos antes de promoverlo.** Sigue como shadow; el diagnóstico V47 actualiza su comparación pareada tras cada partido, vigilando sobre todo los minutos (+0.10, sin significancia).
   - Es el único shadow con mejora demostrada en props (PTS y PRA).
   - Si lo autorizas, se promueve con reversión inmediata (como V17, primero como visible principal).
   - El Champion actual se conserva como respaldo y su prueba de minutos sigue vigilada.
2. **Siguientes 2 semanas, automático:**
   - V13, V17, D2 y A1 completan sus 30 partidos con sus criterios prerregistrados sin cambios.
   - El diagnóstico V47 se actualiza tras cada partido.
3. **Totales:**
   - Si V13 confirma la mejora, combinarlo con V14 (entorno de liga + uso) es el candidato natural.
   - No se resta una cantidad fija al total.
4. **Minutos y participación:** ningún shadow existente mejora los minutos. Propongo dos pruebas de solo lectura, prerregistradas, sin crear otro modelo; las diseño si las autorizas:
   - recalibración walk-forward de P(no juega);
   - análisis de los cambios de rol de 10 o más minutos (qué información previa los anticipaba).
5. **Probabilidades de props:** mientras no superen a la casa sin vig en log loss, la página mantiene **NO BET** en todas las cuotas.
6. **Sin tocar la operación:** T−90/T−30/T−10, congelado, Champion, V17 visible, snapshots e interfaz siguen igual. Todo el diagnóstico es de solo lectura.
