# V43: precisión, calibración y coherencia de Player Props y Game Markets

**Evidencia:** solo **prospectiva**. Son los snapshots pregame congelados del Champion (`NBA_MINUTES_ENGINE_V1 1.2.0`, el mismo en todo el período):
- 145 partidos finalizados, del 13 nov al 4 dic.
- 3,699 actuaciones de jugador por mercado.

No se mezcla ningún backtest. Las comparaciones contra casas usan los agregados que ya calcula la página y no se publican cuotas.

**Corridas** (`research-audit`):

| Script | Opción | Corrida |
|---|---|---|
| `scripts/eval/v43_audit.py` | `v43` | `47575849401` |
| `scripts/eval/v43_mc.py` (Monte Carlo) | `v43_mc` | `47575627333` |
| `scripts/eval/v43_experiments.py` (pruebas prerregistradas) | `v43_exp` | `47576056544` |

No se modificó el Champion, A2, ningún shadow ni ningún snapshot histórico.

## 1. Qué tan precisas son las Player Props

**Métricas:**
- **Cobertura 80%:** proporción de resultados reales dentro del intervalo p10–p90; lo ideal es 0.80.
- **PIT, 1.er decil:** proporción de resultados por debajo del percentil 10 de la distribución; lo ideal es 0.10.
- **Colas p1 / p99:** proporción por debajo del percentil 1 y por encima del 99; lo ideal es 0.01 cada una.
- **Over en la línea justa:** probabilidad media de Over que da el modelo en su propia línea justa (mediana + 0.5), contra la frecuencia observada.

| Mercado | Error medio | Sesgo (IC 95%) | Cobertura 80% | CRPS | PIT, 1.er decil | Colas p1 / p99 | Over en la línea justa: modelo / real |
|---|---|---|---|---|---|---|---|
| PTS | 4.08 | **+0.16 [+0.03, +0.28]** | 0.854 | 2.75 | **0.127** | 0.007 / 0.012 | **0.427 / 0.401** |
| REB | 1.72 | 0.00 | 0.869 | 1.17 | 0.116 | 0.003 / 0.011 | 0.385 / 0.376 |
| AST | 1.20 | −0.02 | 0.904 | 0.80 | 0.117 | 0.002 / 0.009 | 0.345 / 0.337 |
| 3PM | 0.80 | −0.01 | 0.928 | 0.51 | 0.105 | 0.000 / 0.008 | 0.296 / 0.275 |
| 3PA | 1.40 | −0.03 | 0.911 | 0.93 | 0.103 | 0.002 / 0.007 | 0.369 / 0.345 |
| FGA | 2.49 | +0.03 | 0.872 | 1.69 | 0.109 | 0.005 / 0.010 | 0.419 / 0.412 |
| FGM | 1.55 | +0.04 | 0.885 | 1.04 | 0.118 | 0.004 / 0.010 | 0.378 / 0.362 |
| FTA | 1.38 | **+0.08 [+0.01, +0.15]** | 0.927 | — | — | — | 0.322 / 0.298 |
| PRA | 5.46 | +0.14 | 0.826 | 3.72 | 0.123 | 0.012 / 0.013 | 0.447 / 0.433 |
| PR | 4.99 | **+0.16 [+0.03, +0.28]** | 0.832 | 3.39 | 0.128 | 0.010 / 0.015 | 0.443 / 0.431 |
| PA | 4.53 | +0.14 | 0.846 | 3.06 | 0.124 | 0.009 / 0.012 | 0.438 / 0.418 |
| RA | 2.38 | −0.02 | 0.845 | 1.63 | 0.127 | 0.008 / 0.012 | 0.411 / 0.405 |

- **Las distribuciones están bien calibradas en conjunto:** los deciles del PIT van de 8.2% a 12.8%, y las colas están en torno al 1%.
- **Los intervalos del 80% cubren de más** (0.83–0.93). En parte es porque los conteos son discretos y el intervalo incluye sus extremos.
- **El único desvío sistemático** está en PTS y en las combinadas con puntos:
  - más resultados bajos de lo previsto (PIT, 1.er decil: 12.7%);
  - sesgo de +0.16 puntos;
  - el Over en la línea justa se sobreestima en unos 2.5 pp.
