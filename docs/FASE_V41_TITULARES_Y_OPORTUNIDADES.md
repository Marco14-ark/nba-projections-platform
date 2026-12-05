# V41: titulares, rotaciones y reparto de oportunidades

**Fuente:** auditoría `scripts/eval/v41_audit.py`, workflow `research-audit` (opción `v41`), corrida `46962954207`.

**Muestra:**
- Snapshots congelados del Champion (el último antes del inicio) de **127 partidos** entre el 14 nov y el 1 dic.
- **254 partidos-equipo** con titulares reales verificables: box oficial o quinteto post-partido de Highlightly, que coincidió en 40 de 40 casos con el oficial.

Es validación histórica sobre pronósticos reales congelados, no una mejora prospectiva. No se modificó el Champion, V14, V15 ni los snapshots.

## 1. Titulares (Champion)

| | Partidos-equipo | Titulares correctos | Quintetos exactos |
|---|---|---|---|
| Todos | 254 | **94.3%** | **194** (76%) |
| Sin quinteto confirmado (solo predicción) | 92 | **85.4%** | **38** (41%) |

- **Con quinteto oficial disponible, el acierto es de 99.3%.**
- **Causas de los errores en el último snapshot** (auditoría V23, que corre en cada ciclo):
  - 50 sin información nueva entre el snapshot y el inicio, es decir, decisiones del entrenador.
  - 20 por lesiones publicadas después del snapshot.
  - 6 por error de la fuente.
- **Jugadores más mal clasificados:**
  - Sam Hauser: 4 veces titular proyectado que salió de la banca.
  - Andrew Wiggins: 3.
  - Javonte Green: 1 titular falso y 2 omitidos.
  - Olivier-Maxence Prosper y Tristan da Silva: 2 titulares falsos cada uno.
  - Isaiah Stewart, Jabari Walker y Kyle Kuzma: 2 omitidos cada uno.
  - El patrón dominante es un **titular temporal que pierde el puesto** (Hauser, Wiggins, Prosper) cuando vuelve el titular habitual o el entrenador cambia el quinteto sin aviso previo.
- **Impacto de un error de titular** (V23):

| Tipo de error | Minutos (proyectado − real) | Puntos | Rebotes |
|---|---|---|---|
| Titular falso | +9.0 | +4.8 | +1.8 |
| Titular omitido | −9.2 | −3.6 | −2.1 |

## 2. Minutos de los suplentes de poca rotación: el sesgo de V40 era un artefacto

| Rol pregame | Proyectados | Jugaron | Sesgo si jugó | Sesgo contando a todos |
|---|---|---|---|---|
| CORE | 825 | 99.9% | +0.67 | +0.70 |
| ROTATION | 964 | 99.1% | −1.04 | −0.87 |
| FRINGE | 1,105 | **61%** | **−2.64** | **+0.23** |

- La proyección de un FRINGE es un valor esperado que incluye la probabilidad de no jugar.
- Comparar solo a los que jugaron selecciona a los que sí entraron, y por eso aparenta 3 a 4 minutos de menos.
- Contando a todos, el sesgo es prácticamente cero. **No se deben subir los minutos de los suplentes.**
- El sesgo real pequeño está en ROTATION: −0.9 minutos.

## 3. FGA de los principales anotadores (top 30 por volumen, 200 actuaciones)

| Concepto | Valor |
|---|---|
| Sesgo de FGA | **−1.61** (los −4.1 de V40 salían de solo 6 jugadores) |
| De ese sesgo, por minutos | −0.26 |
| De ese sesgo, por tasa de tiro por minuto | **−1.35** |
| Sesgo de minutos | −0.51 |
| FGA por 36 minutos, proyectado | 18.45 |
| FGA por 36 minutos, real | 19.82 |
| Titulares en ese grupo | 99.5% |
| Sesgo del total de FGA del equipo (254 partidos-equipo) | **+0.47** |

**Conclusión:** el volumen total del equipo está bien. Falla el **reparto**: a las estrellas les tocan menos tiros por minuto de los que toman, y al resto un poco más. No es un problema de titularidad ni de ritmo.

## 4. Experimentos (criterios fijados en el código antes de ver resultados)

