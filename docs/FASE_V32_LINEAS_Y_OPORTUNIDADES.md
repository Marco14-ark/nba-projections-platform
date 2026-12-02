# V32: líneas automáticas y causas de los errores ofensivos

Estado al 2 dic 2026. El Champion, sus fórmulas, las probabilidades y los snapshots no cambiaron. No se creó ningún modelo y nada se promovió.

## A. Disponibilidad de líneas

### A1. Qué hace la plataforma NFL y qué se puede reutilizar

| NFL (ZonaMatchup, Cloudflare) | ¿Sirve en NBA? |
|---|---|
| **ESPN core `propBets`:** líneas de DraftKings sin precio Over/Under. La consulta el navegador del visitante, porque desde los Workers devolvió 403. | **No se reutiliza.** En NBA (V14, V15 y V27) se descartó: los términos de ESPN no autorizan el acceso automatizado. Además, sin precios no se puede calcular Brier ni ROI, y una consulta desde el navegador no deja historial. |
| **Bovada:** feed público consultado desde el Worker, con caché de 15 minutos. | **No se reutiliza.** Ya existe en NBA, pero está desactivado desde V15: sus cláusulas 9.3 y 9.9 prohíben republicar su contenido sin permiso escrito. |
| **odds-api.io** con la clave del usuario. | No aplica. NBA usa The Odds API, cuyos términos permiten mostrar las líneas en un sitio web. |
| **Ideas reutilizadas:** cachear en el servidor (nunca consultar cuando alguien abre la página), guardar capturas inmutables y conservar la última válida si la fuente falla, separar línea, precio y hora de captura, y emparejar jugador y partido de forma estricta. | **Sí.** NBA ya lo hacía (historial append-only y cifrado, emparejamiento estricto). V32 agrega la hora de la última verificación y los estados ACTUAL y ANTERIOR. |

### A2. Auditoría de The Odds API (plan gratuito: 500 créditos al mes)

- **Créditos:** según el contador del proveedor, quedaban 468 de 500 el 2 dic (32 usados en diciembre). En noviembre se gastaron unos 208, del 28 al 30.
- **Costo:**
  - Mercados de partido de todos los juegos (ML, spread y total, 9 casas): 3 créditos por consulta.
  - Props: 1 crédito por mercado y por partido.
  - Marcadores finales: 2 créditos por noche.
- **Cobertura antes del inicio:**

| Día (ET) | Partidos | Con mercados de partido | Con props | Mercados de props |
|---|---|---|---|---|
| 28 nov | 5 | 4 | 4 | PTS |
| 29 nov | 10 | 9 | 5 | PTS, REB, AST, 3PM, PRA y combinados |
| 30 nov | 7 | 6 | 7 | Todos |
| 1 dic | 8 | 6 | 6 | Solo PTS |

- **Identificación:** 0 líneas de jugador sin emparejar.
- **Momento de captura:** las props se compran dentro de los últimos 150 minutos antes del inicio (en la práctica, entre 17 y 149 minutos).
- **Por qué faltaban líneas:**
  1. Los mercados de partido se volvían a comprar a lo largo del día. El 30 nov hubo 17 consultas que gastaron 48 créditos.
  2. El presupuesto diario se repartía por día UTC y en partes iguales. Los partidos de la noche anterior consumían la cuota del día siguiente, y un día con 11 partidos recibía lo mismo que uno con 3.
  3. El 2 dic (11 partidos), la regla anterior ya no dejaba créditos para ninguna prop.

### A3. Nueva regla de captura (`scripts/odds_cycle.py`, `nba_platform/odds/budget.py`)

- **Presupuesto por día de juego en hora del Este y proporcional a los partidos:**
  - Los créditos del mes se dividen entre los partidos que quedan.
  - Ese denominador nunca baja de 6.5 partidos por día, para que un calendario incompleto no infle la cuota.
  - El contador del proveedor es el límite duro.
- **Prioridad dentro del día:**
  1. PTS de todos los partidos. Se reservan los créditos de los partidos que aún no empiezan.
  2. Un solo barrido de mercados de partido al día, cuando falten 4 horas o menos para el primer partido (3 créditos).
  3. Mercados extra con el sobrante, en este orden: REB, AST, 3PM, PRA, combinados y team totals. Si el sobrante no alcanza para todos, se le da un mercado más a una parte del lote.