- **Titulares y suplentes:** error medio de PTS 5.30 contra 3.30; sesgo +0.06 contra **+0.22**. El sobrepronóstico se concentra en la banca.
- **Partidos con un regular fuera** (promedió 20 min o más y jugó en los últimos 21 días; 2,221 actuaciones):
  - PTS: error 4.29 contra 3.77 sin bajas; sesgo +0.18 contra +0.13.
  - PRA: 5.70 contra 5.09.
- **Peores equipos en PTS:** UTA (5.21) y MIL (5.13).
- **Peores jugadores** (5 o más partidos): todos subestimados (Barnes −10.5, White −7.6, Wembanyama −7.6). Son cambios de rol o de uso.

## 2. Qué tan precisos son los Game Markets

| | Error medio | Sesgo (IC 95%) | Cobertura 50 / 80 / 95% | CRPS | PIT, media |
|---|---|---|---|---|---|
| Puntos del local | 9.69 | **+2.47 [+0.51, +4.31]** | 0.48 / 0.84 / 0.94 | 6.70 | 0.44 |
| Puntos del visitante | 9.32 | **+1.92 [+0.02, +3.71]** | 0.53 / 0.79 / 0.97 | 6.55 | 0.45 |
| Margen | 10.32 | +0.55 [−1.43, +2.79] | **0.64** / 0.84 / **0.99** | 7.20 | 0.49 |
| Total | 15.63 | **+4.39 [+1.17, +7.41]** | 0.47 / 0.75 / 0.96 | 11.09 | **0.43** |

**Probabilidad de victoria:**
- Brier 0.2345 (un 50% fijo da 0.25) y log loss 0.664.
- Por bandas:

| Banda | Partidos | Proyectado | Real |
|---|---|---|---|
| 0.2–0.3 | 27 | 0.29 | 0.30 |
| 0.3–0.5 | 32 | 0.44 | 0.50 |
| 0.5–0.7 | 34 | 0.58 | 0.56 |
| **0.7–0.8** | **42** | **0.72** | **0.60** (sobreconfiado) |

**Líneas justas del propio modelo:**
- El local cubre el spread justo el 47.9% de las veces (bien centrado).
- El total justo termina en **Over solo el 39.3%** (debería ser cerca de 50%).

**Resultados extremos:**
- Márgenes de 20 o más: el modelo da **24%** y se observó **15.2%**.
- Prórroga: 3.6% proyectado contra 2.8% observado.

**Totales, pace contra eficiencia** (21 partidos con el diagnóstico guardado):
- Posesiones: 100.6 proyectadas contra 100.0 reales (+1.3 puntos de sesgo).
- Puntos por posesión: 1.131 contra 1.111 (**+3.8 puntos de sesgo**).
- El sesgo del total viene sobre todo de la **eficiencia**, no del ritmo.

**Con y sin un regular fuera** (124 / 21 partidos): error del total 16.1 contra 12.5; el sesgo es igual (+4.4 / +4.3).

## 3. Mercados mejor calibrados

| Grupo | Mercados | Estado |
|---|---|---|
| Mejor calibrados | REB, AST, 3PM, 3PA, FGA, FGM y RA | Sesgo dentro de ±0.05; PIT casi uniforme; Over en la línea justa a ±2 pp |
| Aceptables | PRA, PA | Sesgo pequeño |
| Aceptables | Margen | Centrado y spread justo al 48%, pero con la dispersión mal |
| Aceptables | Probabilidad de victoria | Mejor que el 50% fijo |

**Contra cuotas reales:** todos los mercados están **sin validar**, con 6 a 22 partidos por mercado:
- Moneyline y total: el modelo tiene mejor Brier que la casa sin vig (0.241 contra 0.251 y 0.231 contra 0.249), pero solo en 22 partidos.
- PRA, PR, PA y REB: el modelo está peor que la casa.
- **Team totals:** no hay cuotas liquidadas evaluables.

## 4. Mercados con sesgos importantes

1. **Total y team totals:** +4.4 puntos [+1.2, +7.4]; el Over en el total justo sale el 39%. Es el sesgo más grande y está demostrado.
2. **Dispersión del margen:**
   - La distribución es demasiado ancha: cobertura del 50% en 0.64 y del 95% en 0.99.
   - Blowouts: 24% proyectado contra 15% observado.
   - Probabilidades de victoria sobreconfiadas en la banda 0.7–0.8.