| Experimento | Resultado | ¿Cumple el criterio? |
|---|---|---|
| **A1:** el quinteto del último partido, reemplazando a los no disponibles | Todos: −3.5 pp [−5.2, −1.6]. Sin confirmación: +2.2 pp [−1.1, +5.4] | **No** |
| **A2:** tasa de titularidad de los últimos 5 partidos, con pesos 0.8^k | Todos: −4.3 pp [−6.0, −2.7]. **Sin confirmación: +3.0 pp [+1.1, +5.0]**, 46 quintetos exactos contra 38 | **No en general.** Sí en el subconjunto sin quinteto confirmado, pero ese subconjunto no estaba prerregistrado |
| **B:** reparto de volumen (tasa por minuto reciente con encogimiento, volumen del equipo constante) | FGA del top 30: 3.77 → 3.46 (−0.30 [−0.55, −0.07]) y sesgo −1.61 → −0.27. FGA de todos: −0.039 [−0.078, +0.002]. PTS de todos: −0.026 [−0.077, +0.026]. **PTS del top 30: +0.12** (sesgo +0.31). Cobertura del 80% en PTS: 0.83 → 0.80 | **No:** ni PTS ni FGA de todos tienen el IC por debajo de 0 |
| **B_FREE:** B sin fijar el volumen del equipo | FGA de todos −0.042 [−0.081, −0.000]. PTS −0.032 [−0.084, +0.024] | **No** |
| **C:** A2 más B, moviendo minutos | Minutos de los titulares **+0.16 [+0.06, +0.26] (peor)**. PTS −0.020 | **No** |

**Lectura:**
- **A:** en general, el Champion es mejor porque usa los quintetos confirmados. Cuando no los hay, la regla de titularidades recientes (A2) acierta más.
- **B:** acierta mucho mejor los tiros de las estrellas. Pero subirles el volumen proyecta sus puntos de más: en los tiros extra, su eficiencia real es menor que la proyectada. Por eso los puntos no mejoran.
- **C:** al mover minutos por la titularidad, empeora los minutos de los titulares.

## 5. Página

- **Clases por jugador:** cada titular proyectado muestra **Titular confirmado** (quinteto oficial, con fuente y hora), **Titular probable** o **Titular incierto**, con el motivo:
  - estado en duda;
  - depende del escenario de lesiones;
  - sus titularidades recientes no lo ponen de titular;
  - Highlightly reporta otro titular.
- **Suplentes:** los que otra fuente pregame pone en el quinteto aparecen como «Suplente, posible titular».
- Un quinteto proyectado nunca se presenta como oficial, y las proyecciones publicadas no cambian.

## 6. Fuentes de titulares desde GitHub Actions

| Fuente | Estado |
|---|---|
| nba.com (boxscore pregame) | La fuente oficial. Responde 403 a la nube. |
| Highlightly `/lineups` | Funciona con la clave gratuita. Se publica como **reportado** (no oficial). Antes del inicio solo trajo el quinteto completo en 2 partidos, entre 1 y 7.5 minutos antes. Después del partido coincide en 40 de 40 con el oficial. |
| Otras fuentes gratuitas | No hay ninguna autorizada con quintetos confirmados antes del inicio (ver V27). |

Por eso la incertidumbre se comunica con las clases de arriba.

## 7. Recomendación

1. **Continuar prospectivamente con A2, solo en los partidos sin quinteto confirmado**, como shadow de titularidad.
   - Es el único resultado con IC por encima de 0, pero en un subconjunto no prerregistrado. Necesita confirmación prospectiva.
   - Criterio fijado desde ahora: +1 pp en titulares con IC por encima de 0 en 30 partidos sin confirmación, sin empeorar minutos ni PTS.
2. **No continuar B ni C tal cual.**
   - El reparto de tiros es el error correcto que hay que atacar, pero escalar los puntos con el volumen sobreestima la eficiencia de los tiros extra.
   - Antes de cualquier B2, hay que medir con datos pregame cómo cambia la eficiencia de un jugador según su volumen, y prerregistrarlo.
3. **No subir los minutos de los suplentes.** El sesgo era un efecto de selección.

## 8. Auditoría de `STACK_V16_A2_STARTERS` (3 dic 2026)

**Fuente:** `scripts/eval/a2_audit.py`, `research-audit` opción `a2_audit`, corrida `47073306174`.

### Revisión del código

