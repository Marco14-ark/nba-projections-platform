# V42: distribución de minutos y participación

**Fuentes:**
- `scripts/eval/v42_minutes_audit.py` (diagnóstico): `research-audit` opción `v42`, corrida `47534959588`.
- `scripts/eval/v42_experiments.py` (experimentos): opción `v42_exp`, corrida `47534962928`.

**Muestra:**
- Último snapshot pregame congelado del Champion en **129 partidos** (13 nov – 4 dic): 258 partidos-equipo y 3,314 actuaciones proyectadas.
- Para cada actuación se usa el escenario publicado, que en los 258 partidos-equipo fue BASE.
- La verdad son los registros por jugador (box oficial, o box de Highlightly verificado).
- Las entradas son solo pregame. Los hechos posteriores al partido (faltas, margen final, prórroga, inactivos) solo clasifican el error.

No se modificó el Champion, V11, A2 ni ningún snapshot, y no se publicó nada experimental.

## 1. Causas principales del error de minutos

**Error total:** error medio de 4.67 minutos en 3,314 actuaciones.

| Parte del error absoluto total | % |
|---|---|
| Jugadores bien clasificados (titular o suplente) | **92.4%** |
| … que jugaron | 74.6% |
| … suplentes bien clasificados que no jugaron | 17.8% |
| Errores de titularidad | 7.6% |

**El error de los bien clasificados que jugaron ya está en el piso de ruido:**
- Muestra: 1,937 actuaciones, sin blowout, prórroga ni problemas de faltas.
- El error medio, dado que jugaron, es **4.24 minutos**.
- La variación propia de esos jugadores en sus últimos 10 partidos, medida antes del partido, predice un error mínimo de **4.19** (0.8 × desviación típica).
- Exceso sobre ese piso: **0.05 minutos**.

Es variación de partido a partido que no se puede anticipar con los datos pregame actuales.

**Sesgos que sí existen (predecibles, pero pequeños):**

| Banda de minutos proyectados | Proyectado | Real |
|---|---|---|
| 34 o más | 35.65 | 34.18 (**sobreestima** 1.5) |
| 15 a 25 | | subestima 0.5 a 0.9 |
| 25 a 34 | | calibrado (±0.2) |

**Titulares bien clasificados:** 1,218 que jugaron.
- **156 sobreestimados** por más de 5 min: el 31% en blowouts (la base es el 15%).
- **189 subestimados** por más de 5 min: el 14% con prórroga (base 3%) y el 39% en partidos cerrados (base 29%).
- Son eventos que se conocen dentro del partido.

**Eventos en juego** (blowout de 20 o más, prórroga, 5 o más faltas):
- 689 actuaciones, el 21% del error.
- Su error medio (4.72) es casi el mismo que el del resto (4.66). Esos eventos no dominan el error.
- Faltas: 133 actuaciones con 5 o más (4%); 32 eliminados por faltas (1%).
- Las expulsiones no se pueden medir: los registros no traen técnicas.

**Riesgo de blowout pregame:** en titulares con margen proyectado de 10 o más, el sesgo es −0.28 y el error medio 4.09. El modelo ya no sobreestima esos partidos.

## 2. Errores por tipo de jugador (pregame)

| Tipo | Actuaciones | Error medio | Sesgo (proy. − real) | Parte del error total |
|---|---|---|---|---|
| Titular bien clasificado | 1,218 | 3.86 | −0.31 | 30.4% |
| Titular mal clasificado | 72 | 7.67 | +6.79 | 3.6% |
| Sexto hombre (bien clasificado) | 231 | 4.81 | +0.57 | 7.2% |
| Suplente habitual, 15 min o más | 425 | 4.88 | −0.69 | 13.4% |
| Baja rotación, 5 a 15 min | 777 | **5.94** | +0.81 | **29.8%** |
| Fondo de banca, menos de 5 min | 521 | 3.47 | +0.35 | 11.7% |
| Regreso de lesión (faltó el partido anterior del equipo, estando inactivo) | 230 | 4.50 | +0.53 | 6.7% |

- **El grupo con más error es la baja rotación:** jugadores que a veces entran 12 minutos y a veces no entran.
- **Por encima del piso de ruido** solo están:
  - el sexto hombre: 4.63 contra 4.16, sobreestimado en +0.9;
  - el fondo de banca: 5.0 contra 3.7.
- **Restricciones de minutos:** 0 casos. El reporte oficial no publica restricciones y ninguna fuente gratuita accesible las trae, así que el modelo no las puede ver.
- **Jugadores en duda:** en el último snapshot no había ninguno marcado en duda. Para entonces, los estados ya se habían resuelto.

## 3. Calibración real de participación y DNP