3. **PTS y combinadas con puntos:**
   - Sesgo de +0.16 (sobre todo en la banca: +0.22).
   - El Over en la línea justa se sobreestima unos 2.5 pp.
   - Hay más resultados bajos de lo previsto.

## 5. ¿Son coherentes las props y los Game Markets?

**Sí, por construcción y comprobado.** El simulador (`NBA_FULL_PLAYER_MONTE_CARLO_V1`) ya es un único partido simulado por iteración:
- guion latente del partido;
- minutos de jugadores;
- posesiones de ambos equipos;
- usos del equipo repartidos por uso individual;
- tiros por tipo, conversión y tiros libres;
- rebotes sobre los fallos reales de esa simulación;
- asistencias sobre canastas de compañeros;
- marcador.

`accounting_check` corre en **cada** snapshot, y si falla el snapshot se rechaza. Revisa que:
- los puntos del equipo sean la suma de los puntos de los jugadores;
- los rebotes no superen los fallos;
- las asistencias no superen las canastas de los compañeros;
- los minutos sumen 240 + 25 por prórroga.

**En los 145 snapshots:**

| Comprobación | Proyectado | Real |
|---|---|---|
| Suma de PTS de jugadores − puntos del equipo | 0.0 exacto (máximo 0.0) | — |
| Total − suma de team totals | 0.0 | — |
| P(victoria) − P(margen > 0) de la distribución guardada | 0.0 | — |
| Rebotes / tiros fallados | 0.927 | 0.925 |
| Asistencias / canastas | 0.642 | 0.656 |
| FGA / posesión | 0.877 | 0.875 |

**Dependencia entre jugadores** (prueba C, prerregistrada):

| Correlación | Real | Simulador | Veredicto |
|---|---|---|---|
| Residuos de los dos máximos anotadores de un equipo (285 casos) | −0.05 [−0.16, +0.06] | −0.09 | CONSISTENTE |
| Máximo anotador con los puntos de su equipo | 0.30 [0.19, 0.40] | 0.29 | CONSISTENTE |

Las combinadas salen de la distribución conjunta del jugador; no se suman probabilidades.

**Lesiones:** cuando no hay una probabilidad justificada para mezclar escenarios, se publican por separado. De 145 partidos: 133 en escenario único, 9 condicionales sin mezclar y 3 mezclas con probabilidades justificadas.

**Lo que hay que saber:**
- El margen y el total crudos del simulador son demasiado dispersos (desviación típica del margen: 21.3).
- Se reponderan las simulaciones completas hacia desviaciones medidas en datos reales (margen 14.8, total 18.1).
- Cada simulación conservada sigue siendo un partido íntegro y coherente.
- Ese objetivo del margen (14.8) es más ancho de lo que muestran los resultados (sección 4.2).

## 6. Monte Carlo (10,000 simulaciones)

4 partidos reconstruidos sobre una copia temporal de la base. Cada uno con 5 semillas × 4 tamaños más una referencia de 40,000.

| Comprobación | Resultado |
|---|---|
| Contabilidad | Correcta en todas las corridas |
| Reproducibilidad | Con la misma semilla, el resultado es idéntico; con otra semilla, distinto |
| Convergencia con 10,000 | Entre semillas, P(victoria) varía 0.4–0.8 pp, P(Over) del total 0.5 pp, total medio 0.2 pts y P(Over) del máximo anotador 0.3–0.7 pp |
| Tamaño efectivo tras la reponderación | 1.3 × n. No hay degeneración |
| Límites artificiales | Ninguna simulación en el piso de 60 posesiones; equipos entre 68 y 171 puntos; curtosis del total en torno a 0.1; asistencias recortadas, 0 |
| Incertidumbre de minutos | Desviación típica de minutos por titular: 4.2–5.9 |
| Correlaciones internas | Puntos con minutos del jugador 0.35–0.43; margen con minutos de los titulares del líder −0.06 a −0.29 (el blowout los sienta) |

