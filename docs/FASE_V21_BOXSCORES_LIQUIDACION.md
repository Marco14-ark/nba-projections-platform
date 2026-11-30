# V21: box scores individuales, liquidación y créditos

## 1. Fuentes de box score por jugador revisadas (2026-11-29)

| Fuente | Estadísticas por jugador, temporada actual | Costo / registro | Términos para mostrarlas en tu sitio | Veredicto |
|---|---|---|---|---|
| cdn.nba.com / stats.nba.com (oficial) | Sí | Gratis | — | Bloquea a GitHub (HTTP 403 / timeout). No se evade. |
| Highlightly NBA | Sí (box score) | Gratis, 100 solicitudes/día, requiere cuenta | Permitido (6.1) | Viable. La clave que se probó dio 401 y se eliminó. Se puede reintentar con una clave correcta. |
| DunkAPI | Sí (titular y DNP explícitos) | 500 créditos gratis/mes, requiere cuenta | Permitido (7.3) | Viable, pero usa créditos y el usuario no los quiere. |
| MySportsFeeds | Probable (complementos STATS / DETAILS) | Gratis para uso personal solo si ellos lo aprueban por contacto | No especificado; requiere permiso | Requiere escribirles. |
| API-NBA (api-sports) | No verificable | Gratis, 100 solicitudes/día | No verificable | Su página está detrás de un reto de Cloudflare; no se sorteó. |
| sportsdataverse hoopR (GitHub) | Sí (player_box_2027) | Gratis, sin registro | Los datos vienen de la API no documentada de ESPN; su LICENSE no nombra licencia ni permiso de ESPN | No autorizada: no se integra. |
| balldontlie | Solo en planes de pago ($9.99/mes) | De pago | Permitido | Descartada ($0). |
| API Ninjas | No (solo marcadores) | Gratis | El plan gratis prohíbe compartir los datos | Descartada. |
| The Odds API /scores | No (solo marcadores por equipo) | 2 créditos por noche | En uso desde V20 | Liquida Game Markets, no props. |

Conclusión: hoy no existe una fuente gratuita, autorizada y sin acción del usuario que entregue estadísticas individuales desde la nube. El código para Highlightly y DunkAPI (V20) ya está listo; solo necesita una clave válida en GitHub Secrets. Sin estadísticas individuales verificadas, las Player Props quedan pendientes y no se inventa nada.

## 2. Liquidación (scripts/odds/settle_pregame_evals.py)

- **Decisión**: la primera cuota capturada antes del inicio. **Cierre**: la última antes del inicio. Nunca se usan precios posteriores.
- **Reglas**:
  - ML: gana o pierde (en la NBA no hay empate).
  - SPREAD: el margen más la línea; si da 0 es push.
  - TOTAL y TEAM_TOTAL: Over/Under con push si el resultado es igual a la línea.
  - Props: VOID si el jugador no jugó; push si el resultado es igual a la línea.
- Cada fila guarda el snapshot (`snapshot_id`, `snapshot_created_at`), la cuota y su contraparte, la línea, la hora de captura, la cuota de cierre, los códigos de calidad de la cuota en la decisión, el resultado y la fuente. La tabla es append-only.
- El resumen separa tres conteos para no confundir grupos de cuotas con apuestas:
  - Lados de cuota liquidados.
  - Mercados por casa.
  - Props o mercados únicos.
- La evidencia del modelo cuenta una sola decisión por partido, jugador y mercado.

## 3. Evaluación por mercado (nba_platform/reliability/model_evidence.py)

- **Métricas por mercado**: n, Brier (modelo y no-vig), log loss (modelo y no-vig), ECE y tabla de calibración.
  - El ROI hipotético apuesta 1 unidad al lado donde la probabilidad del modelo supera la no-vig, a la cuota de la decisión. Incluye IC95 agrupado por partido.
  - El MAE por mercado viene de la auditoría prospectiva de distribuciones (props_audit).
  - El ROI nunca valida un mercado.
- **MODEL VALIDATED** exige:
  - 300 decisiones o más, en 30 partidos o más.
  - ECE de 0.03 o menos, con el extremo superior de su IC95 en 0.05 o menos.
  - Un log loss que no sea peor que el no-vig: el extremo superior del IC95 de la diferencia debe ser 0.005 o menos.

## 4. Créditos de The Odds API (scripts/odds/credits_report.py → meta.credits)

