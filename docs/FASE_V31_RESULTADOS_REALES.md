# V31: primeros resultados reales de Champion, V14 y V15

Estado al 2 dic 2026, 16:00 UTC. **Todas las conclusiones son provisionales**: son 5 partidos, y la primera revisión pide 30. Ningún modelo, probabilidad o snapshot cambió, y nada se promovió.

Este documento es público, así que solo trae agregados y proyecciones propias. El detalle con las líneas de las casas va en el artefacto privado del workflow `research-audit` (opción `three_way`).

## Muestra

**Partidos del 1 dic:** 8.

| Partido | Estado |
|---|---|
| 0022600321, 322, 323, 324 y 325 | **Evaluados.** Box final verificado (Highlightly) y los tres modelos congelados antes del inicio. |
| 0022600319 y 0022600320 | Fuera. Empezaron a las 00:00 UTC y el primer snapshot de V15 es de las 00:08 UTC, así que V15 no tiene pronóstico pregame. |
| 0022600326 | **PENDING.** La verificación rechazó el box de Highlightly por un jugador con minutos que no está en nuestro registro (Cam Thomas). No se relajó la regla. Se resuelve con el box oficial o cuando el jugador quede registrado. |

- **Jugadores:** 97 actuaciones de 97 jugadores. Son las mismas para los tres modelos en todos los mercados.
- **Partidos del 2 dic:** todavía no se juegan.
- **Titularidad:** estos boxes de Highlightly no la traen, así que se usa el rol que tenía cada modelo antes del partido (CORE, ROTATION o FRINGE).

## Precisión (97 actuaciones, 5 partidos)

| Métrica | Champion | V14 | V15 |
|---|---|---|---|
| PTS MAE | 4.30 | **4.26** | 4.29 |
| PTS sesgo | −0.21 | **−0.19** | −0.23 |
| REB MAE | 1.71 | **1.70** | 1.70 |
| AST MAE | 1.49 | 1.49 | **1.48** |
| 3PM MAE | 0.92 | **0.91** | 0.92 |
| PRA MAE | 5.41 | **5.37** | 5.38 |
| FGA MAE | 2.57 | **2.55** | 2.59 |
| 3PA MAE | 1.38 | **1.35** | 1.39 |
| FTA MAE | **1.55** | 1.55 | 1.55 |
| Minutos MAE | **3.54** | 3.58 | 3.58 |

- **PTS pareado** (Δ |error| frente al Champion; IC 95% agrupado por partido, con solo 5 grupos):
  - V14: −0.042, IC [−0.125, +0.037].
  - V15: −0.008, IC [−0.073, +0.032].
- Los dos intervalos incluyen 0, así que no hay ganador.
- Las diferencias son de centésimas porque los tres modelos comparten los minutos, y los minutos explican la mayor parte del error.

## Principales anotadores (top 15 por volumen pregame)

| Rango | Jugador | Champion | V14 | V15 | Real | Más cercano |
|---|---|---|---|---|---|---|
| 5 | Scottie Barnes | 21.9 | 23.2 | 22.3 | 39 | V14 |
| 7 | Jalen Brunson | 24.9 | 25.3 | 24.7 | 27 | V14 |
| 8 | Giannis Antetokounmpo | 26.1 | 26.4 | 26.1 | 27 | V14 |
| 13 | Devin Booker | 23.8 | 24.5 | 23.7 | 13 | V15 |
| 20 | Deni Avdija | 17.2 | 18.6 | 18.0 | 20 | V14 |
| 25 | Nickeil Alexander-Walker | 19.9 | 21.1 | 20.0 | 17 | Champion |
| 31 | Jalen Johnson | 21.5 | 21.8 | 21.5 | 29 | V14 |
| 37 | Alperen Şengün | 19.3 | 19.2 | 19.1 | 19 | V15 |
| 40 | Darius Garland | 17.9 | 17.8 | 17.6 | 28 | Champion |
| 41 | Karl-Anthony Towns | 20.4 | 20.2 | 20.5 | 23 | V15 |
| 48 | Immanuel Quickley | 17.5 | 17.7 | 17.5 | 15 | V15 (empate práctico con el Champion) |
| 49 | Kevin Durant | 20.9 | 21.1 | 21.1 | 23 | V14 |
| 54 | Bam Adebayo | 18.6 | 18.6 | 18.7 | 8 | Champion |
| 63 | Ayo Dosunmu | 19.1 | 19.7 | 19.4 | 6 | Champion |
| 64 | Jaden McDaniels | 16.3 | 16.9 | 16.1 | 17 | V14 |

**Resumen del top 15:**

| | Champion | V14 | V15 |
|---|---|---|---|
| Sesgo (proy − real) | −0.38 | **+0.07** | −0.31 |
| MAE | 5.73 | **5.64** | 5.69 |
| Veces más cercano | 4 | **7** | 4 |

