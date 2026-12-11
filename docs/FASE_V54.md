# V54: un solo modelo principal (V18-B). Presupuesto de error y primera corrección (2026-12-11)

**Estrategia:**
- Desde ahora no se crean modelos, shadows ni challengers nuevos.
- Todo el trabajo se hace sobre V18-B.
- El Champion queda intacto como referencia (huella `9de0a484995c0a49`).
- V14 se usa solo para comparar.

## 1. Dónde pierde precisión V18-B

Fuente: `scripts/research/v18b_error_budget.py` (workflow `v18b-research`, corrida 48891986174).
- Usa el walk-forward Monte Carlo completo de V53, con 10,000 simulaciones.
- Periodo exploratorio: 267 partidos (1 nov–10 dic 2026). Holdout: 209 partidos de 2025-26.
- Resultado completo en `docs/validation/v54/v18b_error_budget.json`.

**Cuánto del error cuadrático de cada mercado desaparecería con información perfecta:**

| Mercado | ECM | Con los minutos reales | Con las oportunidades reales (FGA + 0.44·FTA) | Resto (eficiencia + ruido) |
|---|---|---|---|---|
| PTS (exploratorio) | 33.2 | −30% | −34% más | 36% |
| PTS (holdout) | 33.9 | −29% | −36% más | 35% |
| PRA | 55.3 / 57.3 | −44% / −43% | — | — |
| REB | 5.9 / 6.1 | −25% / −26% | — | — |
| AST | 3.2 / 3.3 | −14% / −15% | — | — |

**Minutos de todos los jugadores disponibles:**
- MAE: 5.07 (exploratorio) y 4.43 (holdout).
- El 12% de los casos tiene errores de 10 minutos o más, y ese 12% concentra el **61% / 56%** del error cuadrático.
- El sesgo sistemático por segmento explica menos del 1%. Los errores grandes no se arreglan con un ajuste de promedio: vienen de información que falta al congelar (quién es titular, quién no juega).

**Producción (auditoría de titulares, 350 equipo-partidos, último snapshot pregame):**
- Con quinteto confirmado: **99.3%** de titulares correctos.
- Solo proyectado: **88.2%**.
- Cada titular equivocado cuesta en promedio unos ±9 minutos, unos ±3.6 puntos y unos ±1.6 rebotes.
- **Desde el 1 dic, el 100% de los partidos se congeló sin quinteto confirmado.**
- El log de calidad de datos muestra todas las capturas de la nube **DEGRADED** del 28 nov al 11 dic a las 16:09 UTC: cdn.nba.com rechazaba a GitHub, así que no hubo box pregame (titulares e inactivos oficiales).
- Desde las 18:04 UTC del 11 dic vuelven a ser FULL.

## 2. Los tres errores con mayor impacto

1. **Minutos por falta de información al congelar** (titulares e inactivos). Explican alrededor del 30% del error de PTS y el 43% del de PRA. Los errores grandes vienen de titulares mal proyectados y de rotaciones con bajas:
   - Suplentes con baja clave: −7 a −9 minutos en los casos grandes.
   - Titulares secundarios con baja: +5.
2. **Sobreconfianza de las probabilidades Over/Under.** Una recalibración ideal ganaría hasta 0.008–0.020 de log loss por mercado (PRA 0.017/0.020, REB 0.012/0.019, PTS 0.008/0.010). Las pendientes de C2 son 0.53–0.81. La prueba prospectiva de C2 está en curso (0 de 30).
3. **Volumen de las estrellas y entorno del total:**
   - FGA de estrellas: −0.79 / −0.46, demostrable en los dos periodos.
   - Sesgo del total de puntos: +2.7 [+0.4, +5.0] en el exploratorio y +1.3 [−1.3, +4.0] en el holdout. Varía por mes (+4.9 en enero, −2.5 en marzo), así que no es un desplazamiento fijo.

## 3. Primera corrección: la parte operativa del error 1

La fuente de datos no se puede cambiar: ESPN, RotoWire y similares están descartados por sus términos (V14, V27, V41), y Highlightly entrega quintetos REPORTED casi siempre vacíos. Lo que sí se corrige, con evidencia de producción:

| Cambio | Evidencia | Efecto |
|---|---|---|
| **V18-B se congela primero en cada corrida.** En las corridas urgentes (≤40 min del salto) solo se congelan V18-B y su cadena de respaldo (V14, V17) además del Champion; los demás shadows quedan para la corrida siguiente | Corridas urgentes del 11 dic, 00:00–03:30 UTC: cada modelo tarda 14–40 s. V18-B era el 9.º de 9 y empezaba 2.2–3.3 min después de la captura | El snapshot de V18-B se crea con la misma información, unos 2–3 min antes. Las corridas urgentes también terminan y publican antes |
| **Nueva alerta PREGAME_LINEUPS_UNAVAILABLE** | La captura estuvo degradada 13 días seguidos sin alerta específica | WARN cuando un partido salta en ≤45 min con captura degradada; CRITICAL si la degradación dura >24 h. Abre el issue de alerta |
| **Auditoría de titulares de V18-B** (`starters_audit_v18b.json`, publicada) | La auditoría existente medía el Champion | Métrica de antes y después para el modelo principal |

Ninguno de estos cambios modifica una probabilidad, un snapshot histórico ni el Champion.

## 4. Línea base para medir

| Métrica | Antes (hasta el 11 dic) | Cómo se mide después |
|---|---|---|
| Titulares correctos, último snapshot | 93.4% en total; 88.2% sin confirmar; 0% de partidos con quinteto confirmado desde el 1 dic | `starters_audit_v18b.json` |
| Minutos MAE (walk-forward) | 5.07 / 4.43 | — |
| Retraso del snapshot de V18-B tras la captura (corrida urgente) | 2.2–3.3 min | `freeze_order` y `timing_s` del log del ciclo |
| Capturas FULL | 0% del 28 nov al 11 dic 16:09; 100% desde las 18:04 | `data_quality_log.jsonl` |

## Siguiente

- Comprobar en los próximos partidos que, con la captura FULL, la corrida de T−10 trae el box pregame y V18-B congela con quinteto CONFIRMED.
- La calibración (error 2) se incorporará cuando C2 complete su prueba prospectiva.