- **Las props de cada partido se compran una vez,** dentro de los 150 minutos previos al inicio.
- **La página nunca consulta la API;** la consulta solo la hace el ciclo en la nube.
- **Prueba en seco con el estado real del 2 dic:** cuota de 21.9 créditos para 11 partidos (la regla anterior daba 12.8). Alcanza para PTS en los 11 partidos, más los mercados de partido y REB para parte de ellos.
- **Presupuesto del mes:**
  - Marcadores nocturnos: unos 52 créditos.
  - PTS de todos los partidos: unos 190.
  - Mercados de partido: unos 90.
  - Quedan unos 60 a 80 para mercados extra.

**Limitación honesta:** con 500 créditos no se pueden mantener todos los mercados de todos los partidos. Cubrir PTS, REB, AST, 3PM y PRA en todos costaría unos 1,000 créditos al mes. Las líneas se capturan una vez por partido y no se siguen sus movimientos.

### A4. Estados de las líneas

| Estado | Significado |
|---|---|
| **ACTUAL** | Línea verificada en las últimas 2 horas. |
| **ANTERIOR** | Última línea real capturada; puede estar desactualizada. En partidos ya iniciados: "última antes del inicio" o "cierre verificado". |
| **NO DISPONIBLE** | Nunca se obtuvo una línea válida. |

- Como las cotizaciones solo se guardan cuando cambian, la nueva tabla append-only `odds_checks` registra cada vez que se revisó un par (evento, mercado). Así, una línea que no cambió puede mostrarse como verificada en esa hora.
- **Una línea ANTERIOR nunca respalda una señal de valor** (bloqueo `LINE_NOT_CURRENT`). Sus probabilidades sí se muestran.
- El historial no se sobrescribe: cotizaciones, consultas y verificaciones son append-only.

### A5. Página

**Todas las props › Líneas reales** muestra una fila por jugador y mercado. Por defecto es la línea con los precios más equilibrados, indicando cuántas casas más la ofrecen. Al elegir una casa, se muestra su propia línea.

- **Columnas:** jugador y equipo, partido y hora, mercado, proyección propia, línea, P(Over) y P(Under) con sus precios, casa, captura y verificación, estado de la línea y calidad de la proyección (VALID, CAUTION o No vigente).
- **Filtros:** partido, mercado, casa y jugador.
- **Orden:** primero la rotación principal y los que más minutos tienen proyectados. Los secundarios con línea real nunca se ocultan.
- Las probabilidades son las del modelo, sin ajustarlas al mercado.

### A6. Datos públicos y privados (C3)

- **El repositorio no bloqueó nada.** El 2 dic, la verificación de seguridad de mi herramienta frenó un `git push` porque un documento incluía líneas de casas jugador por jugador.
- **The Odds API (revisión de V13):**
  - Prohíbe redistribuir sus datos como volcados, bases de datos o archivos descargables, y revenderlos como feed.
  - Permite mostrarlos dentro de una aplicación con valor propio, como esta página.
- **Puede ser público:** lo que muestra la página para cada partido, y los agregados (aciertos, Brier, ROI y calibración).
- **Debe quedar privado:**
  - El historial completo de cotizaciones: está cifrado en la rama `state`.
  - Las tablas de líneas por jugador en documentos o archivos del repositorio.
  - El detalle con líneas de `research-audit`: es un artefacto privado con retención de 14 días.
- **Historial de git:** las líneas que estuvieron en `docs/FASE_V30_TRES_MODELOS.md` se quitaron, pero siguen en commits anteriores. No se reescribió el historial; esa decisión es del dueño. Los snapshots y el ledger no se tocaron.

## B. Precisión del modelo

### B1. Comparación (sin cambios en la regla)

Sigue la evaluación prospectiva:

| | Champion | V14 | V15 |
|---|---|---|---|
| PTS MAE (5 partidos, 97 jugadores) | 4.30 | 4.26 | 4.29 |

- No hay diferencia concluyente. Se necesitan 30 partidos comunes.
- La página la actualiza en cada ciclo.

### B2. Los cinco errores grandes: qué se sabía antes del partido

