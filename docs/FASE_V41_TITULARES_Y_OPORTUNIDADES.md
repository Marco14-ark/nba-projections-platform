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
