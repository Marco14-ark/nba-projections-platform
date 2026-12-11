# V53: auditoría del sesgo Over/Under por tipo de jugador (2026-12-11)

V18-B sigue activo como modelo principal experimental. El Champion no cambió (huella `9de0a484995c0a49`). No se promovió ningún cambio estadístico.

## Cómo se midió

**Categorías.** Se calculan con información previa al partido (`nba_platform/eval/roles.py`): minutos y tasa de uso de los últimos 10 partidos jugados antes de la fecha. No se usan nombres, fama ni líneas.
- **Estrella:** 28 o más minutos y uso de al menos 25%.
- **Titular secundario:** 24 o más minutos, sin ser estrella.
- **Rol:** de 14 a 24 minutos.
- **Suplente:** menos de 14 minutos.

**«Baja clave»:** una estrella o un titular secundario del mismo equipo figura en la lista oficial de inactivos.

**Fuentes de evidencia:**

| Evidencia | Qué es | Tamaño |
|---|---|---|
| **A. Líneas reales × snapshots congelados** (`scripts/eval/v53_role_lines.py`) | Línea que muestra la página: última cotización previa al inicio, con precios equilibrados. Cada modelo se evalúa con su propio snapshot del mismo ciclo y la misma información (info_fp) que el Champion | 1,469 líneas en 58 partidos (29 nov–10 dic). Champion: 1,469; V14: 931; V17: 392; V18-B: 214 (solo el 10 dic) |
| **B. Walk-forward Monte Carlo completo** (`scripts/research/v53_role_mc.py`, 10,000 simulaciones) | Champion, V14 y V18-B con la misma simulación de producción: minutos, posesiones y oportunidades simulados solo con datos previos. Se puntúa contra las mismas líneas reales y contra pseudo-líneas | Exploratorio: 267 partidos, 5,879 jugador-partidos (1 nov–10 dic). Holdout 2025-26: 209 partidos, 4,491 jugador-partidos |

**Notas:**
- V17 solo difiere del Champion en partidos sin play-by-play oficial, así que en B coincide con el Champion. Su comparación está en A.
- Las reglas de sesgo demostrable y de corrección útil se fijaron en el script antes de calcular los resultados:
  - **Sesgo demostrable:** el IC excluye 0 en el exploratorio y el holdout tiene el mismo signo con IC que excluye 0.
  - **Corrección útil:** en el holdout mejora PTS y PRA en conjunto y no empeora ninguna categoría en más de +0.002 de log loss.

## 1. Tabla Over/Under por categoría: V18-B con líneas reales

Es el walk-forward B sobre las mismas 1,469 líneas.
- **Over / Under V18-B:** el lado que el modelo favorece.
- **Brier y log loss:** se calculan sin pushes.

| Categoría | Mercado | Líneas | Over V18-B | Under V18-B | Over real | P(over) V18-B | P(over) casa | Proy − línea | Proy − real | Línea − real | Brier V18-B / casa | Log loss V18-B / casa |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Estrella | PTS | 153 | 25% | 75% | 45% | 0.457 | 0.499 | -0.42 | -0.73 | -0.30 | 0.243 / 0.251 | 0.680 / 0.695 |
| Estrella | PRA | 25 | 36% | 64% | 60% | 0.462 | 0.500 | -0.44 | -1.06 | -0.62 | 0.267 / 0.250 | 0.729 / 0.692 |
| Estrella | REB | 116 | 47% | 53% | 50% | 0.486 | 0.495 | +0.03 | -0.09 | -0.12 | 0.253 / 0.243 | 0.699 / 0.679 |
| Estrella | AST | 23 | 70% | 30% | 70% | 0.558 | 0.511 | +0.46 | -0.43 | -0.89 | 0.220 / 0.236 | 0.630 / 0.664 |
| Estrella | 3PM | 19 | 53% | 47% | 32% | 0.486 | 0.484 | +0.10 | +0.39 | +0.29 | 0.230 / 0.240 | 0.651 / 0.673 |
| Titular secundario | PTS | 399 | 54% | 45% | 51% | 0.513 | 0.500 | +0.62 | +0.06 | -0.56 | 0.254 / 0.249 | 0.703 / 0.692 |
| Titular secundario | PRA | 55 | 60% | 40% | 38% | 0.515 | 0.498 | +0.74 | +1.13 | +0.39 | 0.255 / 0.250 | 0.706 / 0.694 |
| Titular secundario | REB | 285 | 50% | 50% | 42% | 0.499 | 0.493 | +0.15 | +0.25 | +0.10 | 0.264 / 0.246 | 0.724 / 0.686 |
| Titular secundario | AST | 48 | 54% | 46% | 48% | 0.482 | 0.494 | +0.02 | +0.12 | +0.10 | 0.249 / 0.239 | 0.692 / 0.670 |
| Titular secundario | 3PM | 42 | 38% | 62% | 48% | 0.472 | 0.473 | +0.11 | -0.05 | -0.17 | 0.256 / 0.247 | 0.706 / 0.688 |
| Rol | PTS | 141 | 46% | 54% | 44% | 0.472 | 0.499 | +0.17 | -0.19 | -0.36 | 0.264 / 0.251 | 0.724 / 0.695 |
| Rol | PRA | 21 | 33% | 67% | 43% | 0.440 | 0.495 | -0.51 | +0.13 | +0.64 | 0.322 / 0.256 | 0.855 / 0.705 |
| Rol | REB | 103 | 39% | 61% | 50% | 0.452 | 0.493 | -0.13 | -0.54 | -0.41 | 0.264 / 0.251 | 0.731 / 0.694 |
| Rol | AST | 14 | 36% | 64% | 71% | 0.446 | 0.491 | -0.01 | -0.79 | -0.79 | 0.271 / 0.276 | 0.738 / 0.745 |
| Rol | 3PM | 19 | 26% | 74% | 63% | 0.438 | 0.497 | -0.02 | -0.57 | -0.55 | 0.320 / 0.274 | 0.841 / 0.742 |

