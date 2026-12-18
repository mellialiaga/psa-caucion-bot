#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
PSA Caución Bot — Backend unificado
- Scraping BYMA con sesión correcta (cookies + headers)
- Parseo robusto de la respuesta (tolera int o string en plazo/term)
- Histórico append-only en docs/data/history.csv
- Genera docs/data/dashboard.json con series completas + percentiles
- Envía alertas por Telegram (si TG_BOT_TOKEN está seteado):
    * cambio de banda (1D, por percentiles)
    * alertas por umbral por plazo (1D, 7D, 30D)
    * resumen diario al cierre
- Contesta comandos de Telegram (/tasa, /resumen, /comparar, /umbral)
- Compara contra plazo fijo, billeteras, fondos e inflación (ArgentinaDatos)
- Calculadora de ganancia neta (/calcular) y dólar con aviso de saltos (/dolar)
"""

import bisect
import csv
import json
import logging
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

import requests

import adaptativo
import agregados
import calculadora
import comandos
import comparacion
import dolar
import estado
import oportunidad
import resumen
import vigencia
import umbrales
from comun import (
    ensure_dir,
    load_json,
    now_ar,
    now_utc,
    now_utc_iso,
    label_days,
    send_telegram,
    telegram_call,
    term_label,
    to_ar,
    write_json,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("caucion")


# ══════════════════════════════════════════════
# Config
# ══════════════════════════════════════════════

BYMA_CAUCIONES_URL = (
    "https://open.bymadata.com.ar/vanoms-be-core/rest/api/bymadata/free/cauciones"
)
BYMA_HEADERS = {
    "Connection": "keep-alive",
    "Accept": "application/json, text/plain, */*",
    "Content-Type": "application/json",
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/96.0.4664.110 Safari/537.36"
    ),
    "Origin": "https://open.bymadata.com.ar",
    "Referer": "https://open.bymadata.com.ar/",
    "Accept-Language": "es-US,es-419;q=0.9,es;q=0.8",
}

TIMEOUT = 20
# Validación TLS: siempre activa. Si algún entorno necesita una cadena de
# confianza propia, se indica con BYMA_CA_BUNDLE (ruta a un .pem); nunca se
# desactiva la verificación.
BYMA_VERIFY = os.getenv("BYMA_CA_BUNDLE") or True

DATA_DIR = os.path.join("docs", "data")
HISTORY_CSV = os.path.join(DATA_DIR, "history.csv")
DASHBOARD_JSON = os.path.join(DATA_DIR, "dashboard.json")
STATE_FILE = os.path.join(DATA_DIR, "state.json")   # solo local/simulación (sin clave)
# PSA-07: el estado operativo va cifrado fuera de docs/ (que es el sitio público).
STATE_ENC = os.path.join("data", "state.enc")
BENCH_FILE = os.path.join(DATA_DIR, "benchmarks.json")

# Plazos a seguir, en días. "1" toma el plazo más corto hasta 4 días (cubre
# fines de semana y feriados); el resto, el plazo exacto o el más cercano
# dentro de ±TERM_TOLERANCE_PCT %.
TERMS_DAYS = [int(x) for x in os.getenv("TERMS", "1,7,30").split(",") if x.strip()]
TERMS = [term_label(d) for d in TERMS_DAYS]
TERM_TOLERANCE_PCT = float(os.getenv("TERM_TOLERANCE_PCT", "15"))

# Percentiles / ventanas
PCTL_WINDOW_DAYS = int(os.getenv("PCTL_WINDOW_DAYS", "60"))
MIN_POINTS_FOR_PCTLS = int(os.getenv("MIN_POINTS_FOR_PCTLS", "20"))
LOOKBACK_DAYS = int(os.getenv("LOOKBACK_DAYS", "180"))

# Telegram
TG_BOT_TOKEN  = os.getenv("TG_BOT_TOKEN", "")
TG_CHAT_ID    = os.getenv("TG_CHAT_ID", "")
USERS_JSON_RAW = os.getenv("USERS_JSON", "")

# Alertas
SPREAD_ALERT_MIN         = float(os.getenv("SPREAD_ALERT_MIN", "0.50"))
NOTIFY_ON_BAND_CHANGE    = os.getenv("NOTIFY_ON_BAND_CHANGE_ONLY", "1") == "1"
DEDUP_MINUTES            = int(os.getenv("DEDUP_MINUTES", "30"))

# Alertas por umbral fijo (TNA %). Por defecto no hay ninguno y se usan los
# umbrales adaptativos (adaptativo.py). Un plazo con umbral fijo, por variable
# o por /umbral, deja de usar el adaptativo.
ADAPTIVE_ENABLED = os.getenv("ADAPTIVE_ENABLED", "1") == "1"
ALERT_ABOVE  = umbrales.parse_threshold_env(os.getenv("ALERT_ABOVE", ""))
ALERT_BELOW  = umbrales.parse_threshold_env(os.getenv("ALERT_BELOW", ""))
ALERT_HYSTERESIS = float(os.getenv("ALERT_HYSTERESIS", "0.5"))

# Resumen diario
DAILY_SUMMARY    = os.getenv("DAILY_SUMMARY", "1") == "1"
SUMMARY_AFTER_AR = os.getenv("SUMMARY_AFTER_AR", "15:50")
SUMMARY_BEFORE_AR = os.getenv("SUMMARY_BEFORE_AR", "17:00")

# Comandos de Telegram
COMMANDS_ENABLED = os.getenv("COMMANDS_ENABLED", "1") == "1"

# Comparación con plazo fijo e inflación
BENCHMARKS_ENABLED = os.getenv("BENCHMARKS_ENABLED", "1") == "1"


# ══════════════════════════════════════════════
# Scraping BYMA
# ══════════════════════════════════════════════

def make_byma_session():
    s = requests.Session()
    s.headers.update(BYMA_HEADERS)
    try:
        # FIX: URL base sin fragmento # para que el servidor pueda enviar cookies
        s.get("https://open.bymadata.com.ar/", timeout=TIMEOUT, verify=BYMA_VERIFY)
        log.info("Sesion BYMA inicializada (cookies OK)")
    except Exception as e:
        log.warning("No se pudo inicializar sesion BYMA: %s", e)
    return s


def fetch_byma_cauciones(session):
    # FIX: json={} en vez de data='{"Content-Type":"application/json"}'
    # El body anterior enviaba basura — BYMA lo rechazaba o devolvía vacío.
    resp = session.post(
        BYMA_CAUCIONES_URL,
        json={},
        timeout=TIMEOUT,
        verify=BYMA_VERIFY,
    )
    resp.raise_for_status()
    data = resp.json()

    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in ("data", "cauciones", "result", "items"):
            if key in data and isinstance(data[key], list):
                log.info("Respuesta como dict, usando clave '%s'", key)
                return data[key]
        log.warning("Estructura inesperada de la API: claves=%s", list(data.keys()))
    return []


def fetch_byma_cauciones_with_retry(session, max_retries=3, fetch=None, wait=5):
    """
    Reintenta hasta max_retries veces si BYMA devuelve 0 rows o falla.
    Devuelve (rows, error): error es None si al menos un intento respondió
    (aunque sea vacío) y el texto del último error si todos fallaron. Así un
    timeout o un certificado inválido no se confunden con "no hubo tasas".
    """
    fetch = fetch or fetch_byma_cauciones
    last_error = None
    answered = False
    for attempt in range(1, max_retries + 1):
        try:
            rows = fetch(session)
            answered = True
            if rows:
                return rows, None
            log.warning("BYMA devolvio 0 rows (intento %d/%d)", attempt, max_retries)
        except Exception as e:
            last_error = f"{type(e).__name__}: {e}"[:200]
            log.warning("Error en intento %d/%d: %s", attempt, max_retries, last_error)
        if attempt < max_retries and wait:
            time.sleep(wait)
    return [], (None if answered else last_error)


def normalize_term(row):
    # BYMA hoy manda el plazo en "daysToMaturity"; los otros nombres quedan
    # por compatibilidad con formatos anteriores.
    for field in ("plazo", "term", "termDays", "days", "daysToMaturity", "denominationTerm", "plazoDias"):
        val = row.get(field)
        if val is not None:
            try:
                return int(float(str(val).strip()))
            except (ValueError, TypeError):
                continue
    return None


# Cauciones en dólares que BYMA mezcla en la misma respuesta (por ejemplo
# "CABLE-1512-U-CT-EXT"). El bot sigue la caución en pesos, así que se
# descartan para no mezclar tasas en dólares con tasas en pesos.
DOLLAR_CCY = {"EXT", "USD", "US$", "U$S", "MEP", "CCL", "D", "C"}
DOLLAR_UNDERLYING = {"CABLE", "MEP", "DOLAR", "DOLARES", "USD", "CCL"}


def is_peso_caucion(row):
    ccy = str(row.get("denominationCcy") or "").strip().upper()
    under = str(row.get("underlyingSymbol") or "").strip().upper()
    if ccy in DOLLAR_CCY or under in DOLLAR_UNDERLYING:
        return False
    return True


def normalize_tna(row):
    # Formato actual de BYMA: "vwap" (promedio ponderado del día) y, si no
    # hubo, el último operado ("trade") o el precio de cierre. Vienen como
    # fracción (0.30) o en % (30.0); abajo se pasan a %.
    for field in ("tna", "rate", "interestRate", "tasaNominalAnual", "annualRate", "lastPrice",
                  "vwap", "trade", "settlementPrice", "closingPrice"):
        val = row.get(field)
        if val is not None:
            try:
                v = float(str(val).strip())
                if v <= 0:
                    continue
                if 0 < v < 2:
                    v = v * 100
                return round(v, 4)
            except (ValueError, TypeError):
                continue
    return None


def pick_term(buckets, days, tolerance_pct=None):
    """
    Elige qué plazo de BYMA representa a "days":
    - 1 día: el plazo más corto entre 1 y 4 días (viernes y feriados el
      plazo mínimo es 3 o 4 días).
    - resto: el plazo exacto; si no hay, el más cercano dentro de la tolerancia.
    """
    if tolerance_pct is None:
        tolerance_pct = TERM_TOLERANCE_PCT
    if days == 1:
        short = sorted(p for p in buckets if 1 <= p <= 4)
        return short[0] if short else None
    if days in buckets:
        return days
    tol = max(1, round(days * tolerance_pct / 100))
    near = [p for p in buckets if abs(p - days) <= tol]
    if not near:
        return None
    return min(near, key=lambda p: (abs(p - days), p))


def parse_rates(rows, terms_days=None, observed=None):
    """
    Tasa promedio por plazo pedido. Si se pasa un dict en `observed`, se
    completa con el plazo real de BYMA usado para cada plazo pedido (por
    ejemplo {"1D": 3} un viernes), para mostrarlo junto a la tasa.
    """
    terms_days = terms_days or TERMS_DAYS
    buckets = {}
    kinds = sorted({(str(r.get("underlyingSymbol") or "-"), str(r.get("denominationCcy") or "-"))
                    for r in rows if isinstance(r, dict)})
    if kinds and kinds != [("-", "-")]:
        log.info("Tipos de caución en la respuesta (activo, moneda): %s", kinds)
    for row in rows:
        if not is_peso_caucion(row):
            continue
        plazo = normalize_term(row)
        tna = normalize_tna(row)
        if plazo is None or tna is None or tna <= 0:
            continue
        buckets.setdefault(plazo, []).append(tna)

    log.info("Plazos detectados en la API: %s", sorted(buckets.keys()))

    result = {}
    for d in terms_days:
        p = pick_term(buckets, d)
        if p is None:
            result[term_label(d)] = None
            continue
        if p != d:
            log.info("Plazo %dD tomado del plazo %d días", d, p)
        if observed is not None:
            observed[term_label(d)] = p
        tnas = buckets[p]
        result[term_label(d)] = round(sum(tnas) / len(tnas), 4)
    return result


# ══════════════════════════════════════════════
# Histórico CSV
# ══════════════════════════════════════════════

CSV_FIELDS = ["timestamp", "source", "term", "tna"]


def load_history(terms=None):
    terms = set(terms or TERMS)
    if not os.path.exists(HISTORY_CSV):
        return []
    rows = []
    with open(HISTORY_CSV, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for r in reader:
            try:
                ts_str = r.get("timestamp") or r.get("timestamp_utc", "")
                ts = datetime.fromisoformat(ts_str)
                if ts.tzinfo is None:
                    ts = ts.replace(tzinfo=timezone.utc)
                tna = float(r.get("tna", ""))
                term = (r.get("term") or "").strip().upper()
                if term not in terms:
                    continue
                rows.append({
                    "ts": ts,
                    "timestamp": ts.isoformat(),
                    "source": (r.get("source") or "BYMA").strip(),
                    "term": term,
                    "tna": tna,
                })
            except Exception:
                continue
    rows.sort(key=lambda x: x["ts"])
    return rows


def append_history(new_rows):
    ensure_dir(DATA_DIR)
    existing_keys = set()
    file_exists = os.path.exists(HISTORY_CSV)
    if file_exists:
        with open(HISTORY_CSV, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                ts = r.get("timestamp") or r.get("timestamp_utc", "")
                existing_keys.add((ts, r.get("term", "")))

    wrote = 0
    with open(HISTORY_CSV, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_FIELDS)
        if not file_exists:
            writer.writeheader()
        for row in new_rows:
            key = (row["timestamp"], row["term"])
            if key in existing_keys:
                continue
            writer.writerow({k: row[k] for k in CSV_FIELDS})
            wrote += 1
    return wrote


# ══════════════════════════════════════════════
# Percentiles y bandas
# ══════════════════════════════════════════════

def quantile(values, q):
    if not values:
        return None
    v = sorted(values)
    pos = (len(v) - 1) * q
    lo = int(pos)
    hi = min(lo + 1, len(v) - 1)
    return v[lo] * (1 - (pos - lo)) + v[hi] * (pos - lo)


def compute_percentiles(values):
    n = len(values)
    if n < MIN_POINTS_FOR_PCTLS:
        return {"n": n}
    return {
        "p40": round(quantile(values, 0.40), 4),
        "p60": round(quantile(values, 0.60), 4),
        "p75": round(quantile(values, 0.75), 4),
        "n": n,
    }


def classify_band(tna, pctls):
    if tna is None:
        return "N/A"
    p40 = pctls.get("p40")
    p60 = pctls.get("p60")
    p75 = pctls.get("p75")
    if p40 is None or p60 is None or p75 is None:
        return "SIN_HISTORICO"
    if tna >= p75:
        return "EXCELENTE"
    if tna >= p60:
        return "BUENA"
    if tna >= p40:
        return "ACEPTABLE"
    return "BAJA"


# ══════════════════════════════════════════════
# Series y dashboard
# ══════════════════════════════════════════════

def _downsample(arr, maxp=3000):
    if len(arr) <= maxp:
        return arr
    step = max(1, len(arr) // maxp)
    return arr[::step]


def spread_series(rows):
    """
    Spread 7D-1D por instante de observación: sólo se resta cuando ambos
    plazos se leyeron en el mismo lote (mismo timestamp y fuente). Un lote al
    que le falta un plazo no hereda el valor de otro momento. Si hay filas
    repetidas para un plazo en el mismo lote, vale la última.
    """
    batches = {}
    for r in rows:
        if r["term"] not in ("1D", "7D"):
            continue
        key = (r["timestamp"], r.get("source", "BYMA"))
        batches.setdefault(key, {"ts": r["ts"]})[r["term"]] = r["tna"]
    out = []
    for (stamp, _src), b in sorted(batches.items(), key=lambda kv: kv[1]["ts"]):
        if "1D" in b and "7D" in b:
            out.append({"t": stamp, "v": round(b["7D"] - b["1D"], 2)})
    return out


def latest_observations(rows, terms=None):
    """Último valor conocido de cada plazo con la hora en que se observó."""
    terms = terms or TERMS
    out = {t: None for t in terms}
    for r in rows:
        if r["term"] in out:
            out[r["term"]] = {"tna": r["tna"], "timestamp": r["timestamp"]}
    return out


def build_series(rows, lookback_days, terms=None):
    terms = terms or TERMS
    empty = {t: [] for t in terms}
    empty["spread_7d_1d"] = []
    if not rows:
        return {"series": empty, "last": {}}

    cutoff = rows[-1]["ts"] - timedelta(days=lookback_days)
    filtered = [r for r in rows if r["ts"] >= cutoff]

    series = {t: [{"t": r["timestamp"], "v": r["tna"]} for r in filtered if r["term"] == t] for t in terms}

    spread = spread_series(filtered)

    out_series = {t: _downsample(s) for t, s in series.items()}
    out_series["spread_7d_1d"] = _downsample(spread)

    last = {t: (series[t][-1]["v"] if series[t] else None) for t in terms}
    l1, l7 = last.get("1D"), last.get("7D")
    last.update({
        "spread_7d_1d": round(l7 - l1, 2) if l1 is not None and l7 is not None else None,
        "updated_at": rows[-1]["timestamp"],
        "source": rows[-1]["source"],
    })
    return {"series": out_series, "last": last}


def band_change_events(rows, lookback_days):
    """Cambios de banda 1D a lo largo del histórico, para el gráfico de eventos."""
    vals = [r for r in rows if r["term"] == "1D"]
    if not vals:
        return []
    cutoff = vals[-1]["ts"] - timedelta(days=lookback_days)
    events, prev = [], None
    window_sorted, start_idx = [], 0
    for r in vals:
        bisect.insort(window_sorted, r["tna"])
        start = r["ts"] - timedelta(days=PCTL_WINDOW_DAYS)
        while vals[start_idx]["ts"] < start:
            old = vals[start_idx]["tna"]
            del window_sorted[bisect.bisect_left(window_sorted, old)]
            start_idx += 1
        band = classify_band(r["tna"], compute_percentiles(window_sorted))
        if band in ("SIN_HISTORICO", "N/A"):
            continue
        if prev and band != prev and r["ts"] >= cutoff:
            events.append({"t": r["timestamp"], "v": r["tna"], "from": prev, "to": band})
        prev = band
    return events[-500:]


def build_dashboard(rates, rows, quality, thresholds=None, comparison=None, observed_terms=None):
    now = now_utc_iso()
    tna_1d, tna_7d = rates.get("1D"), rates.get("7D")
    cutoff_pctls = now_utc() - timedelta(days=PCTL_WINDOW_DAYS)
    vals_1d = [r["tna"] for r in rows if r["term"] == "1D" and r["ts"] >= cutoff_pctls]
    pctls_1d = compute_percentiles(vals_1d)
    band_1d = classify_band(tna_1d, pctls_1d)
    data = build_series(rows, LOOKBACK_DAYS)

    obs = latest_observations(rows)
    obs_times = [o["timestamp"] for o in obs.values() if o]
    kpis = {
        # Hora del último dato de mercado, no de la corrida: un fin de semana o
        # una caída de la fuente no hacen que un valor viejo parezca nuevo.
        "updated_at": max(obs_times) if obs_times else None,
        "checked_at": now,
        "quality": quality,
        "as_of": {t: (o["timestamp"] if o else None) for t, o in obs.items()},
        "observed_terms": {t: d for t, d in (observed_terms or {}).items() if d and d != label_days(t)},
        "source": "BYMA",
        "terms": TERMS,
        "last_1d": tna_1d,
        "last_7d": tna_7d,
        "spread_7d_1d": (
            round(tna_7d - tna_1d, 2)
            if tna_1d is not None and tna_7d is not None
            else None
        ),
        "band_1d": band_1d,
        "n_1d_60d": pctls_1d.get("n", 0),
    }
    for t in TERMS:
        kpis[f"last_{t.lower()}"] = rates.get(t)

    return {
        "generated_at": now,
        "quality": quality,
        "meta": {
            "csv_path": HISTORY_CSV,
            "total_rows": len(rows),
            "pctl_window_days": PCTL_WINDOW_DAYS,
            "lookback_days": LOOKBACK_DAYS,
            "terms": TERMS,
        },
        "kpis": kpis,
        "pctls": {"1D": pctls_1d},
        "data": data,
        "aggregates": agregados.build_aggregates(rows, TERMS),
        "thresholds": thresholds or {"sube": {}, "baja": {}},
        "comparison": comparison,
        "events": {"band_changes_1d": band_change_events(rows, LOOKBACK_DAYS)},
    }


# ══════════════════════════════════════════════
# Telegram
# ══════════════════════════════════════════════

def get_users(users_json=None, tg_chat_id=None):
    """
    Chats que reciben avisos y pueden mandar comandos: los de USERS_JSON más
    el de TG_CHAT_ID. Antes, una lista en USERS_JSON dejaba afuera a
    TG_CHAT_ID y el bot ignoraba los comandos de ese chat.
    """
    raw = USERS_JSON_RAW if users_json is None else users_json
    main_chat = TG_CHAT_ID if tg_chat_id is None else tg_chat_id
    users = []
    if raw:
        try:
            data = json.loads(raw)
            if isinstance(data, list):
                users = [u for u in data if isinstance(u, dict) and str(u.get("chat_id", "")).strip()]
            else:
                log.warning("USERS_JSON invalido: se esperaba una lista")
        except Exception as e:
            log.warning("USERS_JSON invalido: %s", e)
    main_chat = str(main_chat or "").strip()
    if main_chat and main_chat not in {str(u.get("chat_id")).strip() for u in users}:
        users.append({"name": "Usuario", "chat_id": main_chat, "capital": None})
    return users


def term_note(term, observed_terms):
    """' (plazo 3 días)' cuando la tasa de un plazo se tomó de otro plazo real."""
    real = (observed_terms or {}).get(term)
    return f" (plazo {real} días)" if real and real != label_days(term) else ""


def format_alert(tna_1d, tna_7d, band, pctls, spread, capital, tna_30d=None, observed_terms=None):
    hora = now_ar().strftime("%H:%M")
    lines = ["<b>PSA Caucion Bot</b>", f"Hora: {hora} hs AR", ""]
    if tna_1d is not None:
        lines.append(f"[{band}] <b>1D{term_note('1D', observed_terms)}:</b> {tna_1d:.2f}% TNA")
    if tna_7d is not None:
        lines.append(f"<b>7D:</b> {tna_7d:.2f}% TNA")
    if tna_30d is not None:
        lines.append(f"<b>30D:</b> {tna_30d:.2f}% TNA")
    if spread is not None:
        lines.append(f"<b>Spread 7D-1D:</b> {spread:+.2f}%")

    p40 = pctls.get("p40")
    if p40 is not None:
        n = pctls.get("n", 0)
        lines += ["", f"Percentiles 60d (n={n}):",
                  f"   p40={p40:.2f}%  p60={pctls['p60']:.2f}%  p75={pctls['p75']:.2f}%"]

    if capital and tna_1d is not None:
        renta = capital * tna_1d / 100 / 365
        lines += ["", f"Renta diaria est.: ${renta:,.0f}"]

    return "\n".join(lines)


VALID_BANDS = ("BAJA", "ACEPTABLE", "BUENA", "EXCELENTE")


def should_notify(band_1d, state, now=None):
    prev_band = state.get("last_band", "")
    last_iso = state.get("last_notify_at", "")

    # Sin banda calculable (falta 1D o no hay histórico) no hay cambio que avisar:
    # una lectura parcial no se compara contra la banda anterior.
    if band_1d not in VALID_BANDS:
        return False, f"banda no calculable ({band_1d})"

    # Primera ejecución con bandas calculadas: avisa una vez para fijar la banda inicial.
    if not prev_band and band_1d in ("BAJA", "ACEPTABLE", "BUENA", "EXCELENTE"):
        return True, f"banda inicial: {band_1d}"

    # Cambio de banda siempre notifica, sin importar el dedup
    if prev_band and band_1d != prev_band:
        return True, f"cambio de banda: {prev_band} -> {band_1d}"

    # Dedup: si ya se notifico hace menos de DEDUP_MINUTES, no volver a notificar
    if last_iso:
        try:
            diff = (now or now_utc()) - datetime.fromisoformat(last_iso)
            if diff.total_seconds() < DEDUP_MINUTES * 60:
                return False, f"dedup ({int(diff.total_seconds()/60)}m < {DEDUP_MINUTES}m)"
        except Exception:
            pass

    if not NOTIFY_ON_BAND_CHANGE:
        return True, "modo siempre-notificar"
    return False, "sin cambio de banda"


DASHBOARD_URL = "https://mellialiaga.github.io/ars-repo-rate-alerts/"


def with_dashboard(text):
    return f'{text}\n\n📊 <a href="{DASHBOARD_URL}">Ver tablero de cauciones</a>'


def broadcast(users, text_for_user, reply_markup=None, only=None):
    """
    Envía a cada usuario y devuelve {chat_id: True/False} con la confirmación
    de Telegram. `only` limita el envío a esos chat_id (para reintentos).
    El estado sólo avanza con lo que Telegram confirmó.
    """
    results = {}
    for user in users:
        chat_id = str(user.get("chat_id", ""))
        if not chat_id or (only is not None and chat_id not in only):
            continue
        ok = bool(send_telegram(TG_BOT_TOKEN, chat_id, with_dashboard(text_for_user(user)), reply_markup))
        results[chat_id] = ok
        log.info("Telegram -> %s: %s", user.get("name", chat_id), "OK" if ok else "FAIL")
    return results


def delivered(results):
    """True si al menos un destinatario confirmó."""
    return any(results.values())


def latest_rates_from_history(rows):
    """Última tasa conocida de cada plazo (para contestar comandos si BYMA falló)."""
    return {t: (o["tna"] if o else None) for t, o in latest_observations(rows).items()}


def send_daily_summary(state, users, rows, cmp, today=None, *, bench=None, decision=None):
    """
    Manda el resumen sólo a quien todavía no lo confirmó hoy. El día se da por
    cerrado (last_summary_date) recién cuando todos los destinatarios lo
    confirmaron; un rechazo se reintenta en la próxima corrida sólo para ese chat.
    """
    today = today or now_ar().date().isoformat()
    text = today_summary_text(rows, cmp)
    if not text:
        log.info("Resumen diario: hoy no hay datos, no se envía")
        return {}
    done = state.get("summary_delivered") or {}
    if done.get("date") != today:
        done = {"date": today, "chats": []}
    targets = {str(u.get("chat_id")) for u in users if u.get("chat_id")} - set(done["chats"])
    def for_user(user):
        if not decision or not bench:
            return text + ("\n\n" + vigencia.NO_CURRENT if decision == {} else "")
        cfg = calculadora.config_costos(state, bench.get("brokers_caucion") or [], user.get("chat_id"))
        return text + "\n\n" + comparacion.format_summary_net(decision, bench, cfg)

    res = broadcast(users, for_user, only=targets)
    done["chats"] = sorted(set(done["chats"]) | {c for c, ok in res.items() if ok})
    state["summary_delivered"] = done
    pending = targets - set(done["chats"])
    if not pending:
        state["last_summary_date"] = today
        log.info("Resumen diario enviado")
    else:
        log.warning("Resumen diario pendiente para %d destinatario(s): se reintenta", len(pending))
    return res


def send_source_outage_notice(state, users, rows, today):
    """Avisa una vez por chat si falla BYMA; no marca el resumen como entregado."""
    done = state.get("outage_notice_delivered") or {}
    if done.get("date") != today:
        done = {"date": today, "chats": []}
    summary = state.get("summary_delivered") or {}
    summarized = set(summary.get("chats", [])) if summary.get("date") == today else set()
    targets = {str(u["chat_id"]) for u in users} - set(done["chats"]) - summarized
    if not targets:
        return {}
    today_times = [to_ar(r["ts"]) for r in rows
                   if r["term"] in TERMS and to_ar(r["ts"]).date().isoformat() == today]
    last = f" Última lectura guardada: {max(today_times):%H:%M} (AR)." if today_times else ""
    text = ("⚠️ <b>Cauciones: BYMA no respondió</b>\nNo pude confirmar una tasa actual."
            f"{last} Consultá la tasa en tu bróker antes del cierre.")
    results = broadcast(users, lambda _u: text, only=targets)
    done["chats"] = sorted(set(done["chats"]) | {c for c, ok in results.items() if ok})
    state["outage_notice_delivered"] = done
    return results


def today_summary_text(rows, cmp):
    today = now_ar().date().isoformat()
    cmp_text = (comparacion.format_comparison(cmp, short=True) if cmp
                else None)
    return resumen.build_summary(rows, TERMS, today, cmp_text)


# ══════════════════════════════════════════════
# Main
# ══════════════════════════════════════════════

def classify_quality(rates, error=None):
    """
    ok      : todos los plazos tienen tasa.
    partial : algunos sí y otros no.
    no_data : BYMA respondió pero sin tasas utilizables (p. ej. fin de semana).
    error   : no se pudo leer la fuente (timeout, TLS, HTTP); no es "sin tasas".
    """
    if error:
        return "error"
    present = [v for v in rates.values() if v is not None]
    if not present:
        return "no_data"
    return "ok" if len(present) == len(rates) else "partial"


def read_market():
    """Devuelve (rates, quality, observed_terms)."""
    rates = {t: None for t in TERMS}
    observed = {}
    error = None
    try:
        session = make_byma_session()
        raw_rows, error = fetch_byma_cauciones_with_retry(session)
        session.close()
        log.info("Rows recibidos de BYMA: %d", len(raw_rows))

        if raw_rows:
            sample = raw_rows[0]
            log.info("Campos primer row: %s", list(sample.keys()))
            log.info("Valores primer row: %s", sample)

        rates = parse_rates(raw_rows, observed=observed)
        if not error and not any(v is not None for v in rates.values()):
            log.warning("No se encontraron tasas. Plazos presentes: %s",
                        sorted({normalize_term(r) for r in raw_rows if normalize_term(r)}))
    except Exception as e:
        error = f"{type(e).__name__}: {e}"[:200]
        log.error("Error scraping BYMA: %s", error)
    quality = classify_quality(rates, error)
    if error:
        log.error("Fuente BYMA no disponible: %s", error)
    return rates, quality, observed


MARKET_OK = ("ok", "partial")


def load_state():
    """Estado operativo (PSA-07).

    - Con PSA_STATE_KEY: data/state.enc cifrado (importa una vez el
      docs/data/state.json viejo si todavía existe).
    - Sin clave y con PSA_REQUIRE_STATE_KEY=1 (el workflow de producción):
      FaltaClave, para no volver a guardar el estado en el repo público.
    - Sin clave fuera de producción (pruebas, simulación): state.json local.
    """
    clave = os.getenv("PSA_STATE_KEY", "")
    if clave:
        return estado.cargar(STATE_ENC, clave, ruta_vieja=STATE_FILE)
    if os.getenv("PSA_REQUIRE_STATE_KEY") == "1":
        raise estado.FaltaClave("falta el secreto PSA_STATE_KEY")
    return load_json(STATE_FILE, {}) or {}


def save_state(state):
    clave = os.getenv("PSA_STATE_KEY", "")
    if clave:
        estado.guardar(STATE_ENC, state, clave, ruta_vieja=STATE_FILE)
    else:
        write_json(STATE_FILE, state)


def public_dashboard(payload, above, below, feedback):
    """Contrato público del tablero (PSA-07).

    El tablero muestra datos de mercado y bandas calculadas con datos de
    mercado. Tus umbrales y tus respuestas a los avisos son personales: solo se
    publican con PUBLIC_DASHBOARD_THRESHOLDS=1.
    """
    if os.getenv("PUBLIC_DASHBOARD_THRESHOLDS") == "1":
        payload["thresholds"] = {"sube": above, "baja": below}
        if "adaptive" in payload:
            payload["adaptive"]["feedback"] = feedback
    else:
        payload.pop("thresholds", None)
        if "adaptive" in payload:
            payload["adaptive"].pop("feedback", None)
    return payload


def main():
    ensure_dir(DATA_DIR)
    log.info("PSA Caucion Bot - inicio (plazos: %s)", ", ".join(TERMS))

    # El estado se abre antes de leer el mercado: si falta la clave o el
    # archivo no se puede abrir, no se manda nada ni se toca ningún archivo.
    try:
        state = load_state()
    except estado.FaltaClave as e:
        log.error("%s. Crealo en Settings > Secrets and variables > Actions. No se corre "
                  "para no publicar el estado del bot.", e)
        sys.exit(2)
    except estado.EstadoIlegible as e:
        log.error("No se pudo abrir el estado cifrado (%s). No se toca nada: revisá que "
                  "PSA_STATE_KEY sea la misma clave de siempre.", e)
        sys.exit(3)

    market = read_market()
    rates, quality = market[0], market[1]
    observed_terms = market[2] if len(market) > 2 else {}
    log.info("TNA %s  quality=%s",
             "  ".join(f"{t}={rates.get(t)}" for t in TERMS), quality)

    now_iso = now_utc_iso()
    new_rows = [
        {"timestamp": now_iso, "source": "BYMA", "term": t, "tna": v}
        for t, v in rates.items() if v is not None
    ]
    appended = append_history(new_rows)
    log.info("Filas nuevas en historico: %d", appended)

    all_rows = load_history()
    log.info("Total filas en historico: %d", len(all_rows))

    users = get_users()

    # Comparación con plazo fijo e inflación (se baja una vez por día).
    bench = comparacion.get_benchmarks(BENCH_FILE) if BENCHMARKS_ENABLED else None
    # Para comandos y comparación: la última tasa conocida de cada plazo, con
    # la hora en que se observó (si BYMA no respondió, no se muestra como actual).
    known_obs = latest_observations(all_rows)
    known_rates = {t: (o["tna"] if o else None) for t, o in known_obs.items()}
    decision_reading = now_iso if quality in MARKET_OK else None
    eligible = vigencia.decision_rates(known_obs, observed_terms, decision_reading, now_utc())
    cmp = comparacion.compare(eligible, bench) if bench and eligible else None
    # Dólar (DolarApi): para /dolar y el aviso de saltos.
    quotes = dolar.fetch_dolares() if dolar.DOLAR_ENABLED else {}

    # Bandas 1D (se calculan aunque no haya Telegram, para el dashboard).
    payload = build_dashboard(rates, all_rows, quality, comparison=cmp, observed_terms=observed_terms)
    band_1d = payload["kpis"]["band_1d"]

    if not TG_BOT_TOKEN:
        log.info("TG_BOT_TOKEN no seteado - omitiendo alertas y comandos.")
    else:
        # 1) Comandos pendientes (antes de las alertas, así /umbral ya cuenta).
        if COMMANDS_ENABLED:
            process_commands(state, users, known_obs, band_1d, all_rows, cmp, now_iso, observed_terms,
                             bench=bench, quotes=quotes, market_usable=quality in MARKET_OK)

        if quality in MARKET_OK:
            # 2) Alerta por cambio de banda (comportamiento original).
            pctls_1d = payload["pctls"]["1D"]
            spread = payload["kpis"]["spread_7d_1d"]
            notify, motivo = should_notify(band_1d, state)
            log.info("Notificar banda: %s (%s)", notify, motivo)
            sent_ok = True
            if notify:
                sent_ok = delivered(broadcast(users, lambda u: format_alert(
                    rates.get("1D"), rates.get("7D"), band_1d, pctls_1d, spread,
                    u.get("capital"), rates.get("30D"), observed_terms)))
                if sent_ok:
                    state["last_notify_at"] = now_iso
                else:
                    log.warning("Aviso de banda no confirmado por Telegram: se reintenta en la próxima corrida")
            if band_1d in VALID_BANDS and sent_ok and (notify or not state.get("last_band")):
                state["last_band"] = band_1d

            # 3) Alertas por umbral fijo (sólo plazos con umbral fijo).
            above, below = umbrales.effective_thresholds(ALERT_ABOVE, ALERT_BELOW, state)
            prev_thr = state.get("threshold_alerts", {})
            events, new_thr = umbrales.check_thresholds(
                rates, above, below, prev_thr, ALERT_HYSTERESIS)
            log.info("Alertas por umbral fijo: %d", len(events))
            if events and not delivered(broadcast(users, lambda u: umbrales.format_threshold_alert(events, u.get("capital")))):
                log.warning("Aviso por umbral no confirmado: el estado no avanza y se reintenta")
                new_thr = prev_thr
            state["threshold_alerts"] = new_thr

            # 4) Alertas adaptativas, con botones para aprender de tus respuestas.
            if ADAPTIVE_ENABLED:
                fixed = set(above) | set(below)
                muted = umbrales.muted_terms(state)
                ad_terms = [t for t in TERMS if t not in fixed and t not in muted]
                prev_ad = state.get("adaptive_alerts", {})
                ad_events, new_ad, _ = adaptativo.check_adaptive(
                    rates, all_rows, ad_terms, state, now_ar())
                log.info("Alertas adaptativas: %d", len(ad_events))
                if ad_events:
                    alert_id = adaptativo.new_alert_id()
                    res = broadcast(users,
                                    lambda u: adaptativo.format_adaptive_alert(ad_events, u.get("capital")),
                                    adaptativo.feedback_keyboard(alert_id))
                    if delivered(res):
                        adaptativo.log_alert(state, alert_id, ad_events, now_iso)
                    else:
                        log.warning("Aviso adaptativo no confirmado: el estado no avanza y se reintenta")
                        new_ad = prev_ad
                state["adaptive_alerts"] = new_ad

            # 5) CAUCIONÁ YA: tasa alta y, por el patrón de horarios, sin
            #    chances de que mejore más tarde. Un aviso por plazo por día.
            if oportunidad.CAUCIONAR_ENABLED:
                op_rates = vigencia.decision_rates(known_obs, observed_terms, decision_reading, now_utc())
                op_events, new_op, op_info = oportunidad.evaluar(op_rates, all_rows, state, now_ar())
                log.info("CAUCIONÁ YA: %d aviso(s) | %s", len(op_events), op_info)
                if op_events:
                    if delivered(broadcast(users, lambda u: oportunidad.format_caucionar(op_events, u.get("capital")))):
                        state["caucionar"] = new_op
                    else:
                        log.warning("Aviso CAUCIONÁ YA no confirmado: se reintenta en la próxima corrida")
                else:
                    state["caucionar"] = new_op

            state.update({"last_seen_at": now_iso})
            for t in TERMS:
                state[f"last_{t.lower()}"] = rates.get(t)

        # 6) Saltos del dólar (apagado por defecto: DOLAR_AVISOS=1 lo prende).
        if quotes:
            dl_events, new_dl = dolar.check_saltos(quotes, state, now_ar().date().isoformat())
            if dl_events and dolar.DOLAR_AVISOS:
                umbral = dolar.umbral_actual(state)
                log.info("Saltos del dólar: %d", len(dl_events))
                if delivered(broadcast(users, lambda u: dolar.format_saltos(dl_events, umbral))):
                    state["dolar"] = new_dl
                else:
                    log.warning("Aviso de dólar no confirmado: se reintenta en la próxima corrida")
            else:
                state["dolar"] = new_dl

        # 7) Resumen antes del cierre. No vender una lectura vieja como actual.
        local = now_ar()
        if DAILY_SUMMARY and resumen.summary_due(local, state, SUMMARY_AFTER_AR, SUMMARY_BEFORE_AR):
            if quality == "error":
                send_source_outage_notice(state, users, all_rows, local.date().isoformat())
            elif quality in MARKET_OK:
                summary_rates = vigencia.decision_rates(known_obs, observed_terms, now_iso, now_utc())
                send_daily_summary(state, users, all_rows, None, bench=bench, decision=summary_rates)

        save_state(state)

    above, below = umbrales.effective_thresholds(ALERT_ABOVE, ALERT_BELOW, state)
    if ADAPTIVE_ENABLED:
        _, _, ad_bands = adaptativo.check_adaptive(known_rates, all_rows, TERMS, state, now_ar(), set())
        fixed = set(above) | set(below) | umbrales.muted_terms(state)
        payload["adaptive"] = {
            "bands": {t: b for t, b in ad_bands.items() if t not in fixed},
            "window_days": adaptativo.ADAPT_WINDOW_DAYS,
            "hour": now_ar().hour,
        }
    public_dashboard(payload, above, below, state.get("feedback_stats", {}))
    write_json(DASHBOARD_JSON, payload)
    log.info("Dashboard escrito -> %s", DASHBOARD_JSON)

    log.info("quality=%s | %s | band=%s | rows=%d", quality,
             " | ".join(f"{t}={rates.get(t)}" for t in TERMS), band_1d, len(all_rows))

    if quality == "error":
        # GitHub Actions debe poder guardar el estado (incluidas las entregas
        # confirmadas) y publicar el aviso de fuente caída. Otros errores
        # siguen abortando antes de este punto; en CLI se conserva el exit 1.
        if os.getenv("GITHUB_ACTIONS") == "true":
            print("::warning title=BYMA no disponible::Sin tasas nuevas. Se conserva la hora del último dato.")
        else:
            sys.exit(1)


def _cuando(obs, now_iso=None):
    """'de las 16:50' si la última tasa es de hoy; si no, 'del 12/12 16:50'."""
    stamps = [o["timestamp"] for o in (obs or {}).values() if o]
    if not stamps:
        return None
    ts = to_ar(datetime.fromisoformat(max(stamps)))
    if ts.date() == now_ar().date():
        return f"de las {ts.strftime('%H:%M')}"
    return f"del {ts.strftime('%d/%m %H:%M')}"


def process_commands(state, users, obs, band_1d, rows, cmp, now_iso=None, observed_terms=None,
                     bench=None, quotes=None, market_usable=True):
    """
    obs: {plazo: {"tna", "timestamp"} | None}, la última observación de cada
    plazo. /tasa muestra la hora del dato cuando no es de esta corrida.

    El cursor de Telegram (tg_update_offset) se guarda en el mismo state.json
    que los cambios que producen los comandos y se confirma a Telegram recién
    en la lectura siguiente. Si el guardado falla, la próxima corrida vuelve a
    leer los mismos mensajes sobre el estado anterior: el efecto queda
    aplicado una sola vez.
    """
    offset = state.get("tg_update_offset")
    rates = {t: (o["tna"] if o else None) for t, o in obs.items()}
    updates = comandos.fetch_updates(TG_BOT_TOKEN, offset)
    if not updates:
        return
    log.info("Mensajes de Telegram pendientes: %d", len(updates))

    def h_umbral(args):
        changed, err = comandos.apply_umbral(args, state, TERMS)
        if err:
            return err
        above, below = umbrales.effective_thresholds(ALERT_ABOVE, ALERT_BELOW, state)
        prefix = "Listo, umbral actualizado.\n\n" if changed else ""
        return prefix + umbrales.describe_thresholds(
            above, below, TERMS, umbrales.muted_terms(state), ADAPTIVE_ENABLED)

    def fixed_terms():
        above, below = umbrales.effective_thresholds(ALERT_ABOVE, ALERT_BELOW, state)
        return set(above) | set(below)

    def h_feedback(value):
        return lambda a: adaptativo.apply_feedback(state, None, value, fixed_terms())

    def h_sens(args):
        if args and args[0].lower() == "reset":
            state["sensitivity"] = {}
            return "Listo, sensibilidad de vuelta al inicio.\n\n" + adaptativo.describe_sensitivity(state, TERMS, fixed_terms())
        return adaptativo.describe_sensitivity(state, TERMS, fixed_terms())

    brokers = (bench or {}).get("brokers_caucion") or []

    def decision():
        return vigencia.decision_rates(obs, observed_terms, now_iso if market_usable else None, now_utc())

    def costos(chat_id=None):
        return calculadora.config_costos(state, brokers, chat_id)

    @comandos.con_chat
    def h_monto(args, chat_id=None):
        montos = state.setdefault("montos", {})
        if not args:
            m = calculadora.monto_de_usuario(state, chat_id, users)
            if m:
                return f"Tu monto es {calculadora.fmt_pesos(m)}. Cambialo con /monto 2.000.000 o borralo con /monto borrar."
            return "Todavía no guardaste un monto. Ejemplo: /monto 1.000.000"
        if args[0].lower() in ("borrar", "reset", "no"):
            montos.pop(str(chat_id), None)
            return "Listo, borré tu monto."
        m = calculadora.parse_monto("".join(args))
        if m is None:
            return f"No entendí el monto «{' '.join(args)}». Ejemplo: /monto 1.000.000"
        montos[str(chat_id)] = m
        return f"Listo, guardé {calculadora.fmt_pesos(m)}. Probá /calcular o /comparar."

    @comandos.con_chat
    def h_calcular(args, chat_id=None):
        monto, plazos, err = comandos.split_calcular(args, TERMS)
        if err:
            return err
        monto = monto or calculadora.monto_de_usuario(state, chat_id, users)
        if not monto:
            return "¿Con cuánto? Ejemplo: /calcular 1.000.000 (o guardalo con /monto 1.000.000)."
        exactas = decision()
        pedidos = plazos or TERMS
        if not any(t in exactas for t in pedidos):
            return with_dashboard(vigencia.NO_CURRENT)
        ops = comparacion.opciones_30d({}, bench) if bench else []
        comparables = []
        for tipo in ("plazo_fijo", "billetera", "fondo"):
            o = next((x for x in ops if x["tipo"] == tipo), None)
            if o:
                comparables.append((o["nombre"], o["tna"], o["rend_30d"]))
        return with_dashboard(calculadora.format_calculo(monto, exactas, costos(chat_id), pedidos,
                                                         _cuando({t: obs[t] for t in exactas}, now_iso), comparables))

    @comandos.con_chat
    def h_comparar(args, chat_id=None):
        exactas = decision()
        if not exactas:
            return with_dashboard(vigencia.NO_CURRENT)
        if not bench:
            return with_dashboard("No hay referencias de plazo fijo o inflación para comparar.")
        monto = calculadora.monto_de_usuario(state, chat_id, users)
        missing = [t for t in TERMS if t not in exactas]
        omitted = "\n\nSin tasa reciente para el plazo exacto: " + ", ".join(missing) + "." if missing else ""
        return with_dashboard(comparacion.format_conviene(
            exactas, bench, costos(chat_id), monto,
            _cuando({t: obs[t] for t in exactas}, now_iso)) + omitted)

    @comandos.con_chat
    def h_comision(args, chat_id=None):
        preferencias = state.setdefault("comisiones_por_chat", {})
        clave = str(chat_id)
        if not args:
            cfg = costos(chat_id)
            return calculadora.describir_costos(cfg) + "\n\nCambiala con /comision bullmarket, /comision 1,5 o /comision iol (ver /comision lista)."
        a = args[0].lower()
        if a in ("reset", "borrar"):
            preferencias.pop(clave, None)
            return "Listo, vuelvo a la configuración general.\n\n" + calculadora.describir_costos(costos(chat_id))
        if a == "lista":
            if not brokers:
                return "Todavía no tengo la lista de brokers. Podés poner tu comisión a mano: /comision 1,5"
            vistos, lines = set(), ["<b>Comisión de caución colocadora</b> (% anual, ArgentinaDatos)"]
            for b in sorted(brokers, key=lambda x: x["anual"]):
                if b["slug"] in vistos:
                    continue
                vistos.add(b["slug"])
                tope = " (hasta)" if b["tope"] else ""
                iva = " + IVA" if b["iva_adicional"] else ""
                lines.append(f"{b['nombre']} <code>{b['slug']}</code>: {calculadora.fmt_pct_ar(b['anual'])}{tope}{iva}")
            return "\n".join(lines)
        if "".join(args).lower() in {"bull", "bullmarket", "bullmarketbrokers"}:
            preferencias[clave] = {"broker": "bullmarket"}
            return "Listo.\n\n" + calculadora.describir_costos(costos(chat_id))
        try:
            v = float(a.replace("%", "").replace(",", "."))
        except ValueError:
            b = calculadora.buscar_broker(brokers, " ".join(args))
            if not b:
                return f"No encontré el broker «{' '.join(args)}». Mirá /comision lista o poné el % a mano: /comision 1,5"
            preferencias[clave] = {"broker": b["slug"]}
            return "Listo.\n\n" + calculadora.describir_costos(costos(chat_id))
        if not 0 <= v <= 20:
            return "La comisión tiene que ser un % anual entre 0 y 20. Ejemplo: /comision 1,5"
        preferencias[clave] = {"anual": v}
        return "Listo.\n\n" + calculadora.describir_costos(costos(chat_id))

    def h_dolar(args):
        changed, err = dolar.apply_salto(args, state)
        if err:
            return err
        texto = dolar.format_dolar(quotes or {}, state, dolar.umbral_actual(state))
        return ("Listo, umbral de salto actualizado.\n\n" + texto) if changed else texto

    handlers = {
        "calcular": h_calcular,
        "calculadora": h_calcular,
        "monto": h_monto,
        "comision": h_comision,
        "comisión": h_comision,
        "dolar": h_dolar,
        "dólar": h_dolar,
        "ruido": h_feedback("down"),
        "sirvio": h_feedback("up"),
        "sirvió": h_feedback("up"),
        "sensibilidad": h_sens,
        "tasa": lambda a: with_dashboard(comandos.format_tasa(
            rates, band_1d, now_ar().strftime("%H:%M"),
            as_of={t: (to_ar(datetime.fromisoformat(o["timestamp"])) if o else None) for t, o in obs.items()},
            current_iso=now_iso, observed_terms=observed_terms)),
        "resumen": lambda a: with_dashboard((today_summary_text(rows, None) or "Todavía no hay datos de hoy.") + "\n\nPara comparar con tasas recientes y tu comisión: /comparar."),
        "comparar": h_comparar,
        "umbral": h_umbral,
        "umbrales": h_umbral,
        "horarios": lambda a: with_dashboard(oportunidad.format_horarios(rows, now_ar())),
        "caucionar": lambda a: with_dashboard(oportunidad.format_horarios(rows, now_ar())),
        "ayuda": lambda a: comandos.HELP_TEXT,
        "help": lambda a: comandos.HELP_TEXT,
    }
    allowed = [u.get("chat_id") for u in users]
    replies, next_offset = comandos.handle_updates(updates, allowed, handlers)
    for chat_id, text in replies:
        ok = send_telegram(TG_BOT_TOKEN, chat_id, text)
        log.info("Respuesta a comando -> %s: %s", chat_id, "OK" if ok else "FAIL")

    # Botones "Me sirvió" / "Fue ruido" de los avisos.
    for fb in comandos.extract_feedback(updates, allowed):
        text = adaptativo.apply_feedback(state, fb["alert_id"], fb["value"], fixed_terms())
        label = "✓ Te sirvió" if fb["value"] == "up" else "✓ Marcado como ruido"
        telegram_call(TG_BOT_TOKEN, "answerCallbackQuery", {"callback_query_id": fb["callback_id"], "text": "Anotado"})
        if fb.get("message_id"):
            telegram_call(TG_BOT_TOKEN, "editMessageReplyMarkup", {
                "chat_id": fb["chat_id"], "message_id": fb["message_id"],
                "reply_markup": adaptativo.done_keyboard(label)})
        send_telegram(TG_BOT_TOKEN, fb["chat_id"], text)
        log.info("Feedback %s sobre aviso %s", fb["value"], fb["alert_id"])
    if next_offset is not None:
        # Se persiste junto con los efectos de los comandos (state.json). No se
        # confirma a Telegram acá: la confirmación es la lectura de la próxima
        # corrida con este offset ya guardado.
        state["tg_update_offset"] = next_offset


if __name__ == "__main__":
    main()
