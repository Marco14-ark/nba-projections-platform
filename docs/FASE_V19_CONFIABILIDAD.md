# V19 — Confiabilidad automática y validación de props

## Lesiones entre ventanas (EVENT)
`Autopilot.injury_news`: si el reporte oficial publicado después del último snapshot (o del último chequeo EVENT)
cambia el conjunto jugador→estatus del partido, el ciclo re-evalúa el partido con la ventana `EVENT` usando el mismo
modelo (Champion y shadows). El modelo decide si es material: si cambia el hash de insumos de minutos/rotación congela un
snapshot nuevo con su fecha; si no, registra "revisado sin cambios". Los snapshots anteriores no se tocan.
Un pronóstico solo vuelve a estar vigente cuando el modelo corrió DESPUÉS de la noticia (snapshot nuevo o re-chequeo);
la desaparición de una alerta no basta. La ventana esperada se valida por hora, no por nombre.

## Projection Reliability Engine (`nba_platform/reliability/engine.py`)
VALID (integridad operativa, no valor de apuesta) · CAUTION (referencia con incertidumbre relevante) · BLOCKED (no vigente).
Factores A frescura, B personal/rotación, C integridad, D calidad de mercado. La evidencia estadística (error, calibración,
muestra) se reporta aparte en Model Performance y nunca cambia el estado. Sin porcentajes de confianza.

## Validación de cuotas (export)
Rechazadas (no se muestran): oferta incoherente, un solo lado, jugador fuera del partido, jugador/partido sin identificar.
Precaución: cuota > 90 min, Over/Under capturados con > 30 min de diferencia, movimiento anormal de línea (> umbral por mercado
en < 3 h). Línea y ambas cuotas siempre de la misma casa. Conteos en `meta.odds_validation`.

## Validación prospectiva de Over/Under
`pregame_evals.db` (append-only, cifrada): cada cuota mostrada antes del inicio con snapshot, probabilidad y estado.
`settle_pregame_evals.py`: decisión = primera captura antes del inicio; cierre = última antes del inicio; VOID si el jugador
no jugó; push exacto; solo con box score oficial. Métricas Over y Under por separado con IC por partido; CLV vs cierre.

## Challenger de minutos `STACK_V10_MINUTES` (shadow, nunca promovido automáticamente)
Vida media 6 partidos, ausencias de los últimos 5 partidos, titularidad incierta simulada, minutos residuales por rol,
regreso de lesión por partidos perdidos, DNP contextual. Comparación pareada de minutos y props en la auditoría.

## Resultados
`meta.results_backlog`: partidos terminados sin box score oficial, con intentos (ciclos). Ninguna fuente gratuita y
autorizada da box scores desde la nube mientras cdn.nba.com bloquee a GitHub (ver FASE_V14_DATOS.md / FASE_V15).