**Los suplentes no aparecen:** las casas casi no publican líneas para jugadores de menos de 14 minutos (hubo 1 en 58 partidos). Sus Overs se evalúan con pseudo-líneas en la sección 4.

**Mismas líneas (PTS), comparación entre modelos:**

| Categoría | Champion Over% | V14 Over% | V18-B Over% | Over real | Log loss Champion / V14 / V18-B / casa |
|---|---|---|---|---|---|
| Estrella (PTS, n=153) | 12% | 16% | 25% | 45% | 0.692 / 0.682 / 0.680 / 0.695 |
| Titular secundario (PTS, n=399) | 56% | 53% | 54% | 51% | 0.707 / 0.704 / 0.703 / 0.692 |
| Rol (PTS, n=141) | 52% | 49% | 46% | 44% | 0.733 / 0.723 / 0.724 / 0.695 |
| Todos (PTS, n=697) | 46% | 44% | 46% | 48% | 0.708 / 0.703 / 0.701 / 0.693 |

**V17** se compara en A, con los mismos snapshots compatibles: 392 líneas en 20 partidos.
- Estrellas en PTS: Over 10%, igual que el Champion. Log loss 0.678 frente a 0.677.
- Total: V17 − Champion en log loss es −0.0006 [−0.0039, +0.0026].
- Conclusión: V17 se comporta como el Champion.

**V18-B en snapshots reales.** Solo hay 214 líneas en 9 partidos, todos del 10 dic.
- Estrellas en PTS: 16% Over, frente a 12% del Champion y 8% de V14.
- V18-B − V14 en log loss: +0.0003 [−0.0024, +0.0029].
- Todavía no alcanza para concluir nada.

## 2. ¿Estamos perdiendo Overs de estrellas?

**No hay evidencia de que se estén perdiendo Overs de estrellas en los resultados reales. Sí hay un error de proyección pequeño, que V18-B ya redujo en gran parte.**

**Qué muestran los resultados con líneas reales (PTS, 153 líneas):**
- El Over real de las estrellas salió **45%**. Las casas lo daban en 50%.
- V18-B lo daba en 45.7% en promedio, así que está calibrado en el promedio.
- Cuando V18-B favoreció el Under con al menos 3 puntos de ventaja sobre la casa (59% de las líneas), el Under ganó **63%**.
- Cuando favoreció el Over (14%), el Over ganó 55%.
- Log loss de V18-B: 0.680, frente a 0.695 de la casa. La diferencia es −0.015 [−0.042, +0.010], no significativa, pero no indica pérdida.
- **Calibración por tramos:**
  - P(over) 0.35–0.45: el Over salió 36% (59 líneas).
  - P(over) 0.45–0.55: salió 53% (72 líneas).
  - Los Unders seguros de estrellas no fueron un error.

**Por qué domina el Under (75% de las líneas de estrellas):**
1. **Proyección algo baja.** V18-B queda 0.42 puntos debajo de la línea y 0.73 debajo del resultado real.
2. **Asimetría de la distribución de puntos.** La media supera a la mediana. Ya se documentó en V29: con la proyección igual a la línea, P(over) ≈ 0.47.

**El sesgo de proyección por modelo** (PTS, proyección − real, walk-forward):

| | Exploratorio | Holdout 2025-26 | ¿Demostrable? |
|---|---|---|---|
| Champion | −1.56 [−2.16, −0.98] | −0.91 [−1.71, −0.15] | **Sí** |
| V14 | −1.12 [−1.73, −0.54] | −0.49 [−1.30, +0.28] | No |
| V18-B | −0.80 [−1.41, −0.22] | −0.19 [−0.99, +0.59] | No |

