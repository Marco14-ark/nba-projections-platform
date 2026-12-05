# V44: por qué las proyecciones públicas casi no cambian, y qué se cambió

**Fuentes:**
- `scripts/eval/v44_responsiveness.py`: `research-audit` opción `v44`, corrida `47577725192`. Cubre 101 partidos del 20 nov al 4 dic, con 334 pares de snapshots consecutivos del Champion.
- Los informes V41–V43.

## 1. Diagnóstico

**Quién publica:** el Champion `STACK_V2_ENV`, con el motor de minutos 1.2.0 y las tasas 1.1.0, en producción desde el 13 nov. Desde entonces no se promovió nada: todas las mejoras de V41–V43 existen solo como shadows o experimentos.

| Mejora | Dónde vive | ¿Afecta lo público? |
|---|---|---|
| A2 (titulares recientes), V11 | Shadows | No |
| V13 (entorno de liga para totales) | Shadow | No |
| V14 (uso) | Shadow | No |
| V15 (tasas con partidos recientes) | Shadow | No |
| D2, A1 | Experimentos prerregistrados (postproceso) | No |
| Ruta rápida T−10 y orden de congelado (V42) | Operativo | **Sí:** cambia cuándo se congela, no qué calcula |
| Clases de titulares y avisos de datos (V39–V41) | Página | **Sí:** solo informativo |

**¿Reaccionan las proyecciones a la información nueva? Sí.** Cada cambio de entradas genera un snapshot nuevo y las proyecciones se mueven:

| Motivo del snapshot nuevo | Pares | Mayor cambio de PTS de un jugador (media) | Minutos redistribuidos | Cambio del total |
|---|---|---|---|---|
| Cambio de estado oficial (lesión) | 267 | **4.8** (76% de los pares mueven 1 punto o más) | **22.5** | 0.6 |
| Cambio de quinteto | 29 | 3.1 | 8.9 | 0.3 |
| Lesión y datos nuevos (cambio de fecha) | 38 | 1.6 | 7.1 | 0.3 |

- En promedio hay 4.3 snapshots por partido, más 2.3 revisiones por partido en que no había nada nuevo, que por eso no generan snapshot.
- **Ejemplo real:** DEN el 30 nov. Murray, Braun, DeRozan y Gordon pasaron a OUT (115.5 minutos proyectados). Strawther recibió +27.9 min y +13.1 pts; Tyus Jones +22.5 min y +7.2 pts; Hopkins +20.7 min y +8.5 pts.
- Hay otros casos como este en PHI, OKC, MIL, CHA, NOP y MEM.

**Lo que sí está atascado (fuente, no pipeline):**
- Las tasas del Champion (uso, % de tiro, rebote y asistencia por posesión) **descartan los partidos sin campos de play-by-play**.
- El último partido con play-by-play oficial es del **27 nov**. Desde entonces hay **44 partidos** con box verificado de Highlightly que el Champion no usa para esas tasas; solo los usa para minutos y titulares.
- **Causa:** nba.com responde 403 a GitHub Actions y no hay fuente gratuita autorizada con play-by-play. Por eso la página muestra «Estadísticas incompletas».
- **El cambio de PTS de un jugador entre días sin lesiones es pequeño** (1.6 de media en el mayor cambio por partido) porque el modelo no cambió y sus tasas no reciben los partidos recientes. No es un fallo de actualización.

**Equipos:** el total casi no reacciona a las bajas (0.6 puntos de media, −2.6 con 4 titulares de DEN fuera). **Hipótesis por probar:** el mercado de partido reacciona poco a las bajas importantes. V43 ya mostró que el error del total sube de 12.5 a 16.1 cuando falta un regular.

**GitHub Pages:**
- La página pide los datos sin caché del navegador (`no-store`).
- El CDN de Pages guarda cada archivo hasta 10 minutos (`max-age=600`), así que lo publicado puede llegar con ese retraso. No es un error, y Pages no permite cambiarlo.
- Cada ciclo publica un `meta.generated_at` nuevo.

## 2. Problemas operativos

- No se encontró ningún error de actualización: las ventanas, la ruta EVENT ante lesiones nuevas, los quintetos y la publicación funcionan.
- El único problema de datos es la fuente de play-by-play bloqueada. Recuperarla de forma gratuita y autorizada no es posible hoy.
- La alternativa es **estimar** esos campos a partir del box (V15). Eso cambia la lógica estadística del Champion, así que **requiere evidencia y tu autorización**.

## 3. Lo implementado en esta fase

**Proyecciones experimentales visibles en cada partido** (sección «Proyecciones experimentales · NO VALIDADAS»):
- **Modelos:** V15 (tasas actualizadas), V14 (uso reciente), V13 (entorno de liga para totales) y A2 (titulares).
- **Qué se compara:**
  - en el partido, la probabilidad de victoria, los puntos de cada equipo, el margen y el total;
  - por jugador, PTS, REB, AST, 3PM y minutos, Champion → experimental.
- **Contexto de cada modelo:** qué cambió, su estado de validación y la hora de ambos snapshots.

**Reglas:**
- Solo se usan snapshots congelados **antes del inicio**, del mismo ciclo cuando lo hay. No hay valores inventados ni ajustes posteriores.
- Cada experimento es una simulación conjunta completa, así que sus props y mercados son coherentes entre sí.
- D2 y A1 no se muestran como proyección porque son postprocesos que romperían esa coherencia.
- **La proyección oficial sigue siendo la del Champion.**

## 4. Qué está listo y qué necesita más evidencia

| Mejora | Evidencia hoy | Estado |
|---|---|---|
| **V13 (totales)** | Sesgo del total +0.85 contra +5.16 del Champion en 22 partidos; el total justo termina en Over el 50% (Champion 41%). Diferencia de error sin concluir | **El candidato más fuerte.** Necesita completar su criterio; después, tu autorización |
| **V15 (datos recientes)** | 20 partidos: PTS −0.01 [−0.07, +0.06], MIN +0.13 [−0.04, +0.33] | Neutral por ahora. Actualiza los datos, pero no ha demostrado más precisión. PENDING hasta 30 |
| **V14 (uso)** | PRA −0.11 [−0.22, −0.02]; PTS −0.07 [−0.15, +0.01] | Prometedor en PRA. PENDING hasta 30 |
| **A2 (titulares)** | 16 partidos; minutos +0.29 [+0.06, +0.51] (peor) | PENDING. Hoy fallaría la condición de no empeorar |
| **D2 y A1** | Prerregistrados; 0 partidos desde el 6 dic | PENDING |
| **Ruta rápida T−10** | Implementada | Verificación de la primera corrida real: ver la sección 5 |

Ninguno se promueve automáticamente. El Champion no se modificó.

## 5. Verificación en un ciclo real

Ver la sección 6, que se completa con la corrida de la noche del 5 al 6 dic.
