# V56 — Actualización integral de V18-B (2026-12-31)

V18-B sigue siendo el único modelo principal. No hay modelo, STACK ni shadow nuevo. El Champion (`9de0a484995c0a49`), los
snapshots congelados y las evaluaciones pasadas no cambian.

## Qué cambia

| Área | Cambio | Alcance |
|---|---|---|
| Plantillas | Las actas se leen de la más antigua a la más nueva; un acta vieja ya no devuelve a un jugador a su equipo anterior (`roster/sync.py`, `live_forecast.py`) | Datos de entrada, todos los modelos |
| Traspasos y cortes | `transactions_cycle.py` lee la lista de Wikipedia (CC BY-SA 4.0) cada 3 h. Solo se aplica un traspaso con fecha y cita de NBA.com; los «Reported» se muestran y no se aplican | Solo V18-B |
| Bajas arrastradas | Hasta que sale el parte del partido se mantiene la última ausencia oficial (`pipeline/availability.py`) | Solo V18-B |
| Distribución | Probabilidades y medias «si juega»: se retiran las simulaciones en las que no jugó (`sim/conditional.py`) | Lectura de snapshots de V18-B; lo guardado no cambia |
| Estados | Una ventana pendiente es «Actualización pendiente» (precaución), no un bloqueo | Página |
| Explicación | `results/changes.py`: diferencia con el cálculo anterior y con el primero, y qué entradas cambiaron | Página |
| Equipos | `teams.json` y vista «Equipos» | Página |
| Ciclo | 14 shadows con prueba concluida dejan de congelarse; sus bases quedan comprimidas en la rama de estado y no se pierden | Operación |

## Regla de traspasos

Un traspaso cuenta desde el día siguiente al anuncio: el 16 de diciembre Dunn y Hachimura jugaron para el equipo que los
traspasó ese día. El día siguiente el jugador figura en el equipo nuevo, sin minutos: ninguno de los dos jugó el 17. La regla
sale de un solo traspaso, así que es una convención operativa y no un efecto medido.

## Evidencia

* Bajas arrastradas (snapshots congelados): noviembre 1.115 casos, jugó el 12,2 %, MAE de minutos 8,46 → 2,49; diciembre 1.633
  casos, 12,8 %, 7,84 → 2,42. Los motivos de un solo partido (enfermedad, descanso, personal, regreso a la competición) se
  excluyeron después de ver los motivos, con grupos pequeños.
* Distribución «si juega», V18-B, jugadores que jugaron, 142 partidos desde el 11 de diciembre, 34.078 pronósticos, línea de
  referencia = mediana de sus últimos 10 + 0,5 (no es línea de casa). `scripts/eval/v56_monitor.py`:

| Grupo | CRPS | Log loss | Sesgo |
|---|---|---|---|
| Todos | 2,063 → 2,023 | 0,6628 → 0,6463 | −0,21 → +0,11 |
| Estrella | 2,808 → 2,808 | 0,6471 → 0,6473 | +0,14 → +0,15 |
| Titular secundario | 2,299 → 2,293 | 0,6543 → 0,6544 | −0,03 → +0,02 |
| Rol | 1,902 → 1,886 | 0,6476 → 0,6457 | −0,06 → +0,18 |
| Suplente | 1,594 → 1,430 | 0,7085 → 0,6341 | −0,80 → +0,05 |

* Ubicación y dispersión: desviación típica del PIT de 1,02 a 1,06 veces la ideal. Las distribuciones no son anchas ni
  estrechas de forma material; el error de los suplentes era de ubicación (los ceros de «no jugó»).

* Líneas reales (150 partidos, 29 nov – 30 dic, 2.933 líneas de jugadores que jugaron): log loss 0,6898 → 0,6892, diferencia −0,0006
  [−0,0016, +0,0004]; casas sin margen 0,6900. La corrección no mejora de forma demostrable las líneas de las casas, que casi solo
  cubren a jugadores que juegan siempre. Su efecto está en suplentes, sin apenas líneas.

Un traspaso o una ausencia oficial que el último snapshot no usó provoca una reevaluación en el ciclo siguiente
(`Autopilot.evidence_news`), sin esperar a la próxima ventana.

## Lo que no se cambió

* Under de superestrellas: con 348 líneas reales de puntos el Over real fue 48,3 % y el modelo daba 45,6 %; en todos los
  mercados de estrellas el real fue 43,7 % y el modelo 45,9 %. No hay base para empujar hacia el Over.