**Causa.** El único sesgo demostrable de V18-B en estrellas es el **volumen de tiro**:
- FGA: −0.79 [−1.12, −0.43] en el exploratorio y −0.46 [−0.92, −0.04] en el holdout.
- Cuota de usos del equipo: 19.0% proyectada frente a 20.0% real, y 19.2% frente a 19.8%.
- La eficiencia lo compensa en parte, por eso los puntos ya no muestran sesgo demostrable en el holdout.
- Los minutos de estrellas salen −0.63 en el exploratorio, pero no se confirman en el holdout (−0.23, n.s.).
- **V18-B no reduce de más el uso de las estrellas.** Lo sube frente a V14 y el Champion: cuota 19.0% frente a 18.9% y 18.5%. Lo que pasa es que todavía queda corto.

### Estrellas con compañeros clave fuera

| V18-B, estrellas | Jugador-partidos | PTS | FGA | FTA | MIN | AST | Cuota de usos proy./real |
|---|---|---|---|---|---|---|---|
| Exploratorio, sin baja | 329 | −1.00 | −0.47 | −0.36 | −0.27 | −0.04 | 18.9% / 19.7% |
| Exploratorio, con baja | 367 | −0.63 | **−1.07** | −0.08 | **−0.96** | +0.05 | 19.1% / 20.3% |
| Holdout, sin baja | 130 | −0.27 | **−1.19** | −0.07 | **−1.30** | +0.05 | 18.6% / 19.7% |
| Holdout, con baja | 342 | −0.16 | −0.18 | −0.05 | +0.18 | +0.08 | 19.4% / 19.8% |

**Conclusión:**
- En el exploratorio, el error de minutos y tiros es mayor con baja clave. En el holdout pasa lo contrario: es mayor sin baja.
- **No hay un error específico de redistribución por ausencias que se repita en los dos periodos.**
- El reparto por categoría dentro del equipo cuando falta un titular es casi exacto: el rol y los titulares secundarios quedan a ±0.5 pp.
- Las «asistencias potenciales» no están en los datos gratuitos que usamos; solo se evaluaron las asistencias reales. AST de estrellas con V18-B: +0.01 en el exploratorio, sin sesgo.

## 3. ¿Estamos generando falsos Overs en jugadores de banca?

**En puntos, no. En rebotes de titulares secundarios, sí.**

**V18-B quitó la inflación de los suplentes.** Puntos de suplentes, proyección − real:

| Modelo | Exploratorio | Holdout |
|---|---|---|
| Champion | +0.28 [+0.01, +0.55] (demostrable) | +0.35 [+0.07, +0.63] |
| V18-B | −0.06 | −0.03 |

- Con V18-B, la proporción de Overs en suplentes (pseudo-líneas) baja de 38% a 30% en el exploratorio y de 51% a 42% en el holdout.
- El log loss mejora: V18-B − Champion en PTS de suplentes es −0.0077 [−0.0139, −0.0018].

**Overs con ventaja ≥3 pp sobre la casa (V18-B, líneas reales):**

| Grupo | Líneas | P(over) modelo | Over real | Error de minutos de esas líneas |
|---|---|---|---|---|
| Rol, PTS | 43 | 0.59 | 49% | +1.3 min |
| Titular secundario, PTS | 159 | 0.60 | 52% | +1.7 min |
| Titular secundario, **REB** | 117 | 0.60 | **38%** | +2.0 min |
| Titular secundario, **PRA** | 22 | 0.62 | **32%** | +4.5 min |
| Estrella, PTS | 22 | 0.57 | 55% | +0.3 min |

**Falsos Overs:**
- En **rebotes de titulares secundarios**, el Over salió 42% en 285 líneas (IC 36–48%). V18-B lo daba en 49.9% y la casa en 49.3%.
- **No es un problema de líneas pequeñas.** Casi todas son de 5.5 o menos, y la casa las acierta mejor (Brier 0.246 frente a 0.264).
- **Hay dos causas:**
  1. **Selección por minutos.** Los Overs que el modelo marca son justo los jugadores a los que les proyecta más minutos de los que juegan: +2 minutos.
  2. **Probabilidades de rebote demasiado abiertas** para ese grupo. Las pseudo-líneas del holdout lo confirman: P(over) 0.476 frente a 0.443 real.
- **Los Overs de puntos de rol y titulares secundarios no son falsos:** ganan 49–52% con cuotas de casi 50%. Pero el modelo está sobreconfiado: da 0.59–0.60.

## 4. ¿Las casas tienen sesgos distintos por rol?

Línea − real, con IC 95% por partido (58 partidos):
- **Estrellas:**
  - PTS −0.30 [−1.37, +0.76], Over real 45%.
  - REB −0.12. Sin sesgo.
