# V22: confiabilidad, liquidaciones permanentes y cuotas faltantes

## 1. Líneas faltantes de NOP @ SAC (0022600318)

Esto se determinó con los logs reales de GitHub Actions y el diagnóstico gratuito `/events`, que cuesta 0 créditos.

- **Identificación:** el partido está bien identificado. Nuestra hora de inicio es 03:00Z del 1 de diciembre. The Odds API lo lista como "New Orleans Pelicans @ Sacramento Kings" con inicio a las **03:10Z** (+10 min). El resto de la jornada también aparece entre 10 y 12 minutos después de la hora programada.
- **Causa:** `odds_cycle.py` pedía las cuotas con `commenceTimeFrom` y `commenceTimeTo` a ±5 minutos de nuestra hora de inicio.
  - 00:42Z: la ventana fue 00:55–03:05 y el evento de las 03:10 quedó fuera.
  - 01:50Z y 02:34Z: NOP @ SAC era el único partido pendiente, así que la ventana fue 02:55–03:05. Resultado: 0 eventos y 0 créditos (`cost 0, events 0`).
  - No hubo rechazos, problemas de presupuesto ni jugadores mal asignados. Simplemente nunca se pidió.
- **Corrección:** la ventana ahora tiene ±90 minutos. El costo de las líneas de juego no depende de cuántos eventos devuelva la consulta. Cada ciclo además registra, por partido, si The Odds API lo lista, a qué hora y si coincide (`odds_status.json → coverage`).
- **Resultado:** a las 02:42Z se capturaron **653 cuotas de player props** de NOP @ SAC (PTS, REB, AST, 3PM, PRA) por 5 créditos, sin jugadores sin identificar. Las líneas de juego no alcanzaron a pedirse: la consulta vacía de las 02:34Z contaba como "reciente", y para las 02:51Z el partido ya estaba a menos de 10 minutos del inicio. Corregido: una consulta vacía o solo de props ya no aplaza la de líneas de juego.
- **Segundo defecto:** `settle_pregame_evals.py` fallaba en cada ciclo con `truth value of an array` al construir el resumen. Las liquidaciones se guardaban, pero la página mostraba 0. Corregido: ya hay 2,256 lados liquidados de 4 partidos del 29 de noviembre.

## 2. Completitud de datos (`nba_platform/core/completeness.py`)

Cada partido final se clasifica en uno de cuatro niveles:

| Nivel | Contenido | Sirve para |
|---|---|---|
| `SCORE_ONLY` | Solo el marcador | Liquidar Game Markets y el modelo de márgenes |
| `PLAYER_BOX_COMPLETE` | Box individual | Liquidar Player Props |
| `GAME_STATS_COMPLETE` | Box, posesiones y periodos | Ritmo y eficiencia |
| `INCOMPLETE` | Ni siquiera marcador | Nada |

Cada cálculo declara los campos que necesita (`REQUIRES`):

- **Ritmo y eficiencia:** posesiones y periodos.
- **Probabilidad de prórroga:** periodos. Antes se asumía `periods = 4` cuando faltaban.
- **Márgenes:** marcador.

Un partido incompleto se excluye solo de los cálculos que no puede soportar. Antes de cada simulación, `check_inputs()` rechaza NaN, infinitos, minutos negativos o con total incorrecto, ritmo inválido y minutos de juego inválidos, e indica cuál dato falló.

El Champion produce una salida idéntica byte a byte con datos completos: se comparó el hash de una liga sintética antes y después.

## 3. Monitoreo y recuperación

- **`scripts/ci/health.py`** se ejecuta en cada ciclo y detecta:
  - fallos del Champion, crítico desde el segundo consecutivo;
  - shadows funcionando mientras el Champion falla;
  - errores de Monte Carlo;
  - partidos sin predicción;
  - ventanas sin evaluar;
  - lesiones oficiales sin incorporar (un intento fallido no cuenta);
  - pasos obligatorios fallidos;
  - ciclos omitidos;
  - liquidaciones atascadas.
- Una ventana perdida después del inicio queda como incidente en `data/live/incidents.jsonl` (append-only). Se conserva el último snapshot auténtico y nunca se reconstruye nada.
- **Alertas gratuitas:** se abre o actualiza un issue de GitHub con la etiqueta `nba-alert`, y GitHub te avisa por correo. Se cierra solo cuando vuelve a estar sano. Si hay un fallo crítico, la ejecución queda en rojo, así que un fallo ya no se ve como una actualización exitosa.
- **`watchdog.yml`** se ejecuta cada hora por separado. Si GitHub se saltó los ciclos programados, relanza el ciclo. También alerta si el estado o la página llevan más de 2 horas sin guardarse.
- **Reintentos:**
  - un refresco fallido no consume la noticia de lesión, así que se reintenta en el siguiente ciclo;
  - las ventanas fallidas siguen pendientes;
  - las liquidaciones se recalculan en cada ciclo de forma idempotente.

## 4. Ledger permanente (`nba_platform/results/ledger.py`)

- **Ubicación:** tabla `ledger` en `data/odds/settlement_ledger.db`, cifrada en la rama `state`. Es inmutable: hay triggers que bloquean UPDATE y DELETE.
- **Contenido de cada fila:**
  - identidad: partido, jugador, mercado, línea, lado y casa;
  - predicción congelada: proyección, probabilidad, modelo, snapshot y su fecha;
  - cuota original: línea, precio, hora de captura, número de capturas y validación;
  - resultado: WIN, LOSS, PUSH o VOID, con su fuente verificable;
  - evaluación: error de proyección, Brier, retorno hipotético y diferencia contra no-vig.
- **ID estable:** sha256 de partido, proveedor, casa, mercado, lado, jugador, línea, primera captura y modelo. Repetir un ciclo nunca duplica filas.
- **Correcciones:** se agrega una revisión nueva enlazada (`supersedes`) en lugar de editar la fila.
- **Varias capturas** de la misma línea cuentan como una sola observación (`n_captures`). La decisión es la primera captura previa al inicio.
- **Atomicidad:** todo se guarda en una sola transacción. Si el runner se interrumpe a medio guardado, no se escribe nada y el siguiente ciclo lo rehace.
- **Copia permanente:** la rama `ledger` es append-only y nunca se fuerza con push. Cada ciclo agrega un archivo cifrado nuevo y ninguno se modifica. Si se pierde el estado, se restaura automáticamente desde ahí. El primer archivo es `entries/2026-12-01/46563509922.jsonl.gz.enc`, con 2,256 filas.

## 5. Fuentes para conseguir props VALID

- **Lo que bloquea VALID:** `A_STATS_INCOMPLETE`. Las tasas del modelo, como posesiones en cancha y tiros por zona, salen del play-by-play oficial. cdn.nba.com responde 403 desde GitHub, y no se evade el bloqueo.
- **Highlightly:** da el box individual verificado (29 de 30 partidos exactos), pero no trae posesiones, datos en cancha ni titulares (`starter` llega vacío). Se usa para liquidar, no para el modelo, porque eso exigiría imputar datos.
- **Titulares oficiales previos al partido:** ninguna fuente autorizada y gratuita que funcione en la nube los publica.
- **API-Sports (NBA):** es una posible segunda fuente de box para verificar Highlightly. Necesita su propia llave gratuita y no se verificó en esta fase.

## 6. Pendiente

- Props VALID: se necesita una fuente autorizada de play-by-play o de estadísticas con posesiones para la nube.
- Team Totals: se agregaron a la consulta por evento como sexto mercado en prioridad, dentro de la misma cuota diaria.