**Primero, el evento y la población:**
- **Qué predice `p_dnp`:** la proporción de simulaciones en que un jugador **disponible** queda en 0 minutos. A los titulares proyectados se les asigna 0. Los OUT se excluyen antes de simular.
- **Qué medí en V41 como «no jugó»:** también los inactivos oficiales y los jugadores que no aparecen en el box (asignados a la G League o two-way sin registro). Ese no es el mismo evento.
- **Qué cifras compara el «0.43 contra 0.65» de V41:** salían de **50 jugadores** desde el 2 dic, 6 de ellos ausentes del box.

| Población / evento | n | Proyectado | Observado |
|---|---|---|---|
| Todos, «no jugó» de cualquier tipo (V41) | 3,314 | 0.143 | 0.165 |
| **Mismo evento:** disponibles que no entran (sin inactivos oficiales ni ausentes del box) | 3,261 | **0.136** | **0.151** |
| Banda 0.3–0.6, cualquier tipo | 471 | 0.439 | 0.518 |
| Banda 0.3–0.6, mismo evento | 451 | 0.440 | 0.497 |
| Banda 0.3–0.6 desde el 2 dic, mismo evento | 44 | 0.432 | 0.591 |

**Resultados de los 3,314:** 2,768 jugaron; 493 no entraron sin OUT oficial; 14 fueron inactivos oficiales; 39 no estaban en el box.

**Por rol, con el mismo evento:**

| Rol (media de minutos en sus últimos 10) | n | Proyectado | Observado | Lectura |
|---|---|---|---|---|
| Rotación, 15 o más | 848 | 0.048 | 0.033 | Sobreestima un poco que no jueguen |
| Baja rotación, 5 a 15 | 831 | 0.293 | 0.345 | **Subestima** en las bandas bajas: 0.05 → 0.16 y 0.20 → 0.31 |
| Fondo de banca, menos de 5 | 292 | 0.551 | 0.599 | **Sobreestima** en la banda alta: 0.73 → 0.63 |

**Conclusión:**
- El problema no es un nivel general bajo; en promedio el desvío es pequeño (0.136 contra 0.151).
- Es **forma**: el modelo es demasiado tajante en los extremos de los suplentes.
- Subir la probabilidad de no jugar a todos no corregiría esto, y por eso no se hizo.

## 4. Impacto de los minutos en las proyecciones

**Coherencia por equipo:**
- La suma proyectada promedia **241.1** minutos (p10–p90: 240.9–241.3), es decir, 240 más la prórroga esperada.
- Contra el total real, la diferencia media es +0.35.
- El reparto entre jugadores es coherente con el total del equipo.

**Cambios de rotación (marcas pregame):**

| Situación | Partidos-equipo | Error medio, con / sin | Detalle |
|---|---|---|---|
| Falta un titular habitual | 168 / 90 | 4.85 / 4.37 | Titulares restantes **+0.63**, banca **−0.32**: los minutos del ausente van de más a los titulares |
| Regresa un jugador importante | 66 | 4.73 | Los que regresan: −0.23, bien |
| Cambia el quinteto respecto al partido anterior | 144 / 114 | 4.93 / 4.36 | |
| Suplente que entra a la rotación (menos de 8 min de media, proyectado 12 o más) | 11 jugadores | 9.9 | **+6.0**: se les dan minutos de más |
| Riesgo de blowout (margen pregame de 10 o más) | 44 | 4.71 | Sin sesgo relevante |

**Opciones ofensivas: cuánto se podría ganar.** Error medio en tres niveles:
- **Modelo:** lo que hoy se proyecta.
- **Participación conocida:** se sabe quién juega; minutos del modelo dado que juega.
- **Minutos exactos:** con la tasa por minuto del modelo.

| Mercado | Modelo | Participación conocida | Minutos exactos | Ganancia por participación | Ganancia por reparto de minutos | Error que queda (tasas) |
|---|---|---|---|---|---|---|
| FGA | 2.43 | 2.18 | 1.72 | 0.25 | 0.46 | **1.72** (71%) |
| 3PA | 1.37 | 1.26 | 1.11 | 0.11 | 0.15 | 1.11 (81%) |
| FTA | 1.36 | 1.32 | 1.25 | 0.05 | 0.07 | 1.25 (92%) |
| PTS | 3.99 | 3.72 | 3.09 | 0.27 | 0.63 | **3.09** (77%) |
| REB | 1.70 | 1.55 | 1.34 | 0.15 | 0.21 | 1.34 (79%) |
| AST | 1.19 | 1.11 | 1.02 | 0.07 | 0.09 | 1.02 (86%) |

- **Techo teórico de mejorar los minutos:** aun acertándolos perfectamente, el error de PTS bajaría solo un 23%, de 3.99 a 3.09. Con la participación perfecta, apenas un 7%.
- Como ese error ya está casi en el piso de ruido, la ganancia realista es mucho menor que ese techo.
- **El 71 a 92% del error está en las tasas por minuto:** el reparto ofensivo y la eficiencia.