| Jugador | Antes del partido | Qué pasó | Clasificación |
|---|---|---|---|
| Scottie Barnes (21.9 → 39) | Disponible, CORE, 35 minutos. Sin bajas nuevas en Toronto. | 32 FGA (proyectados 17.5), 38 minutos y eficiencia normal (1.17 pts por intento). | **Volumen de tiros.** El exceso de minutos aporta poco (+3); el resto es concentración de tiros. Es en parte varianza: un partido con 32 FGA está en la cola extrema de su historial. V14 lo mueve +1.2. |
| Klay Thompson (12.4 → 27) | ROTATION, 24.7 minutos. | 28 minutos, 16 3PA (proyectados 7.5) y 7 3PM. | **Volumen de triples más acierto alto.** No era predecible con la información pregame. |
| Toumani Camara (12.5 → 26) | CORE, 32.1 minutos. | 38 minutos (+6), 10 3PA y 6 3PM. | **Minutos y eficiencia.** Partido cerrado (margen 9) y racha de tiro. |
| Jordan Hawkins (4.7 → 18) | FRINGE, 10.3 minutos, P(DNP) 0.20. Ningún estado pregame. | 31 minutos. | **Minutos (rotación).** No hubo ausencias nuevas detectables antes del partido: las bajas oficiales ya estaban incorporadas. No se puede comprobar si el cambio vino del cuerpo técnico. |
| Ayo Dosunmu (19.1 → 6) | CORE, 36.2 minutos. | 37 minutos y 14 FGA (normal), pero 0 de 5 en triples (0.42 pts por intento). | **Eficiencia; variación aleatoria razonable.** No es evidencia de que el modelo esté mal. |

**Conclusión:** ni V14 ni V15 corrigen estos errores; solo mueven la proyección unas décimas. No se ajusta nada para explicar resultados extraordinarios.

### B3. Minutos y rotaciones (5 partidos evaluados)

- **Ausencias:** ningún jugador proyectado para 12 minutos o más se quedó sin jugar. Todas las bajas oficiales (OUT) se conocían e incorporaron antes del partido.
- **Pronósticos tardíos:** ningún pronóstico se publicó después del inicio. El último snapshot pregame se congeló entre 41 y 86 minutos antes.
- **Palizas:** ninguna. Los márgenes fueron de 5 a 10 puntos, con P(paliza) entre 0.42 y 0.48.
- **Minutos inesperados:** Hawkins (10.3 → 31) y Mohamed Diawara (4.8 → 18). No había un estado pregame que los anticipara.
- **Error de minutos por rol** (proyectados → reales):

| Rol | Minutos proyectados | Minutos reales |
|---|---|---|
| FRINGE | 9.1 | 13.2 |
| ROTATION | 22.0 | 23.0 |
| CORE | 32.0 | 32.5 |

- La subestimación de minutos se concentra en los suplentes de poca rotación.
- **Escenarios condicionales:** ya cubren a los jugadores en duda. No cubren cambios de rotación sin aviso, como el de Hawkins. Representarlos exigiría una incertidumbre de minutos más ancha para FRINGE, y eso es una propuesta de evaluación aislada, no un cambio.
- **Titularidad:** los boxes de Highlightly no traen quién fue titular, así que no se pudo medir si se proyectaron mal los titulares.

### B4. Volumen ofensivo (proyectado → real)

| Grupo | FGA | Uso (FGA + 0.44·FTA) | PTS |
|---|---|---|---|
| Top 30 por volumen | 16.2 → 20.3 | 18.9 → 22.7 | 22.3 → 23.8 |
| Rangos 31–100 | 12.9 → 13.5 | — | 16.7 → 18.1 |
| Resto | 6.4 → 6.5 | — | 8.15 → 7.84 |

- **Parte de los principales anotadores en los FGA del equipo:** 0.138 real frente a 0.116 proyectado.
- **Lectura:**
  - Hay poca concentración de tiros en las estrellas, pero en esta muestra la explica sobre todo Barnes.
  - Los jugadores de la parte baja de la rotación quedan apenas por encima de lo real.
  - La dirección coincide con lo que vio V29 en el histórico (uso de las estrellas 0.340 frente a 0.352 real).
- **Totales de los partidos** (suma de los jugadores evaluados, proyectado → real):
  - Muy cerca en 2 de 5 (219 → 217 y 208 → 198).
  - Con errores grandes en 3: Knicks–Bulls 215 → 240, Raptors–Rockets 206 → 233 y Hawks–Heat 225 → 205.
  - En esos tres partidos el error mueve a todos los jugadores en la misma dirección. Viene del ritmo y la eficiencia del partido, no del reparto de tiros.

### B5. Clasificación de los errores grandes

