# V26: monitoreo automático y validación real

## Ciclo automático después de cada jornada (GitHub Actions)

El ciclo recupera los resultados, liquida las cuotas pregame, evalúa los snapshots congelados, compara cada challenger contra el Champion por parejas, actualiza la página y guarda todo de forma permanente:

- el ledger, en la rama protegida;
- los reportes por jornada, en `data/live/reports/AAAA-MM-DD.json`. Nunca se sobrescriben: si cambian los datos de esa fecha, se crea `.r2`, `.r3`, etc.

No se generan capturas para partidos que ya empezaron: las cuotas, las alineaciones y los snapshots se rechazan a partir del inicio.

## Ledger protegido: VERIFICADO con escrituras reales

| Escritura | Hora | Filas | Remoto = commit | Se descifra | Filas idénticas | Duplicados |
|---|---|---|---|---|---|---|
| 46592541801 | 2026-12-01 06:45:45Z | 214 | sí | sí | 214 | 0 |
| 46593369787 | 2026-12-01 06:52:04Z | 3,088 | sí | sí | 3,088 | 0 |

- **Restauración** (`ledger-audit`): 4,100 de 4,100 filas idénticas, reconstruidas en un directorio temporal desde 4 archivos cifrados. Producción no se tocó.
- **Estado:** `data/ledger_status.json` solo marca VERIFIED después de una escritura real posterior a la protección (activa desde 2026-12-01 04:30:15Z).
- **Si falla:** el paso falla, el monitor abre la alerta y las filas que no se subieron se exportan en el siguiente ciclo, sin duplicados.

## Box scores pendientes del 30 de noviembre: resueltos

- **Causa:** la llamada de marcadores de The Odds API (2 créditos) se hizo a las 03:55Z, antes de que terminaran los últimos partidos de la noche. La regla de 12 horas entre llamadas bloqueó el reintento, y los 5 box de Highlightly (OKC@BKN, LAL@HOU, BOS@DAL, SAS@MIL, NOP@SAC) siguieron esperando el marcador independiente.
- **Corrección:**
  - se hace una sola llamada por noche, cuando ya terminó el **último** partido de esa fecha;
  - si un partido no había terminado en la llamada anterior, se reintenta sin esperar las 12 horas.
- **Resultado:** 5 marcadores aceptados, 5 box aceptados, 214 liquidaciones de game markets y 3,088 de props.

## Cuota de Highlightly (`nba_platform/sources/hl_budget.py`)

- **Cuota diaria:** una sola, de 100 consultas, compartida por resultados y alineaciones, con 5 de margen.
- **Prioridad:**
  1. capturas pregame de alineaciones (reserva de 3 por partido restante del día);
  2. box scores;
  3. verificación secundaria y quintetos post-partido.
- **Caché:** los IDs de partido se guardan, así que cada captura cuesta una consulta.

## Over/Under por rango (props, todo el historial: 704 decisiones, 9 partidos)

| Rango | n (partidos) | Modelo | Acierto real (IC 95%) | No-vig casa | Brier modelo / casa | ROI (IC 95%) |
|---|---|---|---|---|---|---|
| 60–65% | 116 (9) | 62.3% | 56.0% [47.9, 63.0] | 51.8% | 0.250 / 0.247 | +1.3% [−13, +15] |
| 65–70% | 76 (8) | 67.2% | 52.6% [34.9, 64.6] | 53.2% | 0.273 / 0.246 | −7.8% [−39, +14] |
| 70–75% | 56 (9) | 72.2% | 55.4% [39.7, 67.8] | 54.2% | 0.278 / 0.246 | −3.6% [−30, +19] |
| ≥75% | 34 (8) | 78.8% | 52.9% [29.7, 78.4] | 54.3% | 0.317 / 0.220 | −12.8% [−50, +26] |

- **Lectura:** el acierto real se queda cerca del 53–56% en todos los rangos, mientras el modelo proyecta del 62% al 79%. Está sobreconfiado, y su Brier es peor que el de la casa a partir del 65%.
- **Global:** 51.3% de acierto y ROI −4.4% (IC −12.9% a +2.9%).
- **Decisión:** la muestra es insuficiente (9 partidos), así que no se ajusta nada.
- **En la página:** las probabilidades de 70% o más muestran "Probabilidad extrema sin validar" y nunca aparecen como recomendación ("NO BET · prob. extrema").

## Challengers (prospectivo)

| Challenger | Partidos | Hallazgo |
|---|---|---|
| V10 minutos | 17 | Δ error de minutos −0.40 (IC [−0.65, −0.13]). PTS +0.04, REB −0.01, AST 0.00, total −0.14, margen −0.17 (todos con IC que cruza 0). Titulares 88.2% contra 84.1% en 34 quintetos. Faltan 13 partidos. |
| V11, V12, V13 | 0 | Primeros partidos esta noche. Faltan 30 cada uno. |

## Diagnóstico de totales

Desde el 1 de diciembre los snapshots guardan las posesiones y la eficiencia proyectadas. Las posesiones reales se calculan con el PBP oficial o con el estimador del box score, validado en 281 partidos con un error de 1.29 posesiones. El sesgo por equipo y el desglose entre ritmo y eficiencia se calculan solos; todavía hay 0 partidos con desglose.