## 5. Experimentos (aislados, validación temporal, criterios fijados antes)

**Método:**
- Cada experimento postprocesa el snapshot congelado del Champion.
- **Validación hacia adelante por fecha:** cada fecha de prueba se corrige con lo aprendido solo en fechas anteriores. Las primeras 7 fechas son solo de entrenamiento.
- **Prueba:** 89 partidos y 2,287 actuaciones, del 20 nov al 4 dic.
- Los tiros, puntos, rebotes y asistencias se reescalan con los minutos nuevos, manteniendo la tasa por minuto.
- **Criterio de éxito:**
  - error de MIN con IC por debajo de 0;
  - PTS, REB y AST sin empeorar (límite superior ≤ +0.02);
  - en E1 y E4, Brier de participación sin empeorar;
  - al menos 30 partidos de prueba.

| Experimento | MIN: diferencia de error (IC 95%) | PTS | REB | AST | Brier de no jugar (banca) | Veredicto |
|---|---|---|---|---|---|---|
| **E1:** recalibrar P(no juega) de la banca | +0.030 [+0.013, +0.045] | −0.001 | +0.002 | −0.001 | 0.1465 → 0.1444 | **FAIL** |
| **E2:** desplazar minutos cuando falta un titular | +0.016 [−0.001, +0.033] | +0.005 | +0.002 | +0.003 | = | **FAIL** |
| **E3:** corregir sesgo por banda | +0.007 [−0.009, +0.022] | +0.002 | −0.000 | +0.001 | = | **FAIL** |
| **E4:** combinado | +0.040 [+0.012, +0.066] | +0.009 | +0.004 | +0.004 | 0.1444 | **FAIL** |

**Lectura:**
- Ninguna corrección mejora los minutos.
- La recalibración de participación mejora un poco el Brier, pero empeora los minutos esperados. El costo de poner 0 o los minutos completos es asimétrico.
- Los sesgos de la sección 1 son demasiado pequeños e inestables entre fechas para corregirlos sin agregar ruido. Lo confirma que el error ya está en el piso de ruido.

## 6. Comparación con el Champion

Ningún experimento supera al Champion. Su reparto de minutos ya está:
- calibrado en el total del equipo;
- calibrado en las bandas centrales;
- con un error en el piso de ruido para los jugadores bien clasificados.

## 7. Estado prospectivo de A2 (sin cambios en A2 ni en su criterio)

`a2_compare` cuenta **16 de 30 partidos NBA**; estado PENDING.

| | Titulares | Quintetos exactos | MIN | PTS |
|---|---|---|---|---|
| Champion | 88.8% | 15 | — | — |
| A2 | 87.5% (−1.25 pp [−5.0, +3.1]) | 15 | **+0.29 [+0.06, +0.51]** | +0.10 [−0.00, +0.20] |

TB_MIN sigue como investigación independiente, sin shadow.

## 8. Automatización pregame

**Ciclos (3 al 5 dic):**
- `nba-cycle` corrió 55 veces sin fallas: 35 por cron y 20 disparadas por `window-timer`.
- El cron de cada 30 min se ejecuta en la práctica cada **61 min** (mediana), con huecos de hasta 158 min. El `window-timer` compensa con disparos precisos.

**Revisiones antes del inicio (145 partidos):**
- Última revisión del partido (con o sin snapshot nuevo): **mediana 11 min antes del inicio** (p90: 74 min). Último snapshot: mediana 25.5 min, porque si nada cambia el ciclo revalida sin congelar otro.
- Ventanas observadas: 6H 143, 90M 143, 30M 112, **15M 108**, EVENT 39, RECHECK 31.
- **44 partidos (30%) no tuvieron ninguna revisión en los últimos 20 minutos.** El 29 nov la mediana fue 352 min: ese día se cortó la cadena del temporizador. Del 2 al 4 dic, entre 18 y 24 min.

**Fuentes:**
- **Reporte oficial de lesiones:** accesible, cada 15 min.
- **Highlightly:** no trae quintetos completos antes del inicio.
- **Restricciones de minutos:** ninguna fuente gratuita accesible las publica.

**Cambio operativo posible (no implementado):**
- Agregar un disparo del temporizador unos 6 min antes de cada inicio, y que vuelva a armarse si la cadena se corta.
- Así se revisaría el reporte de las 15 min previas y los cambios de quinteto, con la misma regla EVENT que ya existe.
- No cambia el modelo ni los snapshots históricos, pero sí qué snapshot oficial queda congelado. Por eso requiere tu aprobación.

## 9. Recomendación

1. **Ninguna mejora de minutos pasa a evaluación prospectiva.**
   - Las cuatro fallan el criterio prerregistrado.
   - El error de minutos de los bien clasificados ya está en el piso de ruido.
