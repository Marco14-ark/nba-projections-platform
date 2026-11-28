# Plan B: captura desde el navegador cuando nba.com bloquea a GitHub Actions

Desde el 2026-11-28 06:03 UTC, Akamai (protección anti-bots de cdn.nba.com) responde 403 "Access Denied" a las
descargas automáticas del runner de GitHub Actions. Desde un navegador real en una página de nba.com los mismos
datos públicos cargan con normalidad. No se disfrazan peticiones para saltarse el bloqueo.

## Flujo

1. En el navegador integrado de la app de Claude, en `https://www.nba.com/schedule`, se ejecuta
   `scripts/mac/capture_bundle.js` (ritmo humano, pausas de 300–400 ms). Produce `nba_capture.json`:
   calendario, último reporte oficial de lesiones (PDF), box scores pregame (≤ 2.5 h antes del inicio),
   finales recientes con jugada por jugada y plantillas oficiales. Lo que no responde 200 queda como faltante.
2. `python scripts/mac/push_capture.py nba_capture.json` lo comprime sin modificarlo y lo deja como único archivo
   de un commit huérfano en la rama `inbox` (sin crecer el historial), y lanza `nba-cycle`.
3. En la nube, solo si la descarga propia falla, `scripts/ci/inbox.py` toma la captura más reciente no usada:
   - se usa una sola vez (registro en `state/data/live/inbox_consumed.json`);
   - con más de 3 h de antigüedad solo archiva finales y liquida (`--no-forecast`), nunca congela pronósticos;
   - con más de 72 h se ignora.
4. Los snapshots se congelan con la hora real de la corrida (nunca se fechan hacia atrás) y siguen exigiendo
   creación antes del inicio. La página de estado muestra "fetch: fallback" y el aviso correspondiente.

## Cuándo repetirlo

Mientras dure el bloqueo, 1–2 veces al día en días con partidos: una captura a media mañana (ET) y otra
~1–2 h antes del primer partido, para que entren reporte de lesiones y titulares. El receptor local
(`receive_capture.py`) existe, pero el navegador integrado bloquea peticiones de páginas externas a localhost,
por eso se usa la descarga.
