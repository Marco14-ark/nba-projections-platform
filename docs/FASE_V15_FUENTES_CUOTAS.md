# Cuotas NBA sin registros ni API keys: fuentes evaluadas (2026-11-28)

Requisito del dueño: $0, cero registros, cero claves, automatizado desde GitHub Actions, y solo fuentes que permitan
la recolección automatizada y la republicación. No se evaden bloqueos.

| Fuente | Sin cuenta | Desde GitHub | Términos (automatización / republicación) | Decisión |
|---|---|---|---|---|
| Bovada (casa) | sí | sí (200, 5 partidos, props) | 9.3: prohíbe incluir su contenido en otro sitio sin permiso escrito; 9.9 sin uso comercial | NO (desactivada) |
| Kalshi (API pública) | sí | — | Data Terms: solo uso personal no comercial "in the form in which it is presented"; prohíbe robots/scripts, "systematic retrieval", publicar o mostrar públicamente, y cualquier uso con ML/IA | NO |
| Polymarket (API pública) | sí | — | ToS 4.2: prohíbe "data mining tools, robots, crawlers"; uso de datos por distribuidores; licencia solo personal | NO |
| VegasInsider | — | — | prohíbe "spidering, scraping, data mining"; republicar requiere permiso escrito | NO |
| Covers / OddsShark (absorbido por Covers) | — | — | no se permite republicar ni mostrar públicamente sin consentimiento escrito | NO |
| Action Network | — | 403 a consultas automáticas | no legible | NO |
| OddsPortal | — | redirige a otro dominio | no verificado | NO |
| LineSmart | — | dominio inexistente (DNS) | — | NO |

Resultado: ninguna fuente cumple a la vez "sin registro" y "permite recolección automatizada y republicación".
La plataforma mantiene `NO MARKET DATA` (la proyección, el rango y las probabilidades del modelo siguen visibles).

Alternativas permitidas (todas requieren una acción del dueño):
1. The Odds API (plan gratis): registro con correo; sus términos permiten guardar y mostrar los datos en un sitio web.
   Integración ya lista (`ODDS_API_KEY`): líneas de partido + props PTS por partido dentro del cupo de 500 créditos/mes.
2. Pedir permiso escrito a una casa o comparador (p. ej. Bovada indica service@bovada.lv para usos no previstos).
3. Mantener la página sin cuotas y comparar líneas manualmente en la calculadora existente.