2. **Merece pasar a prospectivo:** el cambio operativo de la sección 8, una revisión a T−6 con reparación de la cadena del temporizador.
   - Ataca las bajas y los cambios de última hora, que sí son información pregame.
   - Se evalúa contando los cambios detectados y comparando el error de los partidos con y sin revisión tardía.
3. **Próxima fase de modelo:** las **tasas por minuto y el reparto ofensivo**, que son el 71 a 92% del error de tiros y puntos.
   - Ya está identificado en V41 (estrellas con menos tiros por minuto de los reales; eficiencia de los tiros extra).
   - Antes de experimentar, hay que prerregistrar cómo cambia la eficiencia con el volumen.
4. **Participación:** un modelo nuevo de la forma de P(no juega) para la baja rotación y el fondo de banca. Solo se justificaría si mejora el Brier **sin** empeorar los minutos esperados, cosa que E1 no logró.
5. **A2:** se mantiene igual hasta los 30 partidos.

## 10. Corrección a la sección 8: por qué un disparo a T−6 no basta (5 dic)

Al preparar el cambio aprobado medí cómo corre de verdad `nba-cycle`. El disparo a T−6, tal como se propuso, **no se implementó**. Motivos:

**Los ciclos duran entre 6 y 21 minutos** (mediana 10, p90 21). En las corridas con ventanas, el paso del modelo tarda unos 14 min:
1. Primero se liquidan los finales en las 17 bases (Champion y 16 shadows).
2. Después se congelan los pronósticos uno tras otro: Champion primero; A2, el último de la lista, unos 6 min después.

**Los ciclos se ejecutan en serie** (`concurrency: nba-cycle`, sin cancelar el que corre):
- Un disparo a T−6 queda en cola detrás de la corrida de T−13 y empieza después del inicio.
- En noches con inicios escalonados, los disparos se encadenan uno tras otro. Eso explica la mayoría de los 44 partidos sin revisión en los últimos 20 min.
- El 29 nov la cadena del temporizador no se cortó: siguió disparando cada 15 a 30 min.

**El estado se guarda con un único push forzado al final de cada corrida.** Una corrida paralela más ligera pisaría el estado, así que tampoco es una opción.

**Desequilibrio entre modelos:** como los shadows congelan después del Champion, un disparo tardío daría información más reciente al Champion que a A2. Eso sesgaría la comparación prerregistrada.

**Diseño alternativo propuesto (pendiente de aprobación):** una ruta rápida cuando algún partido empieza dentro de los próximos 25 min.
- Congelar primero el Champion y los shadows con prueba prospectiva activa (V11, A2, V14, V15), en ese orden, y liquidar los finales después.
- Dejar los informes pesados para la corrida siguiente.
- Mover el último disparo de T−13 a T−8 con esa ruta rápida.

Con los tiempos medidos, el Champion congelaría hacia T−6 y A2 hacia T−4. No se adelanta ni se reescribe ninguna marca de tiempo.

## 11. Ruta rápida cerca del inicio (implementada el 5 dic, commit `104fccc`)

**Qué hace.** Cuando un partido empieza dentro de los próximos 25 minutos (`scripts/ci/urgent.py`, paso «Fast-path check»):
- `prospective_cycle.py --urgent` congela los pronósticos **antes** de liquidar los finales.
- El orden es el Champion; después A2, V11, V14 y V15; después el resto de los shadows.
- Se posponen a la corrida siguiente cinco informes de solo lectura: auditoría de props, auditoría de titulares (incluye `a2_compare` y `a2_tracking`), informe de rendimiento, *market gate* y fotos.
- Las cuotas, la exportación, la persistencia del estado y la publicación se ejecutan siempre.

**Temporizador.** El último disparo pasa de T−13 a **T−10**, no a T−8:
- Con ventanas activas, cada pronóstico tarda unos 45 s, y T−10 deja margen para que A2 congele antes del inicio.
- T−10 sigue cayendo dentro de la ventana 15M.

**Qué no cambia:**
- El modelo y las marcas de tiempo: cada snapshot conserva su hora real.
- Los criterios prerregistrados.
- El orden de los shadows se aplica en todas las corridas, para que los modelos en comparación congelen lo más cerca posible del Champion.

**Verificación hasta ahora:**
- Tests en GitHub: OK (5 nuevos en `tests/test_v42_fast_path.py`).
- Corrida normal `47537295830`:
  - `urgent=false`;
  - orden nuevo aplicado;
  - tiempos por modelo registrados (`timing_s`; 3.5 s por modelo sin ventanas, 11.9 s la liquidación);
  - corrida terminada con éxito.
- **Todavía no se ejecutó una corrida urgente real.** La primera será hacia las 00:20 UTC del 6 dic, para el partido de las 00:30. Debe comprobarse que el Champion y A2 congelen antes del inicio.
