# V60 — Fiabilidad y validación prospectiva (2027-01-01)

Sin modelos nuevos. V18-B y su calibración no cambian (huella V58 `7913d9c6979b5405:447462bb3727d198`); el seguimiento de V58 conserva reglas y mínimos.

## Auditoría de lesiones y titulares de última hora (164 partidos, 11-dic a 31-dic)
- 1.610 estados de baja oficiales: ninguno se proyectó jugando.
- 282 quintetos confirmados (equipos-partido): 279 usados tal cual; los otros 3 tenían un titular recién traspasado que no estaba en la plantilla.
- 280 de los 282 quintetos confirmados fueron los reales (dos cambios posteriores a la última captura).
- Los minutos de cada equipo suman el total del partido en todos los casos.

## Errores operativos corregidos
1. **Recién llegados sin proyección.** La plantilla salía de la última acta del equipo, así que un fichaje o traspaso sin línea en el parte oficial no existía
   hasta jugar su primer partido. Ahora, cuando la NBA publica la lista previa con los cinco titulares, esa lista manda (`pipeline/availability.py`, `PREGAME_BOX`).
   Un OUT oficial sigue mandando. Repetición con la plantilla que tenía cada snapshot: 14 añadidos (10 jugaron), 6 retirados (ninguno jugó), 12 de 164 partidos;
   el error de minutos bajó en los 5 partidos recalculados. La lista usada en la repetición es la del acta final; la previa puede diferir.
2. **Personas que no son jugadores.** Las técnicas y expulsiones de entrenadores creaban filas de "jugador" (48 en 506 partidos, 3 con 12 minutos inventados).
   Se descarta a quien no está en el acta oficial (`sources/cdn_jsonl.py`). Ninguna estadística de un jugador real cambia. Es un dato de entrada común: también lo recibe el Champion.
   Las filas antiguas de las bases no se reescriben.
3. **Huecos entre ciclos** (385 min el 1-ene). GitHub omite la mayoría de ejecuciones programadas; el temporizador ahora dispara un ciclo 50 min después de la última publicación
   si no hay una ventana cercana (`scripts/ci/next_window.py`).
   Si ya hay un ciclo en cola o en marcha, el latido no pide otro. `nba-cycle` tiene su propia cola: nunca corren dos a la vez ni se cancela uno empezado.
   Verificado el 2-ene: primer disparo real a las 03:13:17Z, un solo ciclo, ninguno cancelado y 3.620 snapshots previos idénticos.
   Incidente: a las 01:21Z el temporizador horario volvió a disparar la ventana de las 01:20Z (ciclo redundante, en serie, sin daño). Ahora no dispara si el ciclo de esa ventana sigue vivo.

## Observado, sin cambiar
- Al cuadrar los 240 minutos, el exceso se reparte según la incertidumbre de cada uno, y un recién traspasado puede perder casi todos los suyos (Hachimura, 19-dic). Sesgo medio en sus 3 primeros
  partidos: -0,8 min (IC95 -3,4 a 1,9; n=35). No está demostrado; cambiarlo sería un cambio predictivo.
- Corrección (2-ene): esa media mezcla suplentes y titulares. En traspasados que ya jugaban 20 min o más, los 3 primeros partidos salen cortos: proyectados 22,5, reales 24,9, sesgo -2,4 min
  (IC95 por jugador -4,8 a -0,1; n=19, 9 jugadores). Con titularidad confirmada, -0,4 (n=10). Muestra pequeña: no se cambia nada.
- Caso Davis (BKN@GSW, 3-ene): el motor le estima 32,9 min antes del cuadre y 18 después, también si se confirma como titular. Causa: la incertidumbre ampliada por cambio de equipo
  (`new_team_sigma_c`) pesa en el reparto del exceso. Equipo y disponibilidad son correctos; los minutos deben leerse como poco fiables.

## Informe
`data/v58_tracking.json` añade `separate`: medias, distribuciones y Over/Under por separado, por rol, para V58 y antes. Es descriptivo; no emite veredictos.