| Riesgo | Qué hace A2 | Veredicto |
|---|---|---|
| Ausente vs. perdió la titularidad | Solo cuenta partidos en que el jugador estuvo activo (`active` = no INACTIVE). Una baja por lesión no cuenta como suplencia; un «no jugó por decisión técnica» sí. | Correcto |
| Sexto hombre vs. titular | La puntuación es la proporción de titularidades, no los minutos | Correcto |
| Reciente vs. confirmado | Un quinteto oficial de 5 disponibles se usa tal cual (`expected_starters`); A2 solo decide cuando no lo hay | Correcto |
| Lookahead | Los registros son de fechas estrictamente anteriores (`logs_before`, `game_date_et < d`). Guardia en la auditoría: 0 fechas con datos del mismo día o posteriores | Sin fuga |
| Titular temporal vs. habitual que regresa | Con peso 1.0, A2 descarta la lógica del Champion que condiciona a qué regulares faltan hoy. Riesgo teórico de empate entre los dos | Medido abajo: A2 comete **menos** errores de este tipo |
| Empates en el corte del quinteto | En 27 de 254 partidos-equipo (10.6%) las puntuaciones empatan en el 5.º lugar. El motor desempata por el orden de la lista; la regla offline de V41 desempataba por minutos proyectados | Diferencia documentada. **No se cambia el shadow ni el criterio**: el criterio de `a2_compare.py` se definió sobre el shadow tal como está |

### Unidad de observación

- **El mínimo de 30 es de partidos NBA**, no de partidos-equipo: `a2_compare.py` exige `games >= 30`, con los partidos distintos.
- **Los intervalos se agrupan por partido NBA:** los 10 titulares de un partido, de los dos equipos, forman una sola unidad del bootstrap.

### Comparación Champion vs V11 vs A2

**1. Prospectivo, con los snapshots congelados de cada modelo:** **0 partidos todavía.**
- A2 congeló su primer snapshot el 2 dic a las 21:03 UTC.
- Los partidos del 2 dic aún no tienen titulares verificados.
- Estado: PENDING.

**2. Repetición con las mismas entradas pregame:** 127 partidos, 254 partidos-equipo, sin quinteto confirmado.

| | Titulares acertados | Quintetos exactos | Δ vs Champion (IC 95% por partido) |
|---|---|---|---|
| Champion | 87.7% | 120 | — |
| V11 | 89.3% | 132 | +1.6 pp [+0.6, +2.4] |
| A2 | 89.8% | 139 | +2.1 pp [+0.8, +3.3] |

- **Advertencia:** son los mismos partidos con los que V41 encontró A2. Es una muestra **dentro de la muestra**, no evidencia independiente. V11, en cambio, se definió antes (V23).
- Minutos y puntos solo pueden compararse con los snapshots congelados (parte 1), así que siguen en PENDING.

**Errores por clase (repetición):**

| Clase | Champion | V11 | A2 |
|---|---|---|---|
| Titular que regresa vs. temporal (falsos + omitidos) | 49 | 36 | **26** |
| Titular falso sin causa visible (decisión técnica) | 84 | 74 | **65** |
| Titular falso que no jugó (lesión o baja de último momento) | 15 | 13 | 20 |
| Cambio de rol: titular nuevo omitido | 83 | 92 | 94 |
| Cambio de rol: titular habitual degradado | 27 | 30 | 31 |
| Sexto hombre tratado como titular | 4 | 0 | 0 |

**Lectura:**
- A2 **no** confunde más a los titulares temporales con los habituales: comete la mitad de esos errores que el Champion.
- Tampoco confunde sextos hombres.
- Su debilidad es la esperada de una regla basada en titularidades recientes: no anticipa a un jugador que entra al quinteto por primera vez (cambio de rol).

### Conclusión

- No hay cambio de criterios, promoción ni cambio al Champion.
- La mejora de A2 en la repetición es real pero dentro de la muestra.
- La respuesta definitiva la da `data/a2_compare.json`: 30 partidos NBA prospectivos sin quinteto confirmado, con el criterio prerregistrado.

## 9. Seguimiento de A2 (3 dic 2026, 21:25 UTC)

**Fuente:** `scripts/eval/a2_followup.py`, `research-audit` opción `a2_followup`, corrida `47206370595`.
- El seguimiento descriptivo se publica en cada ciclo como `data/a2_tracking.json`, con una tarjeta en Análisis avanzado.
- El único veredicto sigue siendo `a2_compare.json`. No se modificaron A2, su criterio, el Champion, V11 ni los snapshots.