- **Top 30 (T1, 6 jugadores):** proyección − real de −1.54 en el Champion, −0.65 en V14 y −1.36 en V15. El IC del Champion es [−8.6, +5.3], así que no hay evidencia todavía.
- **Volumen T1:** el Champion proyectó 16.2 FGA frente a 20.3 reales (V14 17.0). El uso proyectado fue 18.9 frente a 22.7 real.
- **Reparto de FGA:** la parte de T1 en los FGA del equipo fue 0.138 real, frente a 0.116 en el Champion, 0.121 en V14 y 0.117 en V15. La dirección coincide con el sesgo histórico de V29, aunque gran parte la explica Barnes (32 FGA).

## Over/Under con líneas reales (solo PTS, capturadas antes del inicio)

- **Muestra:** 86 props mostradas y 73 liquidadas en 5 partidos, una línea por jugador, sin pushes.
- **No son 73 decisiones independientes:** las props del mismo partido están correlacionadas, así que la muestra efectiva se acerca a 5 partidos.
- **Over real:** 53.4%.

| | Champion | V14 | V15 |
|---|---|---|---|
| Overs acertados / favorecidos | 20/32 (62.5%) | 19/31 (61.3%) | 21/34 (61.8%) |
| Unders acertados / favorecidos | 22/41 (53.7%) | 22/42 (52.4%) | 21/39 (53.8%) |
| Brier (casa sin vig: 0.2495) | 0.2446 | **0.2422** | 0.2453 |
| Desvío de calibración (ponderado por rango) | 0.063 | **0.044** | 0.077 |
| Proyección − línea | +0.32 | +0.36 | +0.31 |
| ROI hipotético, lado favorecido | +7.8% | +5.3% | +7.9% |
| Top 30: Unders acertados / favorecidos | 4/6 | 3/5 | 4/6 |

- **¿Favorece Unders que pierden?** En el top 30, el Champion favoreció el Under en los 6 casos y ganó 4. Perdieron Barnes (39 puntos) y Brunson (27, apenas por encima de su línea).
  - En el top 15, solo 6 de 15 jugadores superaron su línea.
  - Con esta muestra no se ve un patrón de estrellas que rompen las líneas de forma sistemática.
  - Aun así, en todos los props el Under es el lado más débil (≈ 53% frente a ≈ 62% del Over), lo que conviene vigilar.
- **ROI:** es puramente descriptivo, con cuotas verificadas y 5 partidos. No es una ventaja validada.

## Mayores errores de PTS (Champion)

| Jugador | Real | Champion | Qué pasó |
|---|---|---|---|
| Scottie Barnes | 39 | 21.9 | **Volumen.** 32 FGA contra 17.5 proyectados, con eficiencia normal (1.17 pts por intento contra 1.12). V14 lo sube solo +1.2. |
| Klay Thompson | 27 | 12.4 | **Triples.** 16 3PA contra 7.5 y 7 3PM contra 2.8. |
| Toumani Camara | 26 | 12.5 | **Minutos y tiro.** 38 minutos contra 32.1; 6 triples contra 2.2. |
| Jordan Hawkins | 18 | 4.7 | **Rol.** 31 minutos contra 10.3. Era FRINGE con P(DNP) 0.20. Probablemente faltó alguien de la rotación, pero la lista de inactivos oficial no está en estos boxes, así que no está comprobado. |
| Ayo Dosunmu | 6 | 19.1 | **Eficiencia.** Minutos y FGA normales (37 y 14), pero 0/5 en triples y 0.42 pts por intento. |

- Les siguen Dyson Daniels (0 contra 13.0, con 1 FGA en 35 minutos), Jalen Smith, Booker (13 contra 23.8; 6.5 FTA proyectados y 2 reales) y Adebayo (7 FGA contra 13.5).
- **Ninguno tenía una lesión o un estado distinto de AVAILABLE antes del partido.**
- **¿V14 o V15 corrigen el error, o solo mueven la proyección?** En los 20 mayores errores:
  - V14 mueve PTS 0.35 de media. Queda más cerca en 9 de 20 y reduce el error 0.06.
  - V15 mueve 0.14. Queda más cerca en 8 de 20 y lo empeora 0.06.
  - Estos errores vienen de picos de volumen, de rol o de acierto que ningún modelo anticipa. Ni V14 ni V15 los corrige: solo desplazan la proyección unas décimas.
- **Por rol:**
  - FRINGE: 13.2 minutos reales contra 9.1 proyectados.
  - ROTATION: 23.0 contra 22.0.
  - CORE: 32.5 contra 32.0.
  - El sesgo de minutos (−1.46) viene sobre todo de los suplentes de poca rotación, y es igual en los tres modelos.

## Separación de periodos

- **Prospectivo (esta sección):** partidos desde el 1 dic 2026. Se publica en Results › Advanced Analysis › Champion vs V14 vs V15.
- **Desarrollo de V14 y V15, y backtest histórico:** siguen en `docs/FASE_V29_SESGO_UNDER.md` y `docs/FASE_V30_TRES_MODELOS.md`. Nunca se mezclan con lo prospectivo.

**Faltan 25 partidos** comunes con box final para la primera revisión.