- **Titulares secundarios:**
  - PTS −0.57 [−1.05, −0.06]: la línea queda algo baja, pero el Over real fue 51%, sin ventaja.
  - REB +0.10.
- **Rol:**
  - PTS −0.36.
  - REB −0.41 [−0.84, −0.05]: la línea queda baja, Over real 50%.

El Brier de la casa está entre 0.243 y 0.251 en todas las categorías. **No aparece un sesgo de las casas por rol que explique el patrón.** El patrón viene del modelo: proyección baja en estrellas, asimetría de la distribución y sobreconfianza en Overs de rebote de titulares secundarios.

## 5. Correcciones probadas (walk-forward, holdout independiente)

Solo se probaron porque hay errores demostrables: FGA de estrellas en los tres modelos, y PTS de estrellas y de suplentes en el Champion. Cada fecha usa solo filas de fechas anteriores, con 7 fechas de calentamiento.

### C1 ROLE_SCALE
Escala las simulaciones por categoría según la razón real/proyectado de las 30 fechas anteriores.

**Veredicto: NO ÚTIL en los tres modelos.**
- Para V18-B en estrellas sube los Overs de PTS de 25% a 35% y corrige el sesgo de la media.
- Pero **empeora** la probabilidad:
  - Log loss en líneas reales: +0.007 [−0.007, +0.022].
  - Log loss en pseudo-líneas del holdout: +0.010 [+0.002, +0.020].
- **Forzar más Overs de estrellas empeora la precisión.**

### C2 ROLE_PLATT
Recalibración logística de P(over) por categoría, ajustada con pseudo-líneas anteriores.

**Veredicto: NO ÚTIL según la regla prerregistrada.**

En conjunto, el holdout mejora:

| Mercado | Log loss (holdout) |
|---|---|
| PTS | −0.0064 [−0.0107, −0.0020] |
| PRA | −0.0123 [−0.0189, −0.0057] |
| REB | −0.0149 [−0.0214, −0.0085] |

**En líneas reales de REB** (exploratorio, 505 líneas), mejora −0.018 [−0.028, −0.009].

Falla la regla prerregistrada porque **empeora a las estrellas**:
- PTS +0.0066 (límite superior del IC +0.016).
- AST +0.0039.

Funciona en titulares secundarios y rol, que es justo donde están los falsos Overs de rebote. Pero no se puede ajustar la regla después de ver los resultados. Si se quiere avanzar, tiene que ser un prerregistro nuevo: C2 aplicado solo a titulares secundarios, rol y suplentes, evaluado de forma prospectiva y con aprobación del dueño.

## 6. Coherencia

- Cuadre contable: 100% en todas las simulaciones. Puntos del equipo = suma de jugadores; minutos = 240 + prórrogas.
- 0 cotizaciones posteriores al inicio.
- 44 líneas excluidas porque el jugador no jugó.
- Snapshots de V14 con información distinta a la del Champion: 49; se excluyeron.

## Decisión

- V18-B se mantiene activo y el Champion intacto.
- No se marca VALOR.
- No se promueve ninguna corrección:
  - C1 empeora la precisión.
  - C2 no cumple su regla.
- **Pendiente:** diagnóstico de minutos en los Overs de rebote de titulares secundarios.

## 7. Prerregistro prospectivo de C2 sin estrellas (aprobado por el dueño el 2026-12-11)

Script: `scripts/eval/v53_c2_compare.py`. Corre en cada ciclo y publica `v53_c2_compare.json`. Es solo evaluación: **la página no cambia**.

**Calibrador congelado** (`models/c2_role_platt_v18b.json`):
- Se ajustó con todo el walk-forward de V18-B hasta el 2026-12-10 (476 partidos, pseudo-líneas), con el workflow `v53-fit-c2`, corrida 48885669586.
- Hay un par (a, b) por categoría (titular secundario, rol, suplente) y mercado (PTS, REB, AST, 3PM, PRA).
- **Las estrellas nunca se recalibran.**
- Las pendientes van de 0.53 a 0.81, lo que confirma la sobreconfianza; en 3PM rondan 0.95 a 1.02.

**Muestra:**
- Partidos con fecha desde el 2026-12-12, con caja final.
- La línea que muestra la página, solo jugadores que jugaron, sin pushes.
- Categoría calculada antes del partido.
- Snapshot pregame de V18-B. C2 se aplica a su P(over) cruda y se compara con la P que muestra la página.

**Éxito**, con al menos 30 partidos y 300 líneas:
- Diferencia de log loss (C2 − página) con IC 95% por partido y límite superior < 0.
- Brier puntual < 0.
- Cada categoría con 50 líneas o más, y cada mercado con 100 o más: límite superior ≤ +0.005.

Con menos datos el estado es PENDING. Si cumple los criterios, **no se aplica automáticamente**: hace falta la aprobación del dueño.