- **El error de Monte Carlo es mucho menor que el error del modelo:** 0.2 puntos en el total medio, contra un error medio del total de 15.6 puntos.
- **Subir el número de simulaciones no mejora la precisión.**

## 7. Variables que provocan los errores más grandes

1. **Eficiencia de equipo (puntos por posesión):** explica la mayor parte del sesgo de +4.4 en totales.
2. **Tasas por minuto y reparto ofensivo** (V42): entre el 71 y el 92% del error de tiros y puntos de los jugadores.
3. **Cambios de rol y de uso no anticipados:** los peores casos de PTS, todos subestimados.
4. **Dispersión del guion del partido:** demasiados blowouts y confianza excesiva en la banda 0.7–0.8.
5. **Lesiones:** los partidos con un regular fuera tienen más error (PTS 4.29 contra 3.77; total 16.1 contra 12.5).

## 8. Experimentos

| | Experimento | Resultado |
|---|---|---|
| **B** | Ritmo y eficiencia | El shadow existente **STACK_V13_TOTALS** (entorno reciente de la liga) ya ataca el sesgo. En los mismos 22 partidos: sesgo **+0.85** contra +5.16 del Champion; Over en su total justo 0.50 contra 0.41; error medio 15.4 contra 15.9, diferencia [−2.2, +1.2], sin concluir. STACK_V5_PACE empeora (+0.2 [+0.07, +0.31]). **No hace falta otro shadow:** V13 debe seguir acumulando con su criterio prerregistrado. |
| **D** | Escala de la distribución del margen | Validación hacia adelante, 90 partidos de prueba. La cobertura mejora (50%: 0.66 → 0.53; 95%: 1.00 → 0.97) y el CRPS baja 0.06 [−0.15, +0.03], pero el Brier de victoria **empeora +0.003**. **FAIL.** La dispersión sola no es el problema: también falla la media del margen en los favoritos claros. |
| **C** | Coherencia | No requiere cambios: la coherencia es exacta y la dependencia es consistente con los datos. |
| **A** | Oportunidades de jugadores | No se corrió. V41 mostró que escalar los puntos con el volumen sobreestima la eficiencia de los tiros extra. Antes hay que **medir y prerregistrar** cómo cambia la eficiencia de un jugador con su volumen, solo con datos pregame. |

**Propuestas para prerregistrar después**, cada una por separado:
- **D2:** reestimar juntos la desviación objetivo del margen (14.8) y la contracción de la media de la calificación de equipos, con validación temporal. Criterio: CRPS del margen y Brier de victoria a la vez.
- **A1:** curva eficiencia–volumen por jugador, encogida hacia la liga. Criterio: error de PTS en el top 30 por volumen y de todos los jugadores sin empeorar REB ni AST.
- **PTS de la banca:** el sesgo de +0.22 se cruza con el reparto de minutos cuando falta un titular (V42). Se investiga dentro de A1, no como un shadow aparte.

## 9. Qué está demostrado y qué es hipótesis

**Demostrado** (prospectivo, IC por partido):
- El sesgo de totales y team totals (+4.4 y +2.0 a +2.5).
- El sesgo de +0.16 en PTS.
- La coherencia exacta entre props y mercados.
- La dependencia entre jugadores, consistente con los datos.
- La estabilidad del Monte Carlo.
- La dispersión excesiva del margen (coberturas y blowouts).

**Hipótesis:**
- Que STACK_V13_TOTALS corrija el total sin empeorar: 22 partidos.
- Que el sesgo de eficiencia se deba al entorno de liga y no a cada equipo: la división pace/eficiencia se apoya en solo 21 partidos.
- La causa de la sobreconfianza en la banda 0.7–0.8.
- Cualquier ventaja contra las casas: todos los mercados están sin validar.

## 10. Información que sigue faltando

- **Quintetos oficiales confirmados antes del inicio:** nba.com rechaza a GitHub.
- **Restricciones de minutos:** ninguna fuente gratuita las publica.
- **Play-by-play oficial:** sin él, las tasas por zona y la posesión en cancha quedan atrasadas («Estadísticas incompletas»).
- **Más cuotas liquidadas** para validar contra el mercado: hoy 6 a 22 partidos por mercado, y ninguno de team totals.
- **Diagnóstico pace/eficiencia guardado en más partidos:** hoy 21.