### 9.1 Verificación de la evaluación

**Numeradores y denominadores.** Un quinteto exacto es por **partido-equipo**, así que cada partido NBA aporta dos. Los «139 quintetos» de la sección 8 eran 139 de **254** partidos-equipo (127 partidos), no de 127 partidos. Repetición recalculada hoy:

| Período | Partidos NBA | Partidos-equipo | Puestos de titular | Champion | V11 | A2 |
|---|---|---|---|---|---|---|
| Descubrimiento (14 nov – 1 dic) | 128 | 256 | 1,280 | 1,124 (87.8%) · 122 quintetos | 1,144 (89.4%) · 134 | 1,150 (89.8%) · 141 |
| Fuera de muestra (desde 2 dic) | 11 | 22 | 110 | 94 (85.5%) · 7 | 96 (87.3%) · 9 | 93 (84.5%) · 8 |

- Hay un partido más que en la sección 8: un resultado del 1 dic se liquidó después de esa corrida.
- **La repetición reproduce exactamente los snapshots congelados del 2 dic** (94, 96 y 93 aciertos en ambos). Así se comprueba que la repetición usa las mismas entradas que el shadow.
- En la repetición se ignoran a propósito los quintetos confirmados, para medir solo la predicción. Por eso son 256 partidos-equipo y no los 92 «sin confirmación» de la sección 1.

**Unidad.** El mínimo de 30 es de partidos NBA distintos (`games >= 30` en `a2_compare.py`). El bootstrap remuestrea partidos NBA, de modo que los 10 titulares y todos los jugadores de un partido forman una sola unidad.

**Por qué había 0 partidos.** No era un problema de alineaciones ni de procesamiento: los partidos del 2 dic **todavía no se habían liquidado** cuando corrió la auditoría. Hoy los 11 están evaluados, con 0 pendientes y 0 excluidos. El inventario de cada ciclo clasifica cada partido así:
- `EVALUATED`.
- `PENDING`: sin titulares reales o sin box todavía, hasta 36 h después del inicio.
- `EXCLUDED`: falta un snapshot pregame de algún modelo, o no hay resultado tras 36 h.

### 9.2 Progreso prospectivo (11 partidos, 22 partidos-equipo, ninguno con quinteto confirmado)

| Métrica | Champion | V11 | A2 |
|---|---|---|---|
| Titulares acertados | 94/110 (85.5%) | 96/110 (87.3%), +1.8 pp [0.0, +4.6] | 93/110 (84.5%), −0.9 pp [−6.4, +4.5] |
| Quintetos exactos (de 22) | 7 | 9 | 8 |
| Error medio MIN (228 actuaciones) | 4.79 | 4.93 (+0.13 [−0.11, +0.33]) | 5.05 (**+0.26 [−0.01, +0.51]**) |
| Error medio FGA | 2.69 | 2.72 | 2.72 |
| Error medio 3PA | 1.73 | 1.72 | 1.71 |
| Error medio FTA | 1.57 | 1.57 | 1.57 |
| Error medio PTS | 4.63 | 4.68 (+0.05) | 4.71 (+0.08 [−0.04, +0.20]) |
| Cobertura del intervalo del 80%, MIN / PTS | 0.83 / 0.83 | 0.82 / 0.81 | 0.80 / 0.81 |
| P(no juega): Brier | 0.0953 | 0.0951 | 0.1028 |

- **Estado:** PENDING, faltan 19 partidos NBA.
- Con 11 partidos, A2 **no** mejora: está ligeramente peor en titulares y en minutos, aunque sin diferencia significativa.
- Si los minutos siguen así, A2 no cumpliría la condición de no empeorar (límite superior ≤ +0.10).
- **Calibración de P(no juega), en los tres modelos:** la franja de 0.3 a 0.6 predice 0.43 y se observa 0.65. Subestiman las bajas.

### 9.3 Errores de A2 y qué se sabía antes del inicio

Solo se usan registros con hora anterior al inicio: reporte oficial de lesiones, quinteto pregame de Highlightly, quinteto confirmado y el partido anterior en los registros. El box final solo indica cuál predicción falló.

**Prospectivo, 2 dic (34 errores de A2):**

