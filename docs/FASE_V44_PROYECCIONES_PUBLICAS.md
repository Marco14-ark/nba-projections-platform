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

## 5. Estadísticas congeladas desde el 27 nov: qué se puede actualizar con los box verificados

**Fuente:** `scripts/eval/v44_components.py`, opción `v44_comp`, corrida `47578714576`. Cubre 43 partidos posteriores al 27 nov.

**Método:**
- Cada componente se prueba **por separado**: la historia hasta el 27 nov (lo que ve el Champion) contra la historia completa con los box verificados.
- Ambas usan el mismo estimador, solo con datos anteriores a cada partido.
- Las posesiones salen de la fórmula del box en los dos casos.
- El efecto en props se mide con los **minutos congelados del Champion**.
- Es un modelo intermedio transparente, no el código del Champion.

### 5.1 Qué da el box y qué no

| Componente | En el box verificado | Clase |
|---|---|---|
| Minutos y titulares | Sí, exacto | **Ya incorporado** (V27; el motor de minutos lo usa desde el 28 nov) |
| FGA, 3PA, 3PM, FTA, FTM, TOV, OREB, DREB, AST, PTS | Sí, exacto | Corrección de datos |
| 3P%, FT% y 2P% global | Sí, exacto | Corrección de datos |
| Posesiones del equipo (ritmo) y puntos por posesión | Estimado con la fórmula del box (error 1.29 posesiones frente al play-by-play, V27) | Cambio estadístico |
| Uso por posesión en cancha y oportunidades de rebote y asistencia | Denominador estimado por la proporción de minutos | Cambio estadístico |
| Viajes al tiro libre | Estimado: FTA × la proporción propia del jugador | Cambio estadístico |
| Tiros al aro contra media distancia (2PA y %) | **No:** requiere play-by-play | Imposible sin la fuente; se mantiene el perfil histórico |

### 5.2 Efecto de cada componente

**Diferencia «con box − sin box»** (negativa = mejor; IC por partido NBA):

| Componente, por 36 min | Diferencia | IC 95% | Lectura |
|---|---|---|---|
| FGA | −0.025 | [−0.038, −0.013] | Mejora |
| 3PA | −0.021 | [−0.028, −0.013] | Mejora |
| 3PM | −0.009 | [−0.015, −0.003] | Mejora |
| OREB | −0.008 | [−0.014, −0.003] | Mejora |
| PTS | −0.022 | [−0.043, +0.000] | Mejora al límite |
| DREB, AST, FTA, TOV | −0.002 a −0.007 | incluyen 0 | Sin efecto demostrado |
| 3P%, FT%, 2P% | −0.0003 a −0.0005 | ≈ 0 | **Sin ganancia:** los porcentajes son estables y una semana más no aporta |

**Efecto en props**, con los minutos congelados del Champion (878 actuaciones):

| Prop | Diferencia del error medio | IC 95% |
|---|---|---|
| PTS | −0.015 | [−0.028, −0.002] |
| REB | −0.008 | [−0.014, −0.002] |
| FGA | −0.016 | [−0.024, −0.009] |
| 3PA | −0.013 | [−0.019, −0.007] |
| 3PM | −0.005 | [−0.009, −0.002] |
| AST, FTA | | Sin efecto demostrado |

Las mejoras son reales pero **pequeñas**: entre 0.3% y 0.8% del error.

**Efecto en game markets:**
- **Ritmo:** el de la liga bajó de 100.4 a 98.7 posesiones por 48 min. El sesgo del ritmo por equipo pasa de +1.25 a +1.07.
- **Puntos por posesión:** sin cambio (1.119 contra 1.122).
- **Total**, en los mismos 43 partidos:

| | Sesgo | Error medio |
|---|---|---|
| Historia congelada | +2.66 | 14.32 |
| Historia completa | +2.33 | 14.20 |
| **Champion** | **+5.22** | 14.37 |

- La diferencia en el error es [−0.60, +0.33], sin concluir.

**Conclusión:**
- Los datos congelados explican solo una parte menor del sesgo del total. El resto (unos 2.5 puntos) está en cómo el Champion construye el entorno y la eficiencia. Es lo que ataca V13.
- Incorporar los box mejora un poco el volumen de los jugadores, pero no cambia de forma importante ni las props ni los mercados. Por eso V15 sale neutral.

### 5.3 Clasificación

- **Corrección operativa de datos, ya en producción:** minutos, titulares e inactivos de los box verificados (V27).
- **Corrección de datos sin estimación** (conteos de volumen y rebote ofensivo):
  - Mejora demostrada en el modelo intermedio.
  - En el Champion entraría por la tasa por posesión en cancha, que **sí** necesita un denominador estimado. Por eso cuenta como **cambio estadístico** y requiere validación prospectiva.
- **No incorporar:**
  - los porcentajes de tiro, porque no hay ganancia;
  - la división aro/media distancia, porque no hay dato.

## 6. Propuesta concreta de implementación

**Shadow `STACK_V17_BOX_VOLUME`.** Es un nuevo shadow con un problema propio: actualizar **solo** lo que mejora, a diferencia de V15, que estima todo.

**Qué incorpora de los partidos verificados:** se añade un parámetro nuevo en `RatesConfig`, desactivado por defecto (la huella del Champion no cambia), que mete los partidos con box verificado solo en:
1. la tasa de uso y el reparto FGA / pérdidas / tiros libres;
2. la proporción de triples (3PA/FGA);
3. las tasas de rebote ofensivo y defensivo;
4. la tasa de asistencias;
5. el ritmo de cada equipo, con las posesiones del box.

