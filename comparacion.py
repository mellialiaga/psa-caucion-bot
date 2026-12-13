# -*- coding: utf-8 -*-
"""
Comparación de la caución contra plazo fijo e inflación.

Fuente por defecto: ArgentinaDatos (API pública y gratuita, sin clave).
- Plazo fijo: /v1/finanzas/tasas/plazoFijo  -> TNA a 30 días por banco
  (campo tnaClientes, en fracción: 0.2 = 20 %). Se usa el promedio.
- Inflación: /v1/finanzas/indices/inflacion -> última variación mensual
  publicada (INDEC). Se toma como estimación del mes en curso.

Ambos valores se pueden fijar a mano con PLAZO_FIJO_TNA e
INFLACION_MENSUAL_EST (por ejemplo, con el dato del REM del BCRA).
Los datos se bajan una vez por día y se guardan en docs/data/benchmarks.json.
"""

import logging
import os
from datetime import datetime, timedelta, timezone

import requests

from comun import fmt_pct, label_days, load_json, now_utc_iso, write_json

log = logging.getLogger("caucion")

PLAZO_FIJO_URL = os.getenv(
    "PLAZO_FIJO_URL", "https://api.argentinadatos.com/v1/finanzas/tasas/plazoFijo"
)
INFLACION_URL = os.getenv(
    "INFLACION_URL", "https://api.argentinadatos.com/v1/finanzas/indices/inflacion"
)
BENCH_MAX_AGE_HOURS = float(os.getenv("BENCH_MAX_AGE_HOURS", "20"))


def _env_float(name):
    raw = os.getenv(name, "").strip()
    if not raw:
        return None
    try:
        return float(raw.replace("%", "").replace(",", "."))
    except ValueError:
        return None


def parse_plazo_fijo(data):
    vals = []
    best = None
    for e in data or []:
        try:
            v = float(e.get("tnaClientes") or 0)
        except (TypeError, ValueError):
            continue
        if v <= 0:
            continue
        v = v * 100 if v < 2 else v
        vals.append(v)
        if best is None or v > best[1]:
            best = (e.get("entidad", "?"), v)
    if not vals:
        return None
    return {
        "tna_promedio": round(sum(vals) / len(vals), 2),
        "tna_max": round(best[1], 2),
        "entidad_max": best[0],
        "n_bancos": len(vals),
    }


def parse_inflacion(data):
    pts = [p for p in (data or []) if isinstance(p, dict) and p.get("valor") is not None]
    if not pts:
        return None
    pts.sort(key=lambda p: p.get("fecha", ""))
    last = pts[-1]
    return {"mensual": float(last["valor"]), "fecha": last.get("fecha")}


def fetch_benchmarks(get=None):
    get = get or requests.get
    bench = {"fetched_at": now_utc_iso(), "fuente": "ArgentinaDatos"}
    try:
        r = get(PLAZO_FIJO_URL, timeout=20)
        r.raise_for_status()
        bench["plazo_fijo"] = parse_plazo_fijo(r.json())
    except Exception as e:
        log.warning("No se pudo leer plazo fijo: %s", e)
    try:
        r = get(INFLACION_URL, timeout=20)
        r.raise_for_status()
        bench["inflacion"] = parse_inflacion(r.json())
    except Exception as e:
        log.warning("No se pudo leer inflación: %s", e)
    return bench


def apply_overrides(bench):
    bench = dict(bench or {})
    pf = _env_float("PLAZO_FIJO_TNA")
    if pf is not None:
        bench["plazo_fijo"] = {"tna_promedio": pf, "tna_max": pf, "entidad_max": "manual", "n_bancos": 0}
    inf = _env_float("INFLACION_MENSUAL_EST")
    if inf is not None:
        bench["inflacion"] = {"mensual": inf, "fecha": "manual"}
    return bench


