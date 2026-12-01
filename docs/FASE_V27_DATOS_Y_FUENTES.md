# V27: recuperación de datos, titulares y props VALID

## 1. Inventario de datos del Champion

Estados posibles: **Al día**, **Atrasado**, **Parcial**, **No disponible** y **Estimado**. El último solo se usa donde se indica.

| Dato | Qué parte usa | Fuente | Estado (1 dic 2026) | Riesgo si falta |
|---|---|---|---|---|
| Minutos por partido | Modelo de minutos (rotación, rol, tendencia) | PBP/box oficial hasta 27 nov. Desde 28 nov, box de Highlightly verificado (V27) | **Al día** (ver la sección 3) | Rol desactualizado y minutos mal proyectados |
| Titularidades reales | Probabilidad de ser titular, minutos | Box oficial hasta 27 nov. Después, quinteto post-partido de Highlightly (40 de 40 idénticos al oficial) | **Al día** para juegos con quinteto verificado | Titular falso: unos 9 minutos de más |
| Inactivos (OUT) | Matriz de ausencias, sustituciones | Reporte oficial de lesiones de la NBA (PDF, sí accesible) | **Al día** | Rotación mal condicionada |
| Lesiones y dudas | Escenarios, disponibilidad | Reporte oficial de lesiones | **Al día** (cada 15 min) | Pronóstico sin la baja (bloqueado por la regla A_INJURY) |
| FGA, FGM, 3PA, 3PM | Tasas por jugador (uso, distribución de tiro) | Box oficial hasta 27 nov. Highlightly las trae, pero la tasa exige el contexto PBP | **Atrasado** (27 nov) | Uso y volumen de tiro desactualizados |
| FTA, FTM, pérdidas, OREB, DREB | Viajes al tiro libre, pérdidas, rebote | Box oficial hasta 27 nov. Highlightly desde V25/V27 | **Parcial**: observado, no usado por las tasas | Igual que la fila anterior |
| Zonas de tiro (aro / media / triple) | Eficiencia por zona | Solo PBP oficial | **No disponible** desde 28 nov | La eficiencia queda en su último valor oficial |
| Posesiones en cancha por jugador (`team_poss_on`, etc.) | Denominador de uso, oportunidades de rebote y asistencia | Solo PBP oficial (alineaciones en cancha) | **No disponible** desde 28 nov | Oportunidad de rebote y asistencia sin actualizar |
| Posesiones del partido | Ritmo (y diagnóstico de totales) | PBP oficial. Si no existe, estimación del box (FGA + 0.44·FTA − OREB + TOV), validada en 281 partidos con error de 1.29 | **Estimado**, solo para diagnóstico, nunca como insumo del modelo | — |
| Ritmo y eficiencia de equipo | Modelo de equipo y entorno | PBP oficial | **Atrasado** (27 nov) | Sesgo en los totales (ver V24/V25) |
| Quintetos antes del inicio | Titulares, minutos | Highlightly `/lineups` (reportado, no oficial) | **Por medir**: primera ventana esta noche. A las 17:48Z, 6 h antes, venía vacío | Titulares proyectados por el modelo |
| Marcador final | Liquidación de game markets, márgenes | The Odds API `/scores` (verificado 11 de 11) y box de Highlightly | **Al día** | — |

## 2. Fuentes probadas desde GitHub Actions (workflow `source-probe`, 1 dic 17:48Z)

| Fuente | Resultado en la nube | Acceso automatizado / términos | Qué aporta |
|---|---|---|---|
| cdn.nba.com | **403 Access Denied** | — | Sería la fuente completa (PBP, quintetos oficiales); bloqueada |
| stats.nba.com | **Sin respuesta (timeout)** | — | Bloqueada |
| Highlightly NBA API (llave actual) | **200** | Permitido mostrar los datos (Términos §6.1); 100 consultas al día gratis | Box por jugador (17 estadísticas), quintetos, partidos. **Sin PBP, zonas de tiro ni lesiones** (ninguno de sus 19 endpoints los trae) |
| API-Sports NBA | **403 sin llave** (responde) | Plan gratis de 100 al día con cuenta propia | Box por jugador similar a Highlightly. No trae PBP ni zonas. Serviría como segunda verificación independiente |
| balldontlie | **401 sin llave** | Plan gratis limitado; las estadísticas por partido son de pago | No sirve sin pagar |
| ESPN | **No probado** | Su API no está documentada y sus términos no autorizan el acceso automatizado | No se usa |

**Conclusión:** ninguna fuente gratuita y autorizada entrega jugada por jugada, zonas de tiro ni posesiones en cancha desde la nube. Esos son exactamente los datos que faltan para las tasas.

## 3. Lo que se recuperó en V27

- **Box completo de Highlightly:** además de los campos de V25 (FTA, FTM, TOV, OREB, DREB), ahora guarda robos, tapones, faltas y +/−, sin imputar nada.
- **Partidos recientes en el modelo de minutos:** se cargan solo hechos observados de los partidos verificados posteriores al 27 de noviembre.
  - Minutos: del box aceptado.
  - Titulares: del quinteto post-partido verificado, exigido para ambos equipos.
  - Inactivos: los marcados OUT en el reporte oficial.
  - Las columnas de PBP quedan vacías y las tasas solo usan filas que las tienen. Con datos oficiales los resultados son idénticos, comprobado con hash.
  - Cada fila guarda su procedencia (`source`), y un box oficial posterior la reemplaza.
  - Se aplica igual al Champion y a todos los shadows, así que las comparaciones siguen siendo justas.
- **En la página:** cada partido muestra por separado hasta qué fecha llegan los datos de minutos y rotación, y hasta cuál los de tiro y uso.

## 4. Por qué las props siguen en CAUTION

| Motivo | Props | Dato faltante | ¿Recuperable con fuentes gratuitas autorizadas? |
|---|---|---|---|
| A_STATS_INCOMPLETE | 7,865 (todas) | Tasas de tiro y uso sin los partidos recientes (zonas, posesiones en cancha) | **No**: solo existen en el PBP oficial, bloqueado |
| B_CONDITIONAL | 1,254 | Jugadores en duda sin probabilidad justificada | Es un riesgo legítimo, no un dato faltante |
| B_DOUBTFUL_PARTICIPATION | 187 | Designación oficial de duda | Es un riesgo legítimo |

**Ninguna prop pasa a VALID en V27.** No se relajó ninguna regla.

## 5. Decisiones que requieren aprobación

1. **¿Actualizar las tasas de uso con estimaciones?** Se podrían estimar las posesiones en cancha a partir de los minutos y las posesiones del equipo, y conservar las zonas históricas. Eso cambiaría los insumos del Champion con datos estimados, y A_STATS_INCOMPLETE tendría que aceptar "sustituido por estimación". Haría falta validarlo antes contra el PBP oficial.
2. **¿Crear una cuenta gratuita en API-Sports?** Sería una segunda fuente independiente de box (100 consultas al día) para verificar a Highlightly. No resuelve VALID.
