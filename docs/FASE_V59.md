# V59 · Ciclos rápidos y T−10 garantizado (2026-12-31)

Cambio solo operativo: ningún modelo, probabilidad, snapshot ni evaluación cambia. Champion intacto. 10,000 simulaciones por partido.

## Tres trabajos con colas separadas
| Workflow | Qué hace | Puede retrasar un T−10 |
|---|---|---|
| `pregame-fast.yml` | De guardia todo el día. T−19: descarga y descomprime. T−12: parte de lesiones, titulares e inactivos oficiales, V18-B y Champion, cuotas ya compradas, página. Comprueba la hora real en la URL pública. | — |
| `nba-cycle.yml` | Captura → modelos → cuotas → **página** → liquidación → estado. | No: otra cola, y su publicación conserva siempre el T−10 más reciente |
| `maintenance.yml` | Auditorías e informes pesados (≥ 2 h entre ejecuciones). Nunca escribe el estado; deja JSON en la rama `reports`. | No |

## Garantías
- La rama `fastlane` lleva `packs/` (filas nuevas de las bases, cifradas), `site/` (evaluación pública por partido) y `t10_log.jsonl`.
- Cada ciclo normal fusiona los paquetes: solo filas que no tiene, nunca modifica ni borra (`nba_platform/ops/fastlane.py`).
- Las dos vías publican con `--force-with-lease`: si la página cambió entretanto, se rehace encima de la nueva.
- Si las entradas relevantes no cambiaron no hay Monte Carlo: se conserva el snapshot y se anota la revisión (`revalidated`).
- Un partido empezado sin T−10 medido en la página antes del salto es un incidente `T10_NOT_PUBLISHED` (`data/t10.json`, `health.json`).
- Respaldo: el temporizador sigue lanzando un ciclo normal en T−10; si la vía rápida ya terminó, no repite nada.
- Las bases de los 14 modelos concluidos siguen en la rama `state`, sin descargarse; guardar falla si alguna cambia (`state_tool.py save`).

## Seguimiento prospectivo de V58
`scripts/eval/v58_tracking.py` → `data/v58_tracking.json`. Solo snapshots con la configuración V58. Fijado antes de ver resultados:
nada se concluye con menos de 150 partidos (calibración con cuotas: 1,500 props de 100 partidos). Mejora solo si el IC 95 % del cambio en
CRPS, medido como distancia al Champion antes y después de V58, queda por debajo de 0.