def get_benchmarks(cache_path, get=None, now=None):
    """Usa el caché si tiene menos de BENCH_MAX_AGE_HOURS; si no, baja de nuevo."""
    now = now or datetime.now(timezone.utc)
    cached = load_json(cache_path, {}) or {}
    fresh = False
    try:
        age = now - datetime.fromisoformat(cached.get("fetched_at", ""))
        fresh = age < timedelta(hours=BENCH_MAX_AGE_HOURS)
    except Exception:
        pass

    if not fresh:
        new = fetch_benchmarks(get)
        # Si falla una de las fuentes, se conserva el último dato bueno.
        for k in ("plazo_fijo", "inflacion"):
            if not new.get(k) and cached.get(k):
                new[k] = cached[k]
        cached = new
        write_json(cache_path, cached)

    return apply_overrides(cached)


def yield_30d(tna, days):
    """Rendimiento efectivo en 30 días renovando la caución al mismo plazo."""
    if tna is None or not days:
        return None
    return ((1 + tna / 100 * days / 365) ** (30 / days) - 1) * 100


def compare(rates, bench):
    """
    Devuelve una lista por plazo con:
      rend_30d  -> rendimiento efectivo en 30 días (%)
      vs_pf     -> diferencia contra el plazo fijo a 30 días (pts del rendimiento mensual)
      real      -> rendimiento real mensual contra la inflación (%)
    """
    pf = (bench or {}).get("plazo_fijo") or {}
    inf = (bench or {}).get("inflacion") or {}
    pf_30 = pf.get("tna_promedio") * 30 / 365 if pf.get("tna_promedio") else None
    infl = inf.get("mensual")

    out = []
    for term, tna in rates.items():
        r30 = yield_30d(tna, label_days(term))
        row = {"term": term, "tna": tna, "rend_30d": None, "vs_pf": None, "real": None}
        if r30 is not None:
            row["rend_30d"] = round(r30, 2)
            if pf_30 is not None:
                row["vs_pf"] = round(r30 - pf_30, 2)
            if infl is not None:
                row["real"] = round(((1 + r30 / 100) / (1 + infl / 100) - 1) * 100, 2)
        out.append(row)
    return {
        "plazo_fijo_tna": pf.get("tna_promedio"),
        "plazo_fijo_30d": round(pf_30, 2) if pf_30 is not None else None,
        "plazo_fijo_max": pf.get("tna_max"),
        "plazo_fijo_max_entidad": pf.get("entidad_max"),
        "inflacion_mensual": infl,
        "inflacion_fecha": inf.get("fecha"),
        "rows": out,
    }


def format_comparison(cmp, short=False):
    if not cmp or not cmp.get("rows"):
        return "Sin datos para comparar."
    pf, infl = cmp.get("plazo_fijo_tna"), cmp.get("inflacion_mensual")
    lines = ["<b>Caución vs plazo fijo e inflación</b> (en 30 días)"]
    if pf is not None:
        lines.append(f"Plazo fijo 30d: {fmt_pct(pf)} TNA promedio → {fmt_pct(cmp['plazo_fijo_30d'])} en el mes")
    else:
        lines.append("Plazo fijo: sin dato")
    if infl is not None:
        fecha = cmp.get("inflacion_fecha") or ""
        ref = f" (dato {fecha[5:7]}/{fecha[:4]})" if len(fecha) >= 7 and fecha != "manual" else ""
        lines.append(f"Inflación estimada: {fmt_pct(infl)} mensual{ref}")
    else:
        lines.append("Inflación: sin dato")
    lines.append("")

    for row in cmp["rows"]:
        if row["rend_30d"] is None:
            continue
        verdict = ""
        if row["vs_pf"] is not None:
            verdict = " ✅ le gana al plazo fijo" if row["vs_pf"] > 0 else " ⚠️ rinde menos que el plazo fijo"
        line = f"<b>{row['term']}</b>: {fmt_pct(row['rend_30d'])} en 30 días{verdict}"
        lines.append(line)
        if not short and row["real"] is not None:
            lines.append(f"     real contra inflación: {fmt_pct(row['real'], signed=True)} mensual")
    if not short:
        lines += ["", "Rendimientos brutos, sin comisiones ni impuestos."]
    return "\n".join(lines)
