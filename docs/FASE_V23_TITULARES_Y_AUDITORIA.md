# V23: titulares reales y auditoría de liquidaciones

## 1. Auditoría de titulares (`scripts/eval/starters_audit.py`)

- **Comparación:** cada snapshot pregame congelado contra los titulares del box score oficial. Cada partido cuenta una sola vez (su último snapshot pregame); en la tabla por ventana, cada ventana cuenta una vez por partido.
- **Uso del box:** el box posterior al partido solo sirve para calificar.
- **Datos:** 202 quintetos de equipo, del 13 al 29 de noviembre de 2026.

| | Quintetos | Titulares correctos | Quintetos perfectos | Falsos titulares |
|---|---|---|---|---|
| Con quinteto oficial confirmado | 162 | 99.3% | 156 | 6 |
| Solo proyección del modelo | 40 | **84.5%** | 15 | 31 |
| Total | 202 | 96.3% | 171 | 37 |

- **Causas de los 37 falsos titulares:**
  - 28 sin información nueva entre el snapshot y el inicio (error del modelo, decisión del entrenador);
  - 3 por lesiones publicadas después del snapshot;
  - 6 quintetos confirmados que cambiaron.
- **Por ventana:** 15 min 99.4%, 30 min 91.8%, 90 min 86.9%, 6 h 86.0%, inicial 74.6%.
- **Impacto de un falso titular (proyectado menos real):**

  | | Minutos | PTS | REB | AST |
  |---|---|---|---|---|
  | Falso titular | +9.0 | +4.8 | +1.8 | +0.9 |
  | Titular omitido | −9.2 | −3.6 | −2.1 | −0.9 |
- **Errores más grandes:**
  - Ajay Mitchell (OKC, 13 nov): 29.7 min proyectados, no jugó;
  - Deni Avdija (POR, 17 nov): baja posterior;
  - AJ Green (MIL, 15 nov): 31.4 min proyectados, 6.3 reales.

## 2. Fuentes de quintetos

| Fuente | Estado |
|---|---|
| Boxscore pregame de nba.com (oficial) | Funcionó hasta el 28 de noviembre: 81 de 107 partidos (76%) tuvieron quinteto confirmado antes del inicio, en promedio 15.6 min antes (5–27). Desde entonces cdn.nba.com responde 403 a GitHub, así que hoy hay **0%** de quintetos oficiales antes del inicio. No se evade el bloqueo. |
| Highlightly `/lineups/{matchId}` (ya integrada, misma llave) | Después del partido, 32 de 32 quintetos idénticos al oficial y todos los jugadores identificados. Antes del partido todavía no se ha medido. La documentación dice "consultar hasta unas horas antes" y no publica hora ni carácter oficial, por eso se guarda como **REPORTED** con nuestra hora de captura. Nunca es CONFIRMED y el Champion no la usa. |
| The Odds API, reporte de lesiones | No publican titulares. |

## 3. Estados

- **CONFIRMED STARTER:** solo con fuente oficial verificable, con hora y partido correctos.
- **PROJECTED STARTER:** la predicción del modelo. Se muestra como "proyectado (no oficial)".
- **REPORTED:** lo que reporta un proveedor. Se muestra aparte y nunca se promueve a confirmado.
- **Cambios:** la página indica quién entra y quién sale respecto al snapshot anterior y respecto al reporte del proveedor.

## 4. Actualización antes del partido

- **Consulta a Highlightly:** dentro de los 150 min previos al inicio, como máximo cada 20 min. Esto cubre las ventanas de 90, 30 y 15 min. Tiene un límite de 40 consultas al día; los resultados quedan en 55 (plan gratuito de 100).
- **Refresco por evento (`lineup_news`):** un quinteto nuevo provoca un refresco EVENT. Un intento fallido no cuenta como procesado. Solo se crea un snapshot nuevo si cambian los insumos, siempre antes del inicio y sin sobrescribir los anteriores.

## 5. Challenger de titulares (`STACK_V11_STARTERS`, solo shadow)

- **Cambio:** la puntuación de titular se mezcla 50/50 con la proporción de titularidades en los últimos 5 partidos en que el jugador estuvo activo con el equipo. Un solo partido nunca decide, y los partidos en que no estuvo disponible no cuentan.
- **Backtest walk-forward:** el motor se entrena solo con fechas anteriores. La disponibilidad son los jugadores activos del box oficial, que es lo que publica la lista de inactivos unos 30 min antes.

  | | Champion | Challenger |
  |---|---|---|
  | 2025-26 (2,300 quintetos) | 89.5% | **90.6%** (perfectos 1,232 → 1,321) |
  | Nov 2026-27, fuera de muestra (490) | 86.1% | **90.5%** (perfectos 207 → 282) |
- **Equilibrio posicional:** se probó y no cambió nada, así que se descartó.
- **Champion:** su configuración tiene la misma huella (`82c4aead56ad45c9`) y produce la misma simulación byte a byte. Nada se promueve automáticamente.

## 6. Incertidumbre

- Sin quinteto, la rotación sigue saliendo de los escenarios de disponibilidad con probabilidades medidas. `STACK_V10_MINUTES` además sortea titulares no confirmados en cada simulación.
- Una prop no pasa a VALID por tener un titular proyectado: `A_STATS_INCOMPLETE` y la falta de titulares oficiales mantienen CAUTION.

## 7. Auditoría del ledger (`scripts/eval/ledger_audit.py`, workflow `ledger-audit`)

- **Primera ejecución:** 2,256 liquidaciones.
  - 12 de 13 controles sin errores: identidad, cuota igual a la primera captura, captura previa al inicio, resultado recalificado, regla de PUSH, ROI, Brier, ID estable, duplicados y número de capturas.
  - **Hallazgo:** 108 liquidaciones estaban emparejadas con un snapshot creado después de la captura de la cuota (aunque antes del inicio). La página registra la cuota una vez por cada snapshot publicado, y el registro tomaba la fila equivocada.
- **Corrección:** ahora la decisión usa el snapshot vigente al momento de la captura. Se agregaron 108 revisiones auditables (`NO_SNAPSHOT_AT_CAPTURE`) que conservan el resultado y quitan la probabilidad del modelo; las filas originales se conservan.
- **Segunda ejecución:** 3,778 liquidaciones y 3,886 filas. 0 errores en los 13 controles, 0 duplicados, 0 cadenas de revisión rotas y 377 decisiones independientes.
- **Prueba de restauración:** desde la rama `ledger` (3 archivos cifrados) a un directorio temporal, 3,886 de 3,886 filas idénticas. No se escribió en producción.
- **Protección:** las ramas `ledger` y `state` **no tienen protección de rama ni reglas**. Cualquiera con permiso de escritura, incluidos los propios workflows, podría forzar o borrar la rama. El registro es append-only por diseño del código (triggers y archivos nuevos por ejecución), pero la infraestructura no lo garantiza mientras no se active la protección.
- **Claves:** `ODDS_STATE_KEY` solo existe como secreto de GitHub. Los archivos del ledger están cifrados con AES-256 y nunca en claro.