## 11. Automatización

Todo corre en GitHub Actions:
- captura temprana de cuotas (V37);
- ventanas 6H, T−90, T−30 y T−10 (V42, ruta rápida);
- reporte oficial de lesiones cada ciclo;
- verificación del calendario (V38);
- liquidación automática;
- informes de precisión.

Las auditorías de este informe corren en `research-audit`, aparte de los ciclos. Desde V42, los informes pesados se posponen cuando falta poco para un inicio.

## 12. Qué implementar primero

1. **El sesgo de totales**, que ya tiene candidato: dejar acumular **STACK_V13_TOTALS** con su criterio prerregistrado. Si lo cumple, se pide autorización para promoverlo; nada se promueve solo.
   - Arregla a la vez total, team totals y el Over en la línea justa.
   - Las props reaccionan de forma coherente, porque la eficiencia del equipo es la que reparte los puntos.
2. **Prerregistrar D2** (dispersión y media del margen) antes de mirar resultados nuevos.
3. **Prerregistrar A1** (eficiencia según volumen) antes de tocar el reparto ofensivo.

Champion, V11, A2 y los snapshots siguen intactos.

## 13. Prerregistro de D2 y A1 (5 dic 2026)

Los criterios están en el código, en `scripts/eval/v43_prereg.py`. El commit de esta sección es la prueba de fecha: se registraron **antes** de calcular cualquier resultado de D2 o A1.

**Reglas comunes:**
- **Muestra que decide:** solo partidos con fecha **desde el 6 dic 2026**, es decir, jugados después del registro.
  - Hacen falta al menos 30 partidos NBA; con menos, el estado es PENDING.
- **Ajuste de parámetros:** cada partido usa solo partidos de fechas anteriores.
- **Intervalos:** IC 95% por bootstrap sobre partidos NBA.
- **Datos previos al 6 dic:** se informan como EXPLORATORIOS, porque ya se vieron en V43, y nunca deciden.
- **Alcance:** no se toca el Champion ni la página.
- **Un PASS** solo permite proponer un shadow prospectivo, que también requiere tu aprobación.

**D2: media y dispersión del margen, juntas**
- **Transformación:** se aplica a la distribución publicada del margen.
  - Fórmula: Z = s·μ + k·(X − μ).
  - Valores posibles: s ∈ {0.70 … 1.10} y k ∈ {0.70 … 1.20}, en pasos de 0.05.
- **Elección de (s, k):** el par con menor CRPS medio en fechas anteriores. Si hay menos de 40 partidos previos, s = k = 1.
- **PASS** si se cumplen las dos:
  - el CRPS del margen (D2 − Champion) tiene IC con límite superior < 0;
  - el Brier de P(victoria local) (D2 − Champion) tiene IC con límite superior ≤ 0.
- También se informan la cobertura 50/95% y la tasa de blowouts.

**A1: eficiencia según volumen en los puntos**
- **Volumen proyectado:** v = FGA proyectados + 0.44·FTA proyectados.
- **Volumen previo:** u = media de (FGA + 0.44·FTA) en los últimos 15 partidos jugados antes de la fecha. Requiere 5 o más partidos y u ≥ 3.
- **Desviación:** dev = recorte(v/u − 1, −0.5, +0.5).
- **Puntos ajustados:** PTS·(1 + β·dev). El volumen no cambia.
- **β:** pendiente de mínimos cuadrados, sin intercepto, del error en puntos sobre PTS·dev en fechas anteriores, encogida por n/(n + 500).
- **Grupos:** T1 = u ≥ 15 (anotadores de alto volumen); ALL = todos.
- **PASS** si se cumplen las tres:
  - el error medio de PTS en T1 (A1 − Champion) tiene IC con límite superior < 0;
  - el de ALL tiene IC con límite superior ≤ +0.01;
  - el sesgo absoluto de ALL no crece más de 0.05.

**Limitación declarada:**
- D2 y A1 son postprocesamientos de la distribución congelada.
- D2 solo afecta margen, moneyline y spread; no los minutos por blowout. A1 solo afecta PTS.
- Si pasan, el shadow tendría que aplicar el cambio dentro del simulador para mantener la coherencia entre props y mercados.
