# V13 — Sportsbook integration, Player Props y Game Markets

Champion sin cambios: `STACK_V2_ENV`. Ningún modelo, snapshot ni shadow cambia en V13. Las cuotas nunca
alimentan al modelo; solo se comparan contra las distribuciones Monte Carlo congeladas (10,000 simulaciones).

## Fuentes de cuotas (verificadas el 2026-11-28)

| | SportsGameOdds (principal) | The Odds API (respaldo) |
|---|---|---|
| Plan gratis | Amateur: 2,500 *objetos* por 30 días móviles (1 partido = 1 objeto, con todas sus cuotas) | Starter: 500 créditos/mes (créditos = mercados × regiones por llamada) |
| Límite de ritmo | 10 solicitudes/min; cuotas actualizadas cada ~10 min | no publicado para el plan gratis |
| Props NBA | Sí (Player Props incluidas en el plan gratis). Mapeo: PTS, REB, AST, 3PM, PRA, PR, PA, RA, FGA, FGM, 3PA | Solo por partido (`/events/{id}/odds`), ~9 créditos por partido: no alcanza para props diarias. No existen claves para FGA ni 3PA; `player_field_goals` no aclara si son anotados |
| Casas | 9: FanDuel, DraftKings, BetMGM, Caesars, ESPN BET, Bovada, Unibet, PointsBet, William Hill | "la mayoría" de casas de EE. UU. |
| Tarjeta | El registro pasa por Stripe; los términos dicen que *puede* pedirse método de pago incluso en el plan gratis | no especificado |
| Almacenamiento | Permitido mientras dure la suscripción; borrar en 30 días al terminar | Permitido indefinidamente |
| Redistribución | **Prohibida** como dumps, bases de datos o archivos descargables; mostrarla dentro de una app con valor propio sí | Prohibido revenderla como feed; mostrarla en un sitio web sí |

Presupuesto automático (`scripts/odds_cycle.py`): reparte el 90% del cupo entre los días de la ventana, solo consulta
partidos que empiezan en las próximas 18 h, nunca más de una vez cada 45 min, y hace una captura extra cerca del inicio
(≤ 75 min) para tener línea de cierre. SportsGameOdds usa ventana móvil de 30 días; The Odds API mes calendario y solo
mercados de partido (h2h, spreads, totals = 3 créditos por barrido).

### Datos con licencia y el repositorio público

La rama `state` es pública. Las cuotas crudas (`data/odds/odds.db`) se guardan **cifradas** (AES-256, PBKDF2)
con el secreto `ODDS_STATE_KEY`. Sin ese secreto, `odds_cycle.py` no consulta ningún proveedor (`NO_STATE_KEY`) y
`state_tool.py pack` descarta cualquier base de cuotas con filas en vez de publicarla en claro. La página solo publica
las filas comparadas con el modelo para los partidos de la cartelera.

## Qué hay que configurar (costo $0)

1. Crear cuenta gratis en https://sportsgameodds.com (plan *Amateur*) y copiar la API key.
2. (Opcional) Crear cuenta gratis en https://the-odds-api.com (plan *Starter*) y copiar la API key.
3. Generar una clave de cifrado larga y aleatoria, por ejemplo con `openssl rand -base64 32`.
4. En GitHub → repositorio → Settings → Secrets and variables → Actions → *New repository secret*:
   `SGO_API_KEY`, `ODDS_API_KEY` (opcional) y `ODDS_STATE_KEY`.
5. Listo: el siguiente ciclo (cada 30 min) empieza a capturar. El estado aparece en Market Opportunities.

Guarda `ODDS_STATE_KEY` en un lugar seguro: sin ella no se puede leer el historial de cuotas ya capturado.

## Cómo se compara cada línea

- P(Over), P(Under), P(Push) salen directo de los conteos de la distribución simulada (sin normal artificial).
  Medias líneas de PTS/REB/AST/3PM/PRA usan la calibración `BETA_MKT` ya validada.
- Probabilidad implícita, sin vig (proporcional, solo si los dos lados son de la misma casa y la misma línea),
  edge en puntos porcentuales sobre P(gana | no push), EV por unidad (el push devuelve la apuesta),
  EV conservador (probabilidad − error de calibración medido − 2 errores Monte Carlo), cuota justa con push.
- Intervalo de confianza 95%: Wilson sobre las 10,000 simulaciones, ensanchado por el error de calibración del mercado.
- Una fila = una casa, una línea y sus dos cuotas. Nunca se mezcla la línea de una casa con la cuota de otra.

### Estados

- `VALOR`: EV conservador > 0, sin bloqueos y mercado validado contra líneas de cierre (n ≥ 300, log loss del modelo
  menor que el de la casa sin vig). Hoy ningún mercado está validado.
- `NO BET · investigación`: el único bloqueo es que el mercado aún no está validado. Seguimiento, no recomendación.
- `NO BET`: cuota vieja (> 90 min), un solo lado, oferta incoherente, partido iniciado, cambio de estatus posterior al
  snapshot, pronóstico condicional, jugador fuera del partido, o sin ventaja conservadora.
- `NO MARKET DATA`: no hay cuotas reales capturadas. Nunca se muestran cuotas de ejemplo.

Score de Market Opportunities = EV conservador × calidad; calidad = frescura de la cuota × antigüedad del pronóstico
× calibración del mercado × certeza de minutos del jugador × riesgo de lesión/rotación (`nba_platform/odds/rank.py`).

### Tipos de línea

- `actual`: última captura de un partido que no ha empezado.
- `última pregame`: última captura estrictamente anterior al inicio.
- `cierre verificado`: igual, y además una consulta exitosa devolvió ese partido ≤ 30 min antes del inicio.

Una vez iniciado el partido solo se usan capturas anteriores al inicio (`OddsStore.current(before=tip)`), tanto en la
página como en la validación contra el mercado; `check_web_export.py` falla si se publica una cuota posterior.

## Pruebas

`tests/test_v13.py` (32 pruebas) + `tests/test_v8.py`: conversión americana/decimal, over/under/push, líneas enteras y
medias, spreads positivos y negativos, moneyline, team totals, coherencia Monte Carlo e intervalos, jugador fuera del
partido, local/visitante invertidos, mapeo de mercados, duplicados, cuotas viejas, ofertas incoherentes, casas
mezcladas, modo investigación, ranking, integridad pregame, presupuesto móvil y almacenamiento cifrado.