- **Costo real por llamada**: se toma del encabezado `x-requests-last`, separado por tipo: game_lines, props y scores. La lista de eventos es gratis.
- **Saldo**: se publican el consumo y el saldo que reporta el propio proveedor (`x-requests-used` / `-remaining`).
- **Reserva para resultados**: 2 créditos por cada día con partidos que queda en el mes. Las cuotas pregame solo usan el límite mensual menos esa reserva.

## 5. Diagnóstico por causa raíz (data/diagnostics.json y meta.reliability.root_causes)

Por partido y en total se cuentan estas causas:
- Datos desactualizados.
- Lesiones sin incorporar.
- Titulares no anunciados.
- Estadísticas recientes faltantes.
- Cuotas antiguas.
- Problemas de plantilla.
- Huecos del snapshot.
- Participación dudosa oficial.
- Escenarios sin probabilidad.
- Incertidumbre de minutos.

La causa "titulares anunciados pero no procesados" no puede ocurrir: ninguna fuente autorizada en la nube publica titulares.

## 6. Highlightly activado y verificado (2026-11-29)

- **Formato real de la respuesta**: `boxScores` viene al lado de `team`, no dentro como en el ejemplo de la documentación. Los minutos llegan como enteros. El lector v2 se ajustó a eso, y todo lo leído con la versión anterior se descartó y se volvió a verificar.
- **Identificación de jugadores**: se reconocen nombres en otro orden, como nombre compuesto o apellido primero (Yang Hansen, Yanic Konan Niederhäuser). Solo se acepta si hay coincidencia exacta y única. También se usan las plantillas oficiales por personId.
- **Redondeo de minutos**: un jugador con menos de 1 minuto oficial y todas sus estadísticas en 0 se considera igual al 0 de Highlightly. Si Highlightly muestra 0 minutos y todo en 0, sin marca explícita de DNP, el jugador queda como "?": sus props siguen pendientes y nunca se anulan ni se liquidan.
- **Verificación contra box scores oficiales**: 30 partidos comparados y 29 idénticos (96.7 %), así que la fuente queda VERIFIED en modo EXACT.
  - El partido que no coincide es el 0022600065: los puntos y tiros de dos jugadores son distintos.
  - El control por partido (minutos más puntos contra el marcador independiente) **no** detectó ese error. Es decir, la tasa de error medida es de alrededor de 1 partido en 30, y el control por partido no la reduce. Por eso el modo GATED solo se activaría si ese control detecta todos los errores.
- **Resultados recuperados**: se aceptaron los 5 partidos pendientes (0022600297 al 0022600301). Su suma de puntos coincide con el marcador de The Odds API. Se liquidaron en el Champion, en los shadows y en STACK_V10_MINUTES, y aparecen en el historial con su fuente.
- **Consumo**: Highlightly está limitado a 90 solicitudes al día y un día normal usa unas 12. The Odds API ha consumido 42 créditos este mes y quedan 458.

## 7. Incidente 2026-11-29: refrescos fallidos ("No vigente")

- **Síntoma:** desde las 15:53Z todos los refrescos del Champion y de los shadows V3–V9 fallaron con `ValueError('pvals < 0, pvals > 1 or pvals contains NaNs')`, 40 intentos en total. Ninguna lesión del reporte oficial se incorporó, y 1,848 props quedaron BLOCKED con A_INJURY_NOT_INCORPORATED.
- **Causa:** los 5 finales liquidados con Highlightly tienen marcador, pero no posesiones ni periodos. `OpportunityRates` calculaba `pace_sd` con `np.std` sobre todos los finales y daba NaN. Con eso las posesiones simuladas se convertían en INT_MIN y la multinomial de uso rechazaba pesos negativos.
- **Corrección:** `pace_sd` se calcula solo con partidos que tienen posesiones medidas. La fórmula no cambia y el resultado es idéntico si no falta nada. Prueba: `test_final_without_possessions_does_not_poison_pace`.
- **Segundo defecto:** un intento EVENT fallido contaba como noticia revisada, así que no se reintentaba. Ahora solo cuentan los intentos OK o SKIPPED. Prueba: `test_failed_event_attempt_does_not_consume_the_news`.
- **Diagnóstico permanente:** el trace de cada refresco fallido queda en el log del ciclo (`refresh_errors`), y el simulador nombra al jugador y la entrada inválida.
- **Verificación:** la corrida 46339672102 terminó con 64 COMPUTED, 0 FAILED y 0 BLOCKED.
- **Pérdida:** MIN @ SAC (0022600311) empezó sin las ventanas de 90M y 30M. Se liquida con su último snapshot previo al inicio, y ningún snapshot congelado se modificó.