| Clase | Casos | Con alguna señal antes del inicio |
|---|---|---|
| Cambio del entrenador | 23 | 0 |
| Suplente importante que inicia (Ware, K. Williams, Shead, Gillespie, Strus) | 5 | 0 |
| Primera titularidad (Wiseman, Maluach, Sanders, Beringer) | 4 | 0 |
| Baja de última hora (McCullar, Pickett) | 2 | 0. Ninguno estaba en el reporte oficial |
| Regreso de lesión | 0 | — |

**Error más importante, de diseño:**
- 7 de los 17 titulares falsos de A2 no tenían **ninguna titularidad** en sus últimos 5 partidos activos: Jackson-Davis, McCullar, Kennard, Raynaud, Dunn, Pickett y Lyles.
- Con peso 1.0, A2 da puntuación 0 a todos los jugadores sin titularidades recientes. Cuando un equipo no tiene cinco disponibles que hayan sido titulares, los puestos restantes se llenan por **orden de lista** (el empate de la sección 8), no por minutos.
- La regla de V41 desempataba por minutos proyectados; el shadow no lo hace.
- No se cambia: el criterio se prerregistró sobre el shadow. Queda como hipótesis para una regla futura, que tendría que prerregistrarse aparte.

**Repetición (14 nov – 2 dic, 294 errores de A2):**

| Clase | Casos | Señal antes del inicio | Cuál |
|---|---|---|---|
| Cambio del entrenador | 186 | 102 | Quinteto confirmado 99 (cuando nba.com era accesible) · reporte lo da disponible 3 |
| Suplente importante inicia | 41 | 24 | Quinteto confirmado 24 |
| Primera titularidad | 41 | 22 | Quinteto confirmado 22 |
| Baja de última hora | 22 | 15 | Reporte oficial **después** del snapshot 8 · antes 2 · confirmado 5 |
| Regreso de lesión | 4 | 4 | Confirmado 4 · reporte 1 · faltó el partido anterior 1 |

**Lectura:**
- La única fuente que anticipa los cambios de rol es el **quinteto oficial confirmado**, y hoy nba.com rechaza a GitHub Actions (403).
- Sin esa fuente, ningún dato gratuito anticipa los cambios del entrenador.
- Las bajas de última hora sí aparecen a menudo en el reporte oficial, pero **después** del último snapshot. Mediana del último snapshot antes del inicio: 53 a 59 minutos; mínimo, 16.

### 9.4 Fuentes gratuitas y compatibles (desde GitHub Actions)

| Fuente | Quintetos confirmados | Lesiones | Estado |
|---|---|---|---|
| nba.com (box pregame / quintetos) | Sí (oficial) | — | **403** desde la nube. Inutilizable |
| Reporte oficial de lesiones (PDF) | No | Sí, cada 15 min | **Funciona**, ya integrado (bajas y dudas) |
| Highlightly `/lineups` | Reportado, no oficial | No | Desde el 2 dic: reporte pregame en 22 de 22 partidos-equipo, pero **0 con quinteto completo identificado** |
| API-Sports (plan gratis) | No | No | Solo box. No aporta titulares |
| balldontlie | Sí (de pago) | Sí (de pago) | No gratuito |
| ESPN, RotoWire y similares | — | — | Sus términos no permiten la captura automatizada |

Ningún titular probable se presenta como confirmado. Las clases de la página siguen siendo Titular confirmado / probable / incierto.

### 9.5 Investigación independiente: R_STREAK (no integrada)

- **Regla:** primero los disponibles que fueron titulares en los dos últimos partidos del equipo; después, el resto por puntuación A2. Se fijó por escrito antes de correrla.

| | Partidos NBA | R_STREAK vs A2 |
|---|---|---|
| Descubrimiento | 128 | −0.16 pp [−0.63, +0.31] |
| Fuera de muestra | 11 | +0.9 pp [0.0, +2.7] |
| Total | 139 | −0.07 pp [−0.50, +0.36] |

- **Veredicto: INSUFFICIENT**, y en la muestra grande no aporta nada. **No justifica un shadow**: no resuelve el problema real, que son los cambios sin señal pregame.
- Un problema nuevo que sí justificaría investigar: el **desempate por minutos cuando faltan titulares recientes**. Debe prerregistrarse antes de evaluarlo.

### 9.6 Situación

- A2 sigue en shadow. Su ventaja de la repetición viene del período de descubrimiento; fuera de muestra (11 partidos) no aparece.
- Sin fuentes de quintetos confirmados, el techo realista para predecir titulares está en las señales de lesiones: hacen falta snapshots más cerca del inicio, no otra regla de titularidades.
- No se promueve nada.