**Qué sigue saliendo solo de partidos con play-by-play oficial:** 3P%, FT%, aro/media distancia (volumen y %) y FTA por viaje.

**Por qué no es un postproceso:**
- Corre dentro del simulador completo, así que props y mercados se mantienen coherentes.
- Aparece en la página junto al Champion, en «Proyecciones experimentales», con la etiqueta NO VALIDADA.

**Criterio, que se fija antes de crearlo:**
- **Muestra:** 30 partidos NBA desde su primer snapshot.
- **Debe mejorar:** error de PTS, FGA y 3PA con IC por debajo de 0 frente al Champion, en los mismos partidos y con los snapshots congelados del mismo ciclo.
- **No debe empeorar** (límite superior ≤ +0.02): REB, AST y minutos.
- **Totales:** sin peor error que el Champion.
- **Si cumple:** se pide tu autorización para promoverlo. Si no cumple, se descarta.

**Lo que no resuelve:** el sesgo del total. Ese depende de V13 (entorno de liga), que debe seguir con su propio criterio.

## 7. Verificación en ciclos reales (noche del 5 al 6 dic)

**Corridas previas al inicio** (hora UTC; «Modelo listo» = fin del paso del modelo):

| Partido (inicio) | Ventana | Corrida | Urgente | Modelo listo | Publicado | Resultado del Champion |
|---|---|---|---|---|---|---|
| BOS @ DET (00:30) | T−30 | 47585556206 | sí | 00:07:36 | 00:09:57 | Sin cambios en las entradas, se mantiene el snapshot |
| BOS @ DET (00:30) | T−10 | 47587180846 | sí | **00:23:56** | 00:26:13 | Revisado a las 00:22:28, sin cambios |
| MEM @ POR (03:00) | T−90 | 47593644577 | no | 01:41:33 | 01:45:31 | Revisado |
| MEM @ POR (03:00) | T−30 | 47598714285 | sí | 02:35:12 | 02:37:16 | Sin cambios |
| MEM @ POR (03:00) | T−10 | 47600212371 | sí | **02:54:41** | 02:57:24 | Revisado a las 02:52:46, sin cambios |

- **Antes del inicio:** todas las revisiones terminaron antes del partido.
- **Informes pospuestos:** las corridas urgentes omitieron el informe de rendimiento y los demás shadows, que se ejecutaron en las corridas siguientes (por ejemplo, la de las 01:33). No retrasaron la congelación.
- **Duración:** el Champion congela en 20–56 s dentro del paso del modelo. Las corridas urgentes duran 6–8 min en total, frente a unos 18 de una completa.

**Por qué la proyección congelada sigue siendo la de las 18:26 (DET) y las 21:06 (POR):**
- Las ventanas posteriores evaluaron las entradas (plantilla, lesiones, titulares, modelo) y no encontraron cambios.
- Por regla no se crea un snapshot nuevo sin información nueva, así que se mantiene el anterior.
- La página lo muestra ahora junto a la hora: «Pronóstico de las 12:26 p.m. · revisado sin cambios a las 06:22 p.m. (ventana 15 min antes)», en hora de CDMX. Comprobado en la página pública.

**Publicado y comprobado en la página:**
- Proyecciones experimentales (V15, V14, V13, A2) de los dos partidos, del mismo ciclo que el Champion.
- Diagnóstico de D2 y A1 (`consistent_with_prereg: true`).
- Fecha y hora real del snapshot y de la última revisión.
- Datos sin caché antigua, gracias al parámetro por minuto.

**Pendiente:**
- **Cuotas de BOS @ DET:** la última verificación fue a las 05:13 UTC. El presupuesto de créditos de ese día no alcanzó para refrescarlas cerca del inicio, y quedaron marcadas como anteriores.
- **Reporte de lesiones de BOS:** seguía marcado como no enviado.
- **Estadísticas avanzadas:** siguen congeladas al 27 nov (sección 5). El aviso es visible.


## 8. STACK_V17_BOX_VOLUME creado (6 dic 2026)

**Qué es:**
- Shadow con los minutos del Champion y `RatesConfig(box_volume=True)`.
- `nba_platform/sim/rates.py`: los partidos con box verificado entran **solo** en:
  - uso y reparto FGA / pérdidas / tiros libres;
  - proporción de triples;
  - rebote ofensivo y defensivo, y asistencias;
  - ritmo, usos por posesión, rebote y asistencia de equipo;
  - proporciones de volumen del rival y ritmo de la liga.
- **Se quedan con solo play-by-play oficial,** con pesos de recencia recalculados entre esos partidos para que sean idénticos a los del Champion:
  - 3P%, FT%, aro/media distancia (volumen y %) y FTA por viaje;
  - porcentajes que permite el rival;
  - localía y eficiencia de la liga.

**Pruebas** (`tests/test_v44_box_volume.py`):
- La huella del Champion no cambia.
- La eficiencia de V17 es idéntica a la del Champion, y su volumen idéntico al de V15.
- El shadow está registrado y es prioritario en la ruta rápida.

**Dónde se ve:** en la página, sección «Proyecciones experimentales · NO VALIDADAS», como «Volumen actualizado con los box verificados».

**Prueba prerregistrada** (`scripts/eval/v17_compare.py`, publicada como `v17_compare.json` en cada ciclo):
- **Muestra:** 30 partidos NBA desde su primer snapshot.
- **Debe mejorar:** error medio de PTS, FGA y 3PA con IC por partido por debajo de 0.
- **No debe empeorar:** REB, AST y MIN, con límite superior ≤ +0.02.
- **Total del partido:** límite superior ≤ +0.25 puntos.
- **Promoción:** nada se promueve solo; si cumple, se pide autorización.
