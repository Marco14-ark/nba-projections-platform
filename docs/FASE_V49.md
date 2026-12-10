# V49 — correcciones operativas y challengers (2026-12-09)

Commits: 75e9db3, e42b9d0, el commit del disparador neutral y este documento. Ciclo 48426216031 OK.
Investigación: corrida 48424986302 (`research-audit` opción `v49`).

## Correcciones operativas (activas)
- **Cancha neutral (final NBA Cup, 0062600001).** `is_neutral()` (referencia oficial de la Copa) anula la ventaja de local en:
  - el ancla de rating (`PointDiffRating.margin`, `LineupRating.predict`: el bono ofensivo se reparte 50/50);
  - el guion de rotación (`margin_draws`, `rating_margin`);
  - la eficiencia de tiro (`home_eff`).

  El hash MODEL y el contexto del snapshot llevan la bandera. Un partido neutral con un snapshot previo sin la bandera se reevalúa una sola vez. Los demás partidos no cambian (su hash es idéntico). Ningún snapshot histórico se modificó.
- **Alerta de estadísticas congeladas.** `health.py OFFICIAL_STATS_STALE`: WARN pasadas 18 h y CRITICAL pasadas 48 h desde que terminó el partido oficial más antiguo que falta. Un CRITICAL abre un issue y pone el run en rojo. También aparece un banner en la página y `meta.official_stats`.
- **Liquidaciones del 29 nov.** 10/10 partidos del Champion liquidados (6 por `CONDITIONAL_MATCHED`). Del 27 nov al 8 dic: 72/72.

## Challengers (no promovidos)
- O/U, prerregistrados para CHAMPION y V14 desde 2026-12-10, con un mínimo de 30 partidos:
  - PLATT, que debe tener el CI superior del log loss por debajo de 0 y el del Brier en 0 o menos;
  - WIDEN, con el mismo criterio.
- E1 sigue en prueba desde 2026-12-09.