## 10. Orden de lista, disponibilidad e impacto en las proyecciones (5 dic 2026)

**Fuente:** `scripts/eval/a2_tiebreak.py`, `research-audit` opción `a2_tiebreak`, corrida `47533380073`.
- Investigación independiente: no se cambió A2 ni su criterio, y no se creó ningún shadow.
- 0 fechas con datos del mismo día o posteriores.

### 10.1 Publicación y progreso

- **Ciclo `47209431520`:** terminó con éxito.
- **Página pública:** la tarjeta «Titulares: Champion vs V11 vs A2» aparece dentro de *Advanced Analysis* (Resultados) con datos del 5 dic, 14:35 UTC.
- **Inventario:** 15 partidos evaluados; 1 pendiente (UTA@POR del 3 dic, sin box por jugador todavía); 0 excluidos.
- **Criterio prerregistrado (`a2_compare`):** cuenta 16 partidos, porque para los titulares le basta el quinteto real sin box. Estado PENDING, faltan 14.
  - Titulares: A2 −1.25 pp [−5.0, +3.1].
  - Minutos: **+0.29 [+0.06, +0.51]**. Hoy no cumpliría la condición de no empeorar.
- **Calendario:** el 3 y el 4 dic hubo solo 3 y 2 partidos. Lo confirman The Odds API y Highlightly, con 0 partidos sin programar.

### 10.2 Por qué A2 elige jugadores sin titularidades recientes

1. **La puntuación de A2 es solo la tasa reciente.** Con `start_recent_weight = 1.0`, la puntuación es la tasa de titularidades de los últimos 5 partidos activos, con pesos 0.8^k. Así se pierden las dos partes del Champion que eligen al reemplazo:
   - la condición sobre partidos en que faltaban los mismos titulares regulares;
   - la similitud de posición ponderada por minutos.
2. **Empate en 0.** Todo disponible sin titularidades recientes puntúa exactamente 0.
3. **Desempate arbitrario.** `expected_starters()` ordena de forma estable: los empatados conservan **el orden del roster**, que no tiene sentido deportivo.

**Repetición, 144 partidos y 288 partidos-equipo:**
- A2 tuvo que llenar puestos con jugadores de puntuación 0 en **18 partidos-equipo** (6.3%): 25 elegidos, de los que **solo 6 fueron titulares reales** (24%).
- En esos mismos puestos, desempatar por la puntuación del Champion acierta 12 de 25.
- Empates en el corte: 18 en cero y 13 con puntuación positiva.

### 10.3 Alternativas (repetición con las mismas entradas pregame)

Antes de correrlas se declaró como candidata principal **TB_CHAMP**.

| Regla | Total (144 partidos) | Descubrimiento (128) | Fuera de muestra (16) |
|---|---|---|---|
| Champion | −1.67 pp [−2.92, −0.42] | −2.03 | +1.25 [−3.1, +5.6] |
| V11 | −0.14 [−1.18, +0.83] | −0.47 | +2.50 [−0.6, +6.3] |
| **A2 (referencia)** | 89.6%, 156 quintetos | 89.8% | 87.5% |
| **TB_CHAMP:** A2, desempate por la puntuación del Champion | +0.42 [−0.07, +0.97] | +0.16 | +2.50 [0.0, +5.6] |
| **TB_MIN:** A2, desempate por los minutos proyectados congelados | **+0.76 [+0.21, +1.32]**, 162 quintetos | +0.55 [+0.08, +1.02] | +2.50 [0.0, +5.6] |
| BLEND 0.5 / 0.7 / 0.9 | +0.07 / +0.07 / +0.49 | −0.23 / −0.31 / +0.23 | +2.5 / +3.1 / +2.5 |

Las cifras son la diferencia contra A2, con IC 95% agrupado por partido NBA.

- **Estado de todas:** INSUFFICIENT (16 de 30 partidos fuera de muestra).
- **La más prometedora es TB_MIN.** Es la única con IC por encima de 0 en el total y en el descubrimiento, y es la regla que V41 probó offline.
- **Advertencia:** el descubrimiento es dentro de la muestra para A2. TB_CHAMP (la declarada) va en la misma dirección, con menos efecto.
- **Las mezclas no son consistentes:** BLEND 0.7 gana fuera de muestra y pierde en el descubrimiento.