| Clase | Casos |
|---|---|
| Volumen de tiros | Barnes, Thompson |
| Minutos (rotación) | Hawkins, Camara (en parte) |
| Eficiencia o variación razonable | Dosunmu, Dyson Daniels (1 FGA en 35 minutos), Booker (6.5 FTA proyectados, 2 reales) |
| Error de información pregame | ninguno |
| Error de implementación | ninguno |
| Problema de datos | 0022600326 sin box verificado (C1) |

### B6. Sesgo Over/Under (73 props de PTS liquidadas)

| Grupo | Props | Over real | P(Over) media del modelo |
|---|---|---|---|
| Top 30 | 6 | 33% | 0.37 (el modelo acertó la dirección) |
| Rangos 31–100 | 23 | 65% | 0.49 |
| Resto | 44 | 50% | 0.51 |

- **Dónde está el problema:** la inclinación al Under falló sobre todo en el grupo intermedio, no en las estrellas.
- **Forma de la distribución:** la media queda +0.35 a +0.46 por encima de la mediana en todos los grupos (cola a la derecha). Por eso una proyección media por encima de la línea puede favorecer el Under.
- **Calibración:** en 12 de 44 casos con la media por encima de la línea se favoreció el Under. En 7 de ellos, la probabilidad Monte Carlo cruda daba Over y la calibración BETA_MKT invirtió el lado. En 5, la mediana ya estaba por debajo de la línea.
- **Minutos:** cuando los minutos reales quedaron 4 o más por debajo de lo proyectado, el Over salió solo 14% de las veces. Cuando quedaron 4 o más por encima, 54%.
- **Lo que no se hizo:**
  - No se fuerza un 50/50 ni se cambian probabilidades.
  - La tasa de acierto no es rentabilidad (el ROI es solo descriptivo).
  - Con 5 partidos no hay evidencia suficiente.
- **Propuesta de evaluación aislada (no aplicada):** comparar en paralelo la probabilidad cruda contra BETA_MKT en líneas reales prospectivas, por nivel de uso, durante 30 partidos.

## C. Integridad de datos

### C1. Cam Thomas (0022600326)

- **Diagnóstico:**
  - No existe ningún "Cam Thomas" en nuestro registro de jugadores. El único Thomas es Meleek Thomas.
  - Tampoco aparece en el roster del snapshot de Golden State–Utah (26 jugadores) ni en las plantillas oficiales que tenemos.
  - Highlightly lo reporta con minutos en ese partido.
- **Causa:** es un problema de registro o plantilla, no de mapeo de nombres. El jugador nunca entró a nuestros datos oficiales; probablemente es una incorporación reciente y nuestras plantillas oficiales dependen de la captura de nba.com, bloqueada desde la nube.
- **Qué se hizo:** no se inventó un identificador ni se relajó la verificación. El partido sigue en PENDING.
- **Cuándo se recupera:** cuando llegue el box oficial o la plantilla oficial lo incluya.
- **Efecto en los pronósticos:** el modelo tampoco proyectó a ese jugador, lo que afecta el reparto de minutos de su equipo.

### C2. Pronósticos tardíos

- Los partidos 0022600319 y 0022600320 no tienen V15 porque V15 se activó el 2 dic a las 00:08 UTC y esos partidos empezaron a las 00:00. Lo mismo pasó con V14, activado el 1 dic a las 23:50.
- **No es un fallo del calendario:** desde su activación, los tres modelos congelaron antes del inicio en todos los partidos.
- **Nuevo monitoreo:** la revisión de salud avisa (`SHADOW_NO_PREGAME_SNAPSHOT`) si V14 o V15 no tienen snapshot 60 minutos antes del inicio, y registra un incidente si el partido empieza sin él.
- No se reconstruyen pronósticos que faltaron.

## D. Pruebas

`tests/test_v32_odds_budget.py` cubre:
- cuota proporcional a los partidos y con un piso;
- prioridad PTS > mercados de partido > extras;
- un solo barrido de mercados de partido al día;
- mercados extra por partido;
- gasto del día sin la llamada de marcadores;
- contador del proveedor;
- estados ACTUAL y ANTERIOR;
- verificaciones append-only;
- alerta de shadow sin snapshot pregame.

Siguen vigentes las pruebas anteriores de emparejamiento estricto, cuotas posteriores al inicio, duplicados, snapshots pregame, coherencia de minutos y puntos, integridad de boxes oficiales y reproducción exacta de probabilidades (V30). En total pasan 300.