* Rebotes de estrellas: +0,37 [+0,08, +0,67] por encima de lo real. Queda señalado; corregirlo exige validación previa.
* No hay ventaja demostrada sobre las casas: ningún mercado se marca como VALOR.
* Los cambios de entrenador solo se muestran; el modelo no tiene un factor de entrenador.

## V57 · traspasos comprobados y créditos cerca del partido (31-dic-2026)

- **Traspasos.** Una cita encontrada en Wikipedia ya no mueve a nadie. Solo se aplican los movimientos cuyo comunicado de NBA.com
  se abrió y se leyó (`nba_platform/roster/verified_releases.json`) o los que ya muestra un acta o un reporte oficial de lesiones.
  Los demás se quedan en su equipo, con la precaución `B_TRADE_UNCONFIRMED`.
- **Créditos de The Odds API.** El plan V37 compraba líneas hasta 24 h antes; una cuota vale 90 minutos, así que caducaban antes del
  partido. Ahora solo se gasta en los últimos 95 minutos, una vez por partido y mercado: PTS, luego REB, AST, 3PM y PRA.
  El margen de seguridad baja con los días que quedan del mes y manda el contador del propio proveedor.
- **Titulares cuando falta otro.** El motor aprende quién sale de inicio «cuando falta X» con pocos partidos. Con Hunter fuera, Keegan
  Murray pasaba al banquillo (26,4 → 18,4 min). Ahora un titular habitual conserva al menos su puntuación normal (`start_floor`, solo V18-B).
  Prueba hacia delante con historial completo, 94 partidos de nov-dic en los que cambia el quinteto (periodo de confirmación):
  MAE de minutos 5,32 → 5,00 [−0,49, −0,13]; CRPS de PRA 4,27 → 4,16 [−0,22, −0,01]; AST y FGA también mejoran; PTS y REB sin
  diferencia clara. Quintetos acertados 87,8 % → 89,1 % (818 equipos-partido). En 2025-26 la dirección es la misma, sin significación.
  La alternativa «últimos 5 partidos» también mejora y acierta más titulares, pero cambia muchos más partidos: queda como mejora aparte.


## V58 — sensibilidad al contexto (solo V18-B)

- `use_gamma=1.062`, `use_gamma_miss=0.116`: el reparto de posesiones entre los que están en pista favorece algo más a los jugadores
  de uso alto, y más cuando falta un anotador habitual. El total del equipo no cambia. Ajustado por verosimilitud solo con 2025-26.
- `start_mix`, potencia 4: con el quinteto sin confirmar, la titularidad se sortea en cada simulación según su probabilidad, en vez de
  dar por seguro un quinteto (los titulares previstos salían ~1 minuto altos y los suplentes ~0,6 bajos). Potencia elegida por MAE en 2025-26.
- Holdout nov–dic 2026 (4.902 jugador-partido, una de cada dos fechas), CRPS antes → después [IC 95 % de la diferencia]:
  MIN 3,270→3,223 [−0,066, −0,030]; PTS 3,028→3,013 [−0,026, −0,004]; REB 1,266→1,261 [−0,009, −0,001];
  PRA 4,000→3,977 [−0,038, −0,008]; FGA 1,786→1,770 [−0,024, −0,009]; AST, FTA, 3PA y 3PM sin cambio significativo.
- Descartado: el mismo ajuste en asistencias (`ast_gamma`); mejoraba la media pero empeoraba a los máximos anotadores.
- `config_news` vigila ahora también los ajustes de reparto.
- Prueba de sensibilidad (estrella = más minutos × uso; ausencias oficiales reales, 213 partidos-equipo de 2025-26 y 255 de nov–dic 2026):
  el cambio medio de los compañeros coincide con el real (PTS 8,91→10,51 previsto, 10,39 real). A los de uso ≥25 % les faltaban ~0,5 FGA
  y ~0,4–0,5 PTS sin la estrella; con V58 el error queda entre −0,2 y +0,1.
- Límite conocido: a los más beneficiados (subida prevista >3 PRA) se les suma 4,5 y ganan 3,0–3,4. `start_mix` con potencia 2 se probó en
  2025-26 y apenas lo cambia; no se activó.
- Titulares que vuelven tras ≥5 partidos fuera: minutos previstos 25,0 y 25,8, reales 24,4 y 24,0 (5–9 partidos); solo el 47–69 % sale de
  titular. Sus minutos bajos son correctos y no se corrigen.