### 10.4 Disponibilidad de los titulares proyectados (snapshots congelados desde el 2 dic, 160 por modelo)

| | Champion | V11 | A2 |
|---|---|---|---|
| Fuera de la lista de disponibles, u OUT en el snapshot | 0 | 0 | 0 |
| En duda en el snapshot | 1 | 1 | 1 |
| OUT o DOUBTFUL publicado después del snapshot y antes del inicio | 0 | 0 | 0 |
| Con menos de 10 min de media en sus últimos 10 partidos | 2 | 2 | **4** |
| Sin titularidades en sus últimos 5 | 8 | 7 | 7 |

- Ningún modelo eligió a un jugador que se supiera ausente.
- Las dos bajas reales de A2 (McCullar y Pickett) eran jugadores de fondo de banca, con 0.0 y 1.1 min de media, y **no figuraban en el reporte oficial**. Las eligió el desempate por orden de lista, no un error de disponibilidad.
- El conteo «no jugó» de la auditoría incluye el partido UTA@POR, que aún no tiene box por jugador. Por eso esa columna no se usa.

**Cambios de rol sin información posterior al inicio:**
- **Regresos:** ya los capta la tasa reciente, que solo cuenta partidos activos (4 errores en 294).
- **Primeras titularidades y suplentes que pasan a iniciar:** el dato decisivo es quién falta hoy y quién lo reemplazó antes. Es justo lo que A2 descarta y TB_CHAMP/TB_MIN recuperan en los empates.
- **Decisiones del entrenador sin aviso:** no las anticipa ninguna fuente gratuita accesible (sección 9.4).

### 10.5 Impacto de los errores de titularidad en las proyecciones

Champion, snapshots congelados desde el 14 nov, sin quinteto confirmado: 1,551 actuaciones.

| Mercado | Parte del error absoluto total por errores de titular | Titular falso: sesgo | Titular omitido: sesgo | Titular falso: error medio / parte por minutos / con minutos exactos |
|---|---|---|---|---|
| MIN | **18.6%** | +7.2 | −8.8 | 8.2 |
| FGA | 14.5% | +2.6 | −2.6 | 3.66 / 2.69 / 1.95 |
| 3PA | 13.2% | +1.1 | −1.2 | 1.75 / 1.19 / 1.20 |
| FTA | 10.2% | +0.7 | −0.1 | 1.49 / 0.78 / 1.10 |
| PTS | **12.8%** | +3.2 | −3.0 | 5.18 / 3.48 / 2.91 |
| REB | 15.3% | +1.2 | −1.5 | 2.51 / 1.50 / 1.53 |
| AST | 12.5% | +0.5 | −0.9 | 1.36 / 0.76 / 1.02 |

- **Contando también los partidos con quinteto confirmado (3,612 actuaciones):** los errores de titular explican solo el 9% del error de MIN y el 6% del de PTS.
- **El resto (81 a 87%) es distribución de minutos y tasa por minuto en jugadores bien clasificados.** Error medio de MIN: 3.9 en titulares acertados y 5.0 en suplentes acertados.
- **Prospectivo:** los errores de titular son el 19% del error de MIN de A2 (Champion 15%) y el 13.6% del de PTS (Champion 9.7%). El error medio de MIN de los titulares falsos de A2 es 8.7 (Champion 5.4), porque los suyos son jugadores de fondo de banca. Esto explica su +0.28 en minutos y +0.10 en PTS.

### 10.6 Qué hacer al llegar a 30 partidos

1. **Aplicar `a2_compare` tal cual.**
   - Si A2 no cumple (hoy falla minutos), se registra como DOES_NOT_MEET_CRITERIA y no se promueve.
   - Si cumple, se pide autorización: nada se promueve solo.
2. **Prerregistrar un único shadow nuevo, A2 + desempate por minutos proyectados (TB_MIN).**
   - Problema nuevo que resuelve: el relleno por orden de lista.
   - Criterio y muestra propios, desde su creación. Los partidos ya vistos no cuentan.
   - Para crearlo hace falta tu aprobación.
3. **Prioridades fuera de la titularidad:**
   - Minutos de los jugadores bien clasificados, donde está más del 80% del error.
   - Calibración de P(no juega), que se subestima en la franja de 0.3 a 0.6.
   - Un snapshot más cerca del inicio para las bajas de último momento.
