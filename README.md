# CauciónAR · ARS Repo Rate Alerts

**Track Argentine peso repo rates (*cauciones bursátiles*) on BYMA. Explore the public dashboard or try the Python monitor locally with synthetic data. Telegram alerts are optional.**

**[Ver el tablero público ↗](https://mellialiaga.github.io/ars-repo-rate-alerts/)** · **[Probar la demo sin credenciales ↓](#quick-start-no-credentials)** · **[Cómo contribuir](CONTRIBUTING.md)**

El tablero muestra tasas de cauciones en pesos por plazo y la hora de la última lectura disponible. La demo usa datos ficticios: podés probarla sin un bróker, un bot de Telegram ni claves de API.

[![Update dashboard](https://github.com/mellialiaga/ars-repo-rate-alerts/actions/workflows/scheduled-update.yml/badge.svg)](https://github.com/mellialiaga/ars-repo-rate-alerts/actions/workflows/scheduled-update.yml)
[![Tests](https://github.com/mellialiaga/ars-repo-rate-alerts/actions/workflows/tests.yml/badge.svg)](https://github.com/mellialiaga/ars-repo-rate-alerts/actions/workflows/tests.yml)
[![Dashboard](https://img.shields.io/badge/dashboard-GitHub%20Pages-2ea44f)](https://mellialiaga.github.io/ars-repo-rate-alerts/)
![Python](https://img.shields.io/badge/python-3.11-3776AB)
![Runtime](https://img.shields.io/badge/runtime-GitHub%20Actions-2088FF)

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

## Quick start: no credentials

[Open the live dashboard](https://mellialiaga.github.io/ars-repo-rate-alerts/) and check its last-updated timestamp, or run the simulation below. You'll need Git and Python 3.11.

```bash
git clone https://github.com/mellialiaga/ars-repo-rate-alerts.git
cd ars-repo-rate-alerts
python -m pip install -r requirements.txt
python scripts/simular.py
```

The simulation shows the messages it would have sent and prints the absolute path to a temporary dashboard folder. To open the dashboard, replace `<printed-path>` with that folder path (keep the quotes):

```bash
python -m http.server 8000 --bind 127.0.0.1 --directory "<printed-path>"
```

Open <http://localhost:8000>. The rates are synthetic; the simulation does not contact BYMA, ArgentinaDatos or Telegram. The dashboard loads Plotly from a CDN to render the chart.

Ready to use market data or receive alerts? See [Getting started](#getting-started) for deployment.

> The bot's user-facing name is **PSA Caución Bot**, and its messages are in Spanish (rioplatense). This document is in English.

<p align="center">
  <img src=".github/readme/dashboard-preview.svg" alt="Dashboard preview: KPI tiles for the 1D, 7D and 30D rates and a four-month history chart" width="900">
</p>

<sub>Preview generated from the `dashboard.json` that `scripts/simular.py` produces (synthetic data, not market quotes). The live dashboard is at **[mellialiaga.github.io/ars-repo-rate-alerts](https://mellialiaga.github.io/ars-repo-rate-alerts/)** and fills up as market readings accumulate.</sub>

---

**Contents:** [Quick start](#quick-start-no-credentials) · [Why](#why) · [What it does](#what-it-does) · [Architecture](#architecture) · [Alerting model](#alerting-model) · [Engineering decisions](#engineering-decisions) · [Security](#security-and-privacy) · [Getting started](#getting-started) · [Configuration](#configuration) · [Testing](#testing-and-ci) · [Layout](#repository-layout) · [Limitations](#known-limitations) · [License](#license)

## Why

A *caución* is a short-term collateralized loan traded on BYMA, the Buenos Aires exchange, and one of the most common places to park pesos for 1 to 30 days. Its rate moves during the day, and the useful question is never "what is the rate" but **"is this rate unusual for this term at this time of day?"** Fixed thresholds go stale quickly in a high-inflation market. This project answers that question with a statistical baseline that learns from user feedback, and it runs with **zero infrastructure and zero cost**: no server, no database, no paid APIs.

## What it does

The [dashboard workflow](.github/workflows/scheduled-update.yml) is configured to run about every 10 minutes on weekdays during the Argentina market window. GitHub may delay or skip scheduled runs; check the dashboard timestamp before treating the rates as current. When the workflow runs, it:

1. **Reads** BYMA's free market-data endpoint and extracts the annual nominal rate (TNA) for the 1-, 7- and 30-day terms.
2. **Appends** the reading to an append-only CSV time series (`docs/data/history.csv`).
3. **Evaluates** three independent alert policies (adaptive anomaly, fixed threshold, percentile band) and, between 15:50 and 17:00 AR, a daily pre-close summary.
4. **Answers** pending Telegram commands and feedback buttons, including a net-of-fees gain calculator, a "should I lend on caución?" comparison against time deposits, wallets and money market funds, and dollar quotes.
5. **Publishes** `dashboard.json` and commits everything back to the repository. GitHub Pages serves the static dashboard (Plotly).

<table>
<tr>
<td width="50%"><img src=".github/readme/alert-adaptive.svg" alt="Adaptive alert message on Telegram with feedback buttons"></td>
<td width="50%"><img src=".github/readme/daily-summary.svg" alt="Daily close summary on Telegram, compared with bank time deposits and inflation"></td>
</tr>
<tr>
<td><sub><b>Adaptive alert.</b> Sent when a rate leaves its normal range for that term and hour. The buttons tune the sensitivity.</sub></td>
<td><sub><b>Daily close.</b> Close, intraday range and change per term, benchmarked against bank time deposits and inflation.</sub></td>
</tr>
</table>

<sub>Both messages are the literal output of `python scripts/simular.py`, rendered as images. The simulation uses synthetic data and never calls BYMA or Telegram.</sub>

## Architecture

```mermaid
flowchart LR
    subgraph GH["GitHub (the only runtime)"]
        CRON(["cron 7-59/10 14-20 UTC<br/>Mon–Fri"]) --> RUN["caucion_alerta.py<br/>one stateless run"]
        RUN --> CSV[("docs/data/history.csv<br/>append-only")]
        RUN --> DASH[("docs/data/dashboard.json")]
        RUN --> ENC[("data/state.enc<br/>scrypt + Fernet")]
        CSV & DASH & ENC --> GIT["git commit + push<br/>(git is the database)"]
        GIT --> PAGES["GitHub Pages<br/>docs/index.html + Plotly"]
    end
    BYMA["BYMA Data<br/>free endpoint"] -->|"POST, 3 retries"| RUN
    AD["ArgentinaDatos API<br/>time deposits, CPI"] -->|"once a day, cached"| RUN
    TG["Telegram Bot API"] <-->|"sendMessage<br/>getUpdates (polling)"| RUN
    USER(("Investor")) <--> TG
    USER --> PAGES
```

**One run, step by step**

```mermaid
sequenceDiagram
    autonumber
    participant A as Actions run
    participant S as data/state.enc
    participant B as BYMA
    participant T as Telegram
    participant G as git
    A->>S: decrypt state (fail closed if the key is missing or wrong)
    A->>B: fetch cauciones (3 retries)
    B-->>A: rows, or an error (kept apart from "market closed")
    A->>A: append to history, build the dashboard payload
    A->>T: getUpdates (commands, feedback buttons)
    A->>A: apply /umbral, adjust sensitivity k
    A->>T: alerts (band change, fixed threshold, adaptive)
    T-->>A: delivery confirmed per recipient?
    Note over A: state advances only for confirmed deliveries,<br/>so a failed alert is retried on the next run
    A->>S: encrypt state with a fresh salt
    A->>G: commit data files (pull --rebase and retry once on conflict)
```

The pipeline is a set of small, mostly pure modules orchestrated by `caucion_alerta.py`:

| Module | Responsibility |
|---|---|
| `caucion_alerta.py` | Orchestration: BYMA client, term normalization, history, percentiles, dashboard payload, delivery |
| `adaptativo.py` | Seasonal z-score baseline per term and hour, feedback-driven sensitivity |
| `umbrales.py` | Fixed thresholds with hysteresis and per-chat overrides |
| `resumen.py` | Daily close summary (once per business day) |
| `comparacion.py` | 30-day yield vs. bank time deposits and CPI (ArgentinaDatos) |
| `comandos.py` | Telegram command parsing and `getUpdates` handling |
| `agregados.py` | Weekly and monthly aggregates for the dashboard |
| `estado.py` | Authenticated encryption of the bot state |
| `comun.py` | Argentina time, JSON I/O, Telegram transport |

## Alerting model

Three policies run side by side on each term. A term with a fixed threshold opts out of the adaptive policy.

| Policy | Signal | Re-arm rule |
|---|---|---|
| **Adaptive (default)** | `z = (rate − μ) / max(σ, 0.25)`, where μ and σ come from the last **28 days** at the **same hour ±1**, excluding today. Alerts when `\|z\| ≥ k`. Needs at least 15 readings in that window. | Re-arms when `\|z\| < k − 1` |
| **Fixed threshold** | The rate crosses a value you set, upward or downward (`/umbral 1D 30`). | The rate moves 0.5 pts back past the threshold (hysteresis) |
| **Percentile band (1D)** | 1D moves between bands built from 60-day percentiles: `BAJA < p40 ≤ ACEPTABLE < p60 ≤ BUENA < p75 ≤ EXCELENTE`. Needs at least 20 readings. | Alerts on band change only, with a 30-minute dedup |

**Human-in-the-loop sensitivity.** Each adaptive alert carries 👍 / 🔕 buttons. *Noise* raises `k` by 0.25 (fewer alerts) and *useful* lowers it by 0.1, clamped to `[1.25, 4.0]`. Each alert counts once. The asymmetry is deliberate: alert fatigue is corrected faster than under-alerting.

**Term normalization.** BYMA does not always list an exact 1-day term (Fridays, days before holidays). `1D` takes the shortest term up to 4 days; the other terms take the exact match or the nearest one within ±15 %. The dashboard shows which term was actually observed.

### Telegram commands

| Command | Reply |
|---|---|
| `/tasa` | Current 1D, 7D and 30D rates, with the 1D band |
| `/resumen` | Today against the previous business day |
| `/calcular` · `/calcular 1.000.000` · `/calcular 2,5M 7D` | Net gain in pesos per term after broker fee, BYMA fees and VAT, plus the 30-day result when rolling the position |
| `/monto` · `/monto 50.000.000` · `/monto borrar` | Save your amount for `/calcular` and `/comparar` (stored per chat in the encrypted state) |
| `/comision` · `/comision bullmarket` · `/comision 1,5` · `/comision iol` · `/comision lista` · `/comision reset` | Set a fee profile per chat in encrypted state for `/calcular` and `/comparar` |
| `/comparar` | Every option ranked by 30-day return: caución (net), time deposits, wallets, top money market funds, with projected returns against inflation, not an execution quote |
| `/dolar` · `/dolar salto 1,5` | Official, MEP, CCL and blue quotes with the gap to the official rate; change the jump alert threshold |
| `/umbral` · `/umbral 1D 30` · `/umbral 7D baja 25` · `/umbral 30D auto` · `/umbral 30D off` · `/umbral reset` | Show or change the policy of each term |
| `/sensibilidad` · `/sensibilidad reset` | Current `k` per term and feedback counts |
| `/ruido` · `/sirvio` | Feedback on the last alert, same as the buttons |
| `/ayuda` | Command list |

Commands are handled by **polling** on each scheduled run, so replies wait for the next successful run (see [Known limitations](#known-limitations)). The bot ignores every chat that is not listed in `TG_CHAT_ID` or `USERS_JSON`.

## Engineering decisions

| Decision | Rationale | Trade-off |
|---|---|---|
| **GitHub Actions as the only runtime** | No server to patch or pay for. Cron, secrets, logs and an audit trail come built in. | Scheduled runs can drift by minutes and are disabled after 60 days without repository activity. |
| **Git as the datastore** | Every reading is versioned and diffable, and Pages serves the same files. | The repository grows with history (one CSV row per term per run). |
| **Polling (`getUpdates`) instead of a webhook** | Keeps the system serverless. | Commands wait for the next successful run. |
| **At-least-once delivery, state after ack** | State advances only for recipients whose delivery Telegram confirmed, so a failed send is retried instead of silently lost. The update offset is only acknowledged after state is saved, and a replayed command applies once. | A send that succeeded but was not confirmed can repeat once. |
| **`concurrency` without cancellation** | Runs queue instead of being cancelled mid-write, which could lose state after replying to commands. | A slow run delays the next one. |
| **Errors kept apart from empty data** | A timeout or a TLS failure is reported as `error` (exit 1), never as "market closed", so the dashboard does not lie. | — |
| **Encrypted state in a public repo** | Preferences and feedback stay private while market data stays public and auditable. | Losing `PSA_STATE_KEY` loses what the bot learned. |
| **Standard library first** | Two runtime dependencies (`requests`, `cryptography`). | Hand-written statistics (quantiles, z-scores). |

## Security and privacy

- **Authenticated encryption at rest.** `data/state.enc` holds sent alerts, thresholds, sensitivity, feedback and the Telegram update cursor. The key is derived from `PSA_STATE_KEY` with **scrypt** (n = 2¹⁵, r = 8, p = 1) and a new random salt on every save, then sealed with **Fernet** (AES-128-CBC + HMAC-SHA256).
- **Fail closed.** If the secret is missing, the run exits with code 2 before touching any file. If the state cannot be decrypted (wrong key or tampering), it exits with code 3 and **never** replaces it with an empty one.
- **The public surface is market data only.** User thresholds and feedback are not published unless `PUBLIC_DASHBOARD_THRESHOLDS=1`.
- **TLS verification is always on.** A custom CA bundle can be supplied with `BYMA_CA_BUNDLE`; verification is never disabled.
- **Least-privilege CI.** The test workflow has `contents: read` and no secrets. The production workflow only runs on `main`, so a push to a feature branch can never send real messages.

## Getting started

<details>
<summary><b>1. Create the Telegram bot</b></summary>

1. Create a bot with [@BotFather](https://t.me/BotFather) (`/newbot`) and keep the token.
2. Send any message to the bot and get your `chat_id` (for example with [@userinfobot](https://t.me/userinfobot)).
3. If the bot has a webhook configured, commands cannot be read by polling. Remove it with `https://api.telegram.org/bot<TOKEN>/deleteWebhook`.

</details>

<details>
<summary><b>2. Add the repository secrets</b> (Settings → Secrets and variables → Actions)</summary>

| Secret | Required | Purpose |
|---|---|---|
| `PSA_STATE_KEY` | **Yes** | Long random passphrase that encrypts the bot state. Keep a copy in your password manager: if it is lost, the bot loses what it learned. |
| `TG_BOT_TOKEN` | No | Telegram bot token. Without it the bot only collects data and builds the dashboard. |
| `TG_CHAT_ID` | No | The one chat that receives alerts and may send commands. |
| `USERS_JSON` | No | Several recipients; replaces `TG_CHAT_ID` when present. |

`USERS_JSON` format (`capital` is used to estimate daily income):

```json
[
  { "name": "Ana",   "chat_id": "123456789", "capital": 5000000 },
  { "name": "Bruno", "chat_id": "987654321", "capital": 2000000 }
]
```

</details>

<details>
<summary><b>3. Enable the workflow and GitHub Pages</b></summary>

- **Actions → Update dashboard (BYMA + history) → Enable workflow**, because GitHub disables scheduled workflows after 60 days without activity. **Run workflow** starts a manual run.
- **Settings → Pages → Deploy from a branch → `main` / `docs`.** The dashboard is published at `https://<user>.github.io/ars-repo-rate-alerts/`.

</details>

### Run locally with synthetic data

See [Quick start](#quick-start-no-credentials). When running the actual bot locally, `DRY_RUN=1` logs messages instead of sending them, but it does not replace the synthetic simulation.

## Configuration

All settings are environment variables in the **Run bot** step of `.github/workflows/scheduled-update.yml`.

<details>
<summary><b>Alerts and summary</b></summary>

| Variable | Default | Effect |
|---|---|---|
| `ADAPTIVE_ENABLED` | `1` | Enables the adaptive anomaly alert |
| `ADAPT_WINDOW_DAYS` | `28` | Days of history for the baseline |
| `ADAPT_K` | `2.0` | Initial sensitivity in standard deviations (higher = fewer alerts) |
| `ADAPT_DIRECTIONS` | `sube,baja` | Alert on rises, drops or both |
| `ADAPT_HOUR_SPAN` | `1` | Hours before and after that count as the same time of day |
| `ADAPT_MIN_POINTS` | `15` | Minimum readings in the window |
| `ADAPT_MIN_STD` | `0.25` | Floor for σ, so a very quiet period does not alert on noise |
| `ADAPT_K_MIN`, `ADAPT_K_MAX` | `1.25`, `4.0` | Bounds for `k` |
| `FEEDBACK_NOISE_STEP` / `FEEDBACK_USEFUL_STEP` | `0.25` / `0.1` | How much each button moves `k` |
| `ALERT_ABOVE` / `ALERT_BELOW` | *(empty)* | Fixed thresholds, e.g. `1D=30` or `7D=24,30D=25` |
| `ALERT_HYSTERESIS` | `0.5` | Points the rate must move back before alerting again |
| `DAILY_SUMMARY` / `SUMMARY_AFTER_AR` / `SUMMARY_BEFORE_AR` | `1` / `15:50` / `17:00` | Daily summary during the local pre-close window. If BYMA is unreachable, Telegram sends a one-time outage notice per chat without marking the summary delivered. |
| `NOTIFY_ON_BAND_CHANGE_ONLY` | `1` | Band alerts only on change (`0` = every run, respecting `DEDUP_MINUTES`) |
| `DEDUP_MINUTES` | `30` | Minimum minutes between band alerts without a change |
| `SPREAD_ALERT_MIN` | `0.50` | 7D–1D spread worth highlighting |

Changes made with `/umbral` are stored in the encrypted state and take precedence over `ALERT_ABOVE` / `ALERT_BELOW` until `/umbral reset`.

</details>

<details>
<summary><b>Data and benchmarks</b></summary>

| Variable | Default | Effect |
|---|---|---|
| `TERMS` | `1,7,30` | Terms to track, in days |
| `TERM_TOLERANCE_PCT` | `15` | Nearest-term tolerance when BYMA does not list the exact term |
| `PCTL_WINDOW_DAYS` / `MIN_POINTS_FOR_PCTLS` | `60` / `20` | Percentile window and minimum readings |
| `LOOKBACK_DAYS` | `180` | History shown on the dashboard |
| `COMMANDS_ENABLED` | `1` | Read and answer Telegram commands |
| `BENCHMARKS_ENABLED` | `1` | Compare against time deposits and inflation |
| `PLAZO_FIJO_TNA` / `INFLACION_MENSUAL_EST` | *(empty)* | Manual overrides, e.g. with the BCRA REM inflation forecast |
| `BILLETERAS_FCI` | `Mercado Pago=Mercado Fondo - Clase A;Personal Pay=Delta Pesos - Clase X;Ualá=Ualintec Ahorro Pesos - Clase A` | Wallets that invest in a money market fund, as `Wallet=Fund class` |
| `CUENTAS_REMUNERADAS` | *(empty)* | Fixed-rate accounts with no free data source, as `Name=TNA:cap`, e.g. `Naranja X=20:1000000;Ualá Plus=24:1000000` |
| `FCI_MIN_PATRIMONIO` / `FCI_TOP` | `50000000000` / `2` | Minimum fund size for the ranking, and how many funds `/comparar` shows |
| `PUBLIC_DASHBOARD_THRESHOLDS` | *(empty)* | `1` shows your thresholds on the public chart |
| `DRY_RUN` | *(empty)* | `1` logs messages instead of sending them |

Benchmarks come from [ArgentinaDatos](https://argentinadatos.com): the average 30-day retail time-deposit rate published by banks, the latest monthly CPI from INDEC, the daily unit value of every money market fund (the rate is the last day's change, annualized) and brokers' caución fees. They are fetched once a day and cached in `docs/data/benchmarks.json`; if a source fails, the last good value is used. Caución figures in `/calcular` and `/comparar` are net of fees; the others are as published.

</details>

<details>
<summary><b>Calculator fees</b></summary>

| Variable | Default | Effect |
|---|---|---|
| `CAUCION_COMISION_ANUAL` | `1.0` | Broker fee, % per year on the future amount, prorated by days. `/comision` overrides it |
| `CAUCION_BROKER` | *(empty)* | Take the fee from the ArgentinaDatos list instead, e.g. `iol`, `bullmarket`, `cocos` |
| `CAUCION_DERECHO_MERCADO` / `CAUCION_GARANTIAS` | `0.045` / `0.045` | BYMA market fee and collateral fee, % per 90 days, prorated up to 90 days |
| `CAUCION_IVA` | `21` | VAT on the fees |

The dashboard starts in gross mode. Choose **Bull Market (referencia)** or **Otro bróker (manual)** to see net returns and compare them to the 30-day deposit and estimated inflation. Browser preferences stay on the device and are not synchronized to Telegram or exported in market data. The Bull Market preset uses a rounded 1% annual broker fee, 0.045% market fee per 90 days (no second guarantee charge), and 21% VAT. It is an estimate based on the [published broker price list](https://bullmarket.com.ar/aranceles/), not a statement of individual contract terms. Manual profiles model proportional fees only, not minimum fees or flat charges.

BYMA fees follow its published table (*Derechos de mercado sobre operaciones*, reference 06: proportional to the term up to 90 days, on the future amount). Income tax is not included.

</details>

<details>
<summary><b>Dollar</b></summary>

| Variable | Default | Effect |
|---|---|---|
| `DOLAR_ENABLED` | `1` | Read quotes from [DolarApi](https://dolarapi.com) on each run, for `/dolar` |
| `DOLAR_AVISOS` | `0` | `1` sends an alert when a quote jumps; off until you turn it on |
| `DOLAR_SALTO_PCT` | `2.0` | Jump size, % against the previous business day's last value (or the last alerted value). `/dolar salto N` overrides it |
| `DOLAR_CASAS` | `oficial,bolsa,contadoconliqui,blue` | Quotes watched for jumps |

Jumps are only checked when the bot runs, so on the cron schedule.

</details>

## Testing and CI

| Layer | What it covers | Where it runs |
|---|---|---|
| Unit tests (100) | Net gain calculator and fee prorating, amount parsing, money market rates and wallet mapping, the ranked comparison, dollar jumps and their daily reference, term selection and tolerance, retries, errors vs. empty data, TLS verification, percentile bands, adaptive baseline and feedback, thresholds and hysteresis, per-recipient delivery, command offset and replay, encrypted state (wrong key, tampering, migration from the old public file), Argentina clock boundaries | `tests/`, on every pull request |
| End-to-end simulation | Four months of synthetic history, two full runs (14:00 and 16:05), commands and button feedback, every outgoing message printed | `scripts/simular.py`, on every pull request |

```bash
python -m unittest discover -s tests -v
```

Nothing in the test suite or the simulation calls BYMA, ArgentinaDatos, DolarApi or Telegram.

## Repository layout

```
├── caucion_alerta.py      # Orchestrator: BYMA → history → alerts → dashboard
├── adaptativo.py          # Seasonal z-score baseline + feedback-tuned sensitivity
├── umbrales.py            # Fixed thresholds with hysteresis
├── resumen.py             # Daily close summary
├── comparacion.py         # Time deposits, wallets, money market funds, inflation
├── calculadora.py         # Net gain after broker and BYMA fees
├── dolar.py               # Dollar quotes and jump alerts
├── comandos.py            # Telegram commands (getUpdates)
├── agregados.py           # Weekly and monthly aggregates
├── estado.py              # Encrypted state (scrypt + Fernet)
├── comun.py               # Time zone, JSON, Telegram transport
├── scripts/simular.py     # End-to-end simulation with synthetic data
├── tests/                 # unittest suite
├── data/state.enc         # Encrypted bot state
├── docs/                  # GitHub Pages: index.html + data/ (history.csv, dashboard.json, benchmarks.json)
└── .github/
    ├── workflows/         # scheduled-update.yml (production), tests.yml (CI)
    └── readme/            # Images used in this README
```

## Known limitations

- **Command latency.** Replies wait for the next successful run; they may be delayed outside scheduled hours or if runs are delayed or missed. Telegram keeps pending updates for 24 hours, so a command sent on a weekend is lost. Instant replies would need a webhook on a small serverless function.
- **Schedule drift.** GitHub may delay scheduled runs by several minutes under load, and disables them after 60 days without repository activity.
- **Data source.** BYMA's free endpoint is undocumented and may change shape. The parser accepts several response layouts and logs unexpected ones.
- **Cold start.** The adaptive policy needs 15 readings per term and hour window, and the percentile bands need 20, so a fresh deployment stays quiet during its first business days.
- **Fees and taxes.** Caución figures subtract the configured broker fee, BYMA fees and VAT, but not income tax. Wallet and fund rates are as published, and a fund's rate is a single day annualized, so it is noisy.
- **Fixed-rate accounts.** Remunerated accounts such as Naranja X or Ualá Plus have no free data source and must be loaded by hand in `CUENTAS_REMUNERADAS`.

## License

The code and project documentation are available under the [MIT License](LICENSE). Third-party dependencies keep their own licenses. MIT does not grant rights to redistribute market or benchmark data from external sources; check their terms before republishing that data.

---

<sub>Built by [@mellialiaga](https://github.com/mellialiaga). Rates come from BYMA's public market data; time-deposit and inflation figures come from ArgentinaDatos. For information only, not financial advice.</sub>


### Vigencia de tasas para decidir

El tablero, `/comparar`, `/calcular` y el aviso de oportunidad no usan tasas
guardadas como si fueran operables. La comparación toma lecturas de BYMA de
la consulta vigente, de menos de 25 minutos, entre las 11:00 y las 17:00
(Argentina, días de semana), y solo si el plazo observado coincide con el
plazo solicitado. Por ejemplo, 3 días no se comparan como 1 día. Los datos
anteriores siguen disponibles como referencia histórica. El resumen previo
al cierre solo añade una proyección si hay tasas aptas, con el perfil de
costos de cada chat (`/comision bullmarket` para Bull Market). La hora es la
de observación por el bot: no garantiza una tasa ni reemplaza las puntas
vigentes del bróker.
