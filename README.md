# PSA Caución Bot

Sigue las tasas de caución en pesos de BYMA a 1, 7 y 30 días, te avisa por Telegram cuando pasa algo que te interesa y publica un dashboard en GitHub Pages. Corre entero en GitHub Actions: no necesita servidor ni servicios pagos.

[![Workflow](https://github.com/mellialiaga/ars-repo-rate-alerts/actions/workflows/update-dashboard.yml/badge.svg)](https://github.com/mellialiaga/ars-repo-rate-alerts/actions/workflows/update-dashboard.yml)
[![Tests](https://github.com/mellialiaga/ars-repo-rate-alerts/actions/workflows/tests.yml/badge.svg)](https://github.com/mellialiaga/ars-repo-rate-alerts/actions/workflows/tests.yml)
[![Dashboard](https://img.shields.io/badge/dashboard-live-brightgreen)](https://mellialiaga.github.io/ars-repo-rate-alerts/)
[![Python](https://img.shields.io/badge/python-3.11-blue)](https://www.python.org/)

**[→ Ver el dashboard](https://mellialiaga.github.io/ars-repo-rate-alerts/)**

---

## Qué hace

Cada 10 minutos, de lunes a viernes entre las 11:00 y las 17:50 hs de Argentina, el bot:

1. Lee las cauciones de la API pública de BYMA y toma la TNA de 1, 7 y 30 días.
2. Guarda la lectura en un histórico (`docs/data/history.csv`).
3. Arma el `dashboard.json` que usa la página.
4. Manda por Telegram lo que corresponda y contesta los comandos pendientes.
5. Commitea los datos al repo, y GitHub Pages actualiza el dashboard.

### Avisos por Telegram

| Aviso | Cuándo llega |
|---|---|
| **Tasa fuera de lo normal** | Cuando la TNA de un plazo se aleja de lo normal de las últimas 4 semanas para ese plazo y ese horario. Es el aviso por defecto. Trae los botones **👍 Me sirvió** y **🔕 Fue ruido**, y el bot aprende de lo que marcás. |
| **Umbral fijo** | Opcional. Cuando la TNA de un plazo llega a un valor que elegiste o cae por debajo de otro. Un plazo con umbral fijo deja de usar el aviso adaptativo. Avisa una vez por cruce y no repite hasta que la tasa se aleja 0,5 pts del umbral. |
| **Resumen diario** | En la primera corrida desde las 17:00 de cada día hábil: cierre de cada plazo, rango del día, variación contra el día hábil anterior y comparación con plazo fijo. |
| **Cambio de banda** | Cuando la tasa de 1D cambia de banda según los percentiles de los últimos 60 días: `BAJA` (< p40), `ACEPTABLE`, `BUENA` (≥ p60), `EXCELENTE` (≥ p75). Hace falta un mínimo de 20 lecturas para calcularlas. |

Ejemplo de aviso de tasa fuera de lo normal:

```
PSA Caucion Bot · Tasa fuera de lo normal
Hora: 14:00 hs AR

📈 1D está en 33.00% TNA, por encima de lo normal para las 14 hs
     normal: 24.70% – 28.89% (promedio 26.80%)

¿Te sirvió este aviso? Tu respuesta ajusta cuánto aviso.
[ 👍 Me sirvió ] [ 🔕 Fue ruido ]
```

### Cómo aprende

**Lo normal se ajusta solo.** Para cada plazo, el bot mira las lecturas de los últimos 28 días en la misma franja horaria (la hora actual, una antes y una después), sin contar el día de hoy. Con eso calcula el promedio y el desvío, y avisa cuando la tasa se aleja más de *k* desvíos, para arriba o para abajo. Hace falta un mínimo de 15 lecturas en esa franja; hasta tenerlas, ese plazo no avisa.

**Aprende de tus respuestas.** *k* es la sensibilidad de cada plazo y arranca en 2:

- **🔕 Fue ruido** sube *k* en 0,25, así que avisa menos.
- **👍 Me sirvió** baja *k* en 0,1, así que avisa un poco más.
- *k* queda siempre entre 1,25 y 4. Cada aviso cuenta una sola vez.

Los botones se procesan en la corrida siguiente, igual que los comandos: el botón cambia a "✓ Anotado" y el bot te contesta con la sensibilidad nueva. También podés usar `/ruido` o `/sirvio` sobre el último aviso.

La sensibilidad y el registro de tus respuestas se guardan cifrados en `data/state.enc` (ver *Estado privado*).

Ejemplo de resumen diario:

```
PSA Caucion Bot · Cierre 14/12

🔺 1D: 27.60% TNA (+1.35 pts vs 11/12)
     rango del día 27.60% – 28.40%
🔻 7D: 25.80% TNA (-0.38 pts vs 11/12)
     rango del día 25.80% – 27.90%

Caución vs plazo fijo e inflación (en 30 días)
Plazo fijo 30d: 19.83% TNA promedio → 1.63% en el mes
Inflación estimada: 2.20% mensual (dato 10/2026)
1D: 2.29% en 30 días ✅ le gana al plazo fijo
```

### Comandos de Telegram

| Comando | Qué contesta |
|---|---|
| `/tasa` | Tasas actuales de 1D, 7D y 30D, con la banda de 1D |
| `/resumen` | Cómo viene el día contra el día hábil anterior |
| `/comparar` | Caución contra plazo fijo e inflación, con el rendimiento real |
| `/umbral` | Muestra qué tipo de aviso usa cada plazo |
| `/umbral 1D 30` | Umbral fijo: avisa cuando 1D llegue a 30 % o más |
| `/umbral 7D baja 25` | Umbral fijo: avisa cuando 7D caiga a 25 % o menos |
| `/umbral 30D auto` | 30D vuelve al aviso adaptativo |
| `/umbral 30D off` | Apaga todos los avisos de 30D |
| `/umbral reset` | Todos los plazos vuelven a lo configurado en el workflow |
| `/sensibilidad` | Cuántos desvíos usa cada plazo y cuántas veces marcaste 👍 y 🔕 |
| `/sensibilidad reset` | Vuelve la sensibilidad al valor inicial |
| `/ruido`, `/sirvio` | Tu opinión sobre el último aviso, igual que los botones |
| `/ayuda` | Lista de comandos |

**Los comandos no se contestan al instante.** El bot no tiene un servidor prendido todo el tiempo: lee los mensajes pendientes en cada corrida programada y los contesta ahí. La respuesta llega en hasta 10 minutos y sólo en el horario de mercado. Telegram guarda los mensajes pendientes 24 horas, así que un comando mandado el fin de semana se pierde. Para respuestas inmediatas haría falta un servidor con webhook, por ejemplo una función gratuita en Vercel o Cloudflare.

El bot sólo contesta a los chats configurados en `TG_CHAT_ID` o `USERS_JSON` e ignora al resto.

### Comparación con plazo fijo e inflación

Para cada plazo calcula cuánto rinde en 30 días renovando al mismo plazo y lo compara con:

- **Plazo fijo:** promedio de la TNA a 30 días para clientes de los bancos que publica [ArgentinaDatos](https://argentinadatos.com).
- **Inflación estimada:** el último dato mensual del INDEC, también de ArgentinaDatos.

Los datos se bajan una vez por día y se guardan en `docs/data/benchmarks.json`. Si la fuente falla, se usa el último dato bueno. Los dos valores se pueden fijar a mano (por ejemplo, con la inflación esperada del REM del BCRA) con `PLAZO_FIJO_TNA` e `INFLACION_MENSUAL_EST`. Los rendimientos son brutos, sin comisiones ni impuestos.

### Dashboard

La página en GitHub Pages muestra:

- La TNA actual de 1D, 7D y 30D, la banda de 1D y, para cada plazo, su rango normal en este horario o su umbral fijo, con la cantidad de 👍 y 🔕.
- El histórico de cada plazo, con los umbrales fijos como líneas punteadas. Si filtrás un solo plazo, se sombrea su rango normal.
- El spread entre 7D y 1D.
- La evolución **por semana y por mes**: promedio, mínimo, máximo y cierre de cada período.
- La distribución de 1D en los últimos 60 días con los percentiles p40, p60 y p75.
- Los cambios de banda de 1D.
- La tabla de comparación con plazo fijo e inflación.

Se puede filtrar por rango (7 a 180 días) y por plazo.

---

## Puesta en marcha

### 1. Bot de Telegram

1. Creá el bot con [@BotFather](https://t.me/BotFather) (`/newbot`) y guardá el token.
2. Mandale cualquier mensaje al bot y buscá tu `chat_id` (por ejemplo, con [@userinfobot](https://t.me/userinfobot)).
3. Si el bot tiene un webhook configurado, los comandos no se van a leer. Se borra abriendo `https://api.telegram.org/bot<TOKEN>/deleteWebhook`.

### 2. Secrets del repo

En **Settings → Secrets and variables → Actions → New repository secret**:

| Secret | Para qué |
|---|---|
| `TG_BOT_TOKEN` | Token del bot de Telegram. Sin él, el bot sólo junta datos y arma el dashboard. |
| `PSA_STATE_KEY` | **Obligatorio.** Una contraseña larga al azar (por ejemplo, de tu gestor de contraseñas). Cifra el estado del bot. Guardala también aparte: si se pierde, el bot pierde lo aprendido. Sin este secreto la corrida se detiene sin mandar nada. |
| `TG_CHAT_ID` | Chat que recibe los avisos y puede usar comandos (un solo usuario). |
| `USERS_JSON` | Opcional. Lista de varios destinatarios; si existe, reemplaza a `TG_CHAT_ID`. |

Formato de `USERS_JSON` (el capital se usa para estimar la renta diaria):

```json
[
  { "name": "Pablo",  "chat_id": "123456789", "capital": 5000000 },
  { "name": "Javier", "chat_id": "987654321", "capital": 2000000 }
]
```

### 3. Activar el workflow

En la pestaña **Actions**, abrí **Update dashboard (BYMA + history)** y, si dice que está desactivado, tocá **Enable workflow**. GitHub apaga los workflows programados de un repo después de 60 días sin actividad, así que puede hacer falta volver a activarlo.

Para probarlo a mano: **Run workflow** en esa misma pantalla.

### 4. Activar GitHub Pages

**Settings → Pages → Source: Deploy from a branch → Branch: `main`, carpeta `/docs`.**

El dashboard queda en `https://<usuario>.github.io/ars-repo-rate-alerts/`.

---

## Estado privado

El repo es público, así que el estado del bot (avisos enviados, umbrales, sensibilidad, tus respuestas y el cursor de comandos de Telegram) se guarda cifrado en `data/state.enc` con el secreto `PSA_STATE_KEY`. Sin esa clave no se puede leer ni modificar sin que el bot lo note. Si la clave no coincide, la corrida se detiene y no pisa el estado.

El tablero público muestra solo datos de mercado y las bandas calculadas con ellos. Tus umbrales y tus respuestas no se publican; para volver a ver las líneas de umbral en el gráfico, agregá la variable `PUBLIC_DASHBOARD_THRESHOLDS: "1"` en el workflow.

En tu compu, sin `PSA_STATE_KEY`, el bot usa un `docs/data/state.json` local (como en la simulación).

## Horario

El workflow corre con el cron `*/10 14-20 * * 1-5` (UTC), o sea cada 10 minutos de lunes a viernes entre las 11:00 y las 17:50 hs de Argentina. GitHub puede demorar las corridas programadas varios minutos cuando tiene mucha carga.

También corre cuando se hace push a `main` de un cambio en el código, en `requirements.txt` o en el workflow. Un push a otra rama no lo dispara, para que una prueba no mande mensajes reales.

---

## Configuración

Todo se cambia en el bloque `env` del paso **Run bot** de `.github/workflows/update-dashboard.yml`.

### Alertas y resumen

| Variable | Valor actual | Qué hace |
|---|---|---|
| `ADAPTIVE_ENABLED` | `1` | `1` usa el aviso de tasa fuera de lo normal |
| `ADAPT_WINDOW_DAYS` | `28` | Días de historial para calcular lo normal |
| `ADAPT_K` | `2.0` | Sensibilidad inicial, en desvíos. Más alto = menos avisos |
| `ADAPT_DIRECTIONS` | `sube,baja` | Avisar cuando la tasa sube, baja o las dos |
| `ADAPT_HOUR_SPAN` | `1` | Horas antes y después que cuentan como el mismo horario |
| `ADAPT_MIN_POINTS` | `15` | Lecturas mínimas en esa franja para avisar |
| `ADAPT_MIN_STD` | `0.25` | Desvío mínimo, para que un período muy quieto no avise por cualquier cosa |
| `ADAPT_K_MIN`, `ADAPT_K_MAX` | `1.25`, `4.0` | Límites de la sensibilidad |
| `FEEDBACK_NOISE_STEP` | `0.25` | Cuánto sube *k* cada "Fue ruido" |
| `FEEDBACK_USEFUL_STEP` | `0.1` | Cuánto baja *k* cada "Me sirvió" |
| `ALERT_ABOVE` | *(vacío)* | Umbral fijo: avisa cuando la TNA llega a ese valor o más, ej. `1D=30` |
| `ALERT_BELOW` | *(vacío)* | Umbral fijo: avisa cuando la TNA cae a ese valor o menos, ej. `7D=24,30D=25` |
| `ALERT_HYSTERESIS` | `0.5` | Puntos que la tasa tiene que alejarse del umbral para volver a avisar |
| `DAILY_SUMMARY` | `1` | `1` manda el resumen diario, `0` lo apaga |
| `SUMMARY_AFTER_AR` | `17:00` | Hora de Argentina desde la que sale el resumen |
| `NOTIFY_ON_BAND_CHANGE_ONLY` | `1` | `1` avisa por banda sólo cuando cambia; `0` avisa en cada corrida, respetando `DEDUP_MINUTES` |
| `DEDUP_MINUTES` | `30` | Minutos mínimos entre avisos de banda sin cambio |
| `SPREAD_ALERT_MIN` | `0.50` | Spread 7D–1D a destacar |

Los cambios hechos con `/umbral` se guardan cifrados en `data/state.enc` y tienen prioridad sobre `ALERT_ABOVE` y `ALERT_BELOW` hasta que mandes `/umbral reset`.

### Datos y comparación

| Variable | Valor actual | Qué hace |
|---|---|---|
| `TERMS` | `1,7,30` | Plazos a seguir, en días |
| `TERM_TOLERANCE_PCT` | `15` | Si BYMA no lista el plazo exacto, toma el más cercano dentro de ese margen. 1D siempre toma el plazo más corto hasta 4 días, porque los viernes y antes de feriados no hay caución a 1 día. |
| `PCTL_WINDOW_DAYS` | `60` | Días de historial para los percentiles |
| `MIN_POINTS_FOR_PCTLS` | `20` | Lecturas mínimas para calcular bandas |
| `LOOKBACK_DAYS` | `180` | Días de historial que muestra el dashboard |
| `COMMANDS_ENABLED` | `1` | `1` lee y contesta comandos de Telegram |
| `BENCHMARKS_ENABLED` | `1` | `1` compara contra plazo fijo e inflación |
| `PLAZO_FIJO_TNA` | *(vacío)* | Fija a mano la TNA del plazo fijo, ej. `20` |
| `INFLACION_MENSUAL_EST` | *(vacío)* | Fija a mano la inflación mensual estimada, ej. `2.1` |
| `DRY_RUN` | *(vacío)* | `1` escribe los mensajes en el log en vez de mandarlos |

---

## Cómo está armado

```
ars-repo-rate-alerts/
├── caucion_alerta.py        # Corrida principal: BYMA → histórico → dashboard → Telegram
├── adaptativo.py            # Tasa fuera de lo normal y aprendizaje con tus respuestas
├── umbrales.py              # Umbrales fijos
├── resumen.py               # Resumen diario
├── comparacion.py           # Plazo fijo e inflación (ArgentinaDatos)
├── comandos.py              # Comandos de Telegram (getUpdates)
├── agregados.py             # Promedios por semana y por mes
├── comun.py                 # Hora AR, JSON y envío a Telegram
├── estado.py                # Estado privado cifrado (PSA_STATE_KEY)
├── requirements.txt         # requests, cryptography
├── tests/                   # Pruebas con datos simulados
├── scripts/simular.py       # Simulación de punta a punta, sin Telegram real
├── .github/workflows/
│   ├── update-dashboard.yml # Corrida programada + commit de datos
│   └── tests.yml            # Pruebas en cada pull request
└── docs/                    # GitHub Pages
    ├── index.html           # Dashboard
    └── data/                # Lo genera el bot
        ├── history.csv      # Todas las lecturas
        ├── dashboard.json   # Datos del dashboard
        └── benchmarks.json  # Plazo fijo e inflación del día
data/
└── state.enc                # Cifrado: avisos, umbrales, sensibilidad, tus respuestas, comandos leídos
```

---

## Pruebas

```bash
pip install -r requirements.txt
python -m unittest discover -s tests -v   # pruebas con datos simulados
python scripts/simular.py /tmp/psa-sim    # corre el bot dos veces con datos inventados y muestra los mensajes
python -m http.server -d /tmp/psa-sim     # dashboard simulado en http://localhost:8000
```

Ninguna de las dos llama a BYMA, a ArgentinaDatos ni a Telegram.

---

> Desarrollado por [@mellialiaga](https://github.com/mellialiaga). Las tasas vienen de la API pública de BYMA y los datos de plazo fijo e inflación de ArgentinaDatos. Son informativos y no constituyen asesoramiento financiero.
