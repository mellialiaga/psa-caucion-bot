# -*- coding: utf-8 -*-
"""
Comparación de la caución contra plazo fijo, billeteras, fondos money market
e inflación.

Fuente por defecto: ArgentinaDatos (API pública y gratuita, sin clave).
- Plazo fijo: /v1/finanzas/tasas/plazoFijo  -> TNA a 30 días por banco
  (campo tnaClientes, en fracción: 0.2 = 20 %). Se usa el promedio.
- Inflación: /v1/finanzas/indices/inflacion -> última variación mensual
  publicada (INDEC). Se toma como estimación del mes en curso.

- Fondos money market: /v1/finanzas/fci/mercadoDinero/ultimo y /penultimo
  -> valor de cuotaparte de cada fondo en los dos últimos días con datos. La
  TNA sale de la variación entre ambos (rinde del último día, anualizado).
- Billeteras: las que invierten en un fondo money market (Mercado Pago,
  Personal Pay, Ualá) se leen de ese fondo (BILLETERAS_FCI). Las cuentas
  remuneradas con tasa fija (Naranja X, Ualá Plus, Brubank) no tienen una
  fuente gratuita: se cargan a mano en CUENTAS_REMUNERADAS.
- Comisiones de brokers para caución: /v1/finanzas/brokers/comisiones.

Plazo fijo e inflación se pueden fijar a mano con PLAZO_FIJO_TNA e
INFLACION_MENSUAL_EST (por ejemplo, con el dato del REM del BCRA).
Los datos se bajan una vez por día y se guardan en docs/data/benchmarks.json.
"""

import logging
import os
from datetime import datetime, timedelta, timezone

import requests

from comun import now_utc, fmt_pct, fmt_pts, label_days, load_json, now_utc_iso, write_json

log = logging.getLogger("caucion")

PLAZO_FIJO_URL = os.getenv(
    "PLAZO_FIJO_URL", "https://api.argentinadatos.com/v1/finanzas/tasas/plazoFijo"
)
INFLACION_URL = os.getenv(
    "INFLACION_URL", "https://api.argentinadatos.com/v1/finanzas/indices/inflacion"
)
FCI_ULTIMO_URL = os.getenv(
    "FCI_ULTIMO_URL", "https://api.argentinadatos.com/v1/finanzas/fci/mercadoDinero/ultimo"
)
FCI_PENULTIMO_URL = os.getenv(
    "FCI_PENULTIMO_URL", "https://api.argentinadatos.com/v1/finanzas/fci/mercadoDinero/penultimo"
)
BROKERS_URL = os.getenv(
    "BROKERS_URL", "https://api.argentinadatos.com/v1/finanzas/brokers/comisiones"
)
BENCH_MAX_AGE_HOURS = float(os.getenv("BENCH_MAX_AGE_HOURS", "20"))
# Versión del formato del caché: un caché viejo sin fondos ni billeteras se
# vuelve a bajar aunque no haya vencido.
BENCH_VERSION = 2

# Fondos que se comparan: en pesos, con al menos este patrimonio (evita fondos
# chicos con rindes raros) y con datos de los últimos FCI_MAX_DIAS días.
FCI_MIN_PATRIMONIO = float(os.getenv("FCI_MIN_PATRIMONIO", "50000000000"))
FCI_MAX_DIAS = int(os.getenv("FCI_MAX_DIAS", "7"))
FCI_TOP = int(os.getenv("FCI_TOP", "2"))

# Billetera=Fondo; separados por punto y coma.
BILLETERAS_FCI_DEFAULT = (
    "Mercado Pago=Mercado Fondo - Clase A;"
    "Personal Pay=Delta Pesos - Clase X;"
    "Ualá=Ualintec Ahorro Pesos - Clase A"
)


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


_NO_PESOS = ("dolar", "dólar", "usd", "u$s", "us$")


def parse_fci(ultimo, penultimo, min_patrimonio=None, max_dias=None):
    """
    TNA del último día de cada fondo money market en pesos.
    Devuelve {"fecha", "fondos": [{"fondo", "tna", "patrimonio", "dias"}]}
    ordenado de mayor a menor TNA.
    """
    min_patrimonio = FCI_MIN_PATRIMONIO if min_patrimonio is None else min_patrimonio
    max_dias = FCI_MAX_DIAS if max_dias is None else max_dias
    prev = {}
    for p in penultimo or []:
        if isinstance(p, dict) and p.get("fondo"):
            prev[p["fondo"]] = p
    fechas = [u.get("fecha") for u in ultimo or [] if isinstance(u, dict) and u.get("fecha")]
    if not fechas:
        return None
    ultima = max(fechas)
    try:
        ultima_d = datetime.fromisoformat(ultima).date()
    except ValueError:
        return None

    fondos = []
    for u in ultimo or []:
        if not isinstance(u, dict):
            continue
        nombre = str(u.get("fondo") or "")
        if not nombre or any(k in nombre.lower() for k in _NO_PESOS):
            continue
        p = prev.get(nombre)
        try:
            v1, v0 = float(u.get("vcp") or 0), float((p or {}).get("vcp") or 0)
            d1 = datetime.fromisoformat(u["fecha"]).date()
            d0 = datetime.fromisoformat(p["fecha"]).date()
        except (TypeError, ValueError, KeyError):
            continue
        dias = (d1 - d0).days
        if v1 <= 0 or v0 <= 0 or not 1 <= dias <= 7 or (ultima_d - d1).days > max_dias:
            continue
        tna = (v1 / v0 - 1) / dias * 365 * 100
        if not 0 < tna < 200:
            continue
        fondos.append({
            "fondo": nombre,
            "tna": round(tna, 2),
            "patrimonio": float(u.get("patrimonio") or 0),
            "dias": dias,
            "fecha": u["fecha"],
        })
    fondos.sort(key=lambda f: f["tna"], reverse=True)
    return {"fecha": ultima, "fondos": fondos, "min_patrimonio": min_patrimonio}


def parse_billeteras_fci(raw=None):
    """'Mercado Pago=Mercado Fondo - Clase A;...' -> [(billetera, fondo)]."""
    raw = os.getenv("BILLETERAS_FCI", BILLETERAS_FCI_DEFAULT) if raw is None else raw
    out = []
    for parte in str(raw or "").split(";"):
        if "=" not in parte:
            continue
        b, f = parte.split("=", 1)
        if b.strip() and f.strip():
            out.append((b.strip(), f.strip()))
    return out


def parse_cuentas_remuneradas(raw=None):
    """
    'Naranja X=20:1000000;Ualá Plus=24' -> [{"nombre", "tna", "tope"}].
    El tope (monto máximo que paga esa tasa) es opcional.
    """
    raw = os.getenv("CUENTAS_REMUNERADAS", "") if raw is None else raw
    out = []
    for parte in str(raw or "").split(";"):
        if "=" not in parte:
            continue
        nombre, resto = parte.split("=", 1)
        tna_txt, _, tope_txt = resto.partition(":")
        try:
            tna = float(tna_txt.strip().replace("%", "").replace(",", "."))
        except ValueError:
            continue
        tope = None
        if tope_txt.strip():
            try:
                tope = float(tope_txt.strip().replace(".", "").replace(",", "."))
            except ValueError:
                tope = None
        if nombre.strip() and tna > 0:
            out.append({"nombre": nombre.strip(), "tna": tna, "tope": tope})
    return out


def billeteras(bench, mapping=None, cuentas=None):
    """
    Billeteras con su TNA: las de fondo money market (del caché de FCI) y las
    cuentas remuneradas cargadas a mano.
    """
    fci = (bench or {}).get("fci") or {}
    por_nombre = {f["fondo"].lower(): f for f in (fci.get("fondos") or []) + (fci.get("fondos_todos") or [])}
    out = []
    for nombre, fondo in (parse_billeteras_fci() if mapping is None else mapping):
        f = por_nombre.get(fondo.lower())
        if f:
            out.append({"nombre": nombre, "tna": f["tna"], "tipo": "fondo", "fuente": fondo, "tope": None})
    for c in parse_cuentas_remuneradas() if cuentas is None else cuentas:
        out.append({"nombre": c["nombre"], "tna": c["tna"], "tipo": "cuenta", "fuente": "a mano", "tope": c["tope"]})
    out.sort(key=lambda b: b["tna"], reverse=True)
    return out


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
    try:
        r1 = get(FCI_ULTIMO_URL, timeout=30)
        r1.raise_for_status()
        r0 = get(FCI_PENULTIMO_URL, timeout=30)
        r0.raise_for_status()
        fci = parse_fci(r1.json(), r0.json(), min_patrimonio=0)
        if fci and fci["fondos"]:
            # Se guardan los fondos grandes (para el ranking) y los de las
            # billeteras configuradas, aunque sean chicos.
            wanted = {f.lower() for _, f in parse_billeteras_fci()}
            todos = fci["fondos"]
            fci["min_patrimonio"] = FCI_MIN_PATRIMONIO
            fci["fondos"] = [f for f in todos if f["patrimonio"] >= FCI_MIN_PATRIMONIO][:20]
            fci["fondos_todos"] = [f for f in todos if f["fondo"].lower() in wanted]
            bench["fci"] = fci
    except Exception as e:
        log.warning("No se pudieron leer los fondos money market: %s", e)
    try:
        import calculadora
        r = get(BROKERS_URL, timeout=30)
        r.raise_for_status()
        brokers = calculadora.parse_brokers(r.json())
        if brokers:
            bench["brokers_caucion"] = brokers
    except Exception as e:
        log.warning("No se pudieron leer las comisiones de brokers: %s", e)
    bench["version"] = BENCH_VERSION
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
    now = now or now_utc()
    cached = load_json(cache_path, {}) or {}
    fresh = False
    try:
        age = now - datetime.fromisoformat(cached.get("fetched_at", ""))
        fresh = age < timedelta(hours=BENCH_MAX_AGE_HOURS) and cached.get("version") == BENCH_VERSION
    except Exception:
        pass

    if not fresh:
        new = fetch_benchmarks(get)
        # Si falla una de las fuentes, se conserva el último dato bueno.
        for k in ("plazo_fijo", "inflacion", "fci", "brokers_caucion"):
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
            verdict = " supera el plazo fijo promedio en esta proyección" if row["vs_pf"] > 0 else " queda por debajo del plazo fijo promedio"
        line = f"<b>{row['term']}</b>: {fmt_pct(row['rend_30d'])} en 30 días{verdict}"
        lines.append(line)
        if not short and row["real"] is not None:
            lines.append(f"     real contra inflación: {fmt_pct(row['real'], signed=True)} mensual")
    lines += ["", "Rendimientos brutos. Para estimar con tu bróker: /comparar."]
    return "\n".join(lines)


# ── /comparar ampliado: ¿conviene caucionar? ─────

def _rend_compuesto_30d(tna):
    """Rinde en 30 días de algo que capitaliza a diario (fondos, billeteras)."""
    return ((1 + tna / 100 / 365) ** 30 - 1) * 100


def opciones_30d(rates, bench, cfg=None):
    """
    Lista de opciones con su rendimiento en 30 días (%), ordenada de mayor a
    menor. La caución va neta de comisiones y derechos; el resto, como lo
    publica cada entidad.
    """
    import calculadora
    cfg = cfg or calculadora.config_costos()
    out = []
    for term, tna in (rates or {}).items():
        if tna is None:
            continue
        dias = label_days(term)
        neto = calculadora.neto_renovando(1_000_000, tna, dias, 30, cfg)
        tn = calculadora.tna_neta(tna, dias, cfg)
        nombre = f"Caución {term}" + (" renovada" if dias < 30 else "")
        out.append({"nombre": nombre, "tipo": "caucion", "tna": tn, "tna_bruta": tna,
                    "rend_30d": neto / 1_000_000 * 100, "tope": None})
    pf = (bench or {}).get("plazo_fijo") or {}
    if pf.get("tna_promedio"):
        out.append({"nombre": "Plazo fijo (promedio)", "tipo": "plazo_fijo", "tna": pf["tna_promedio"],
                    "rend_30d": pf["tna_promedio"] * 30 / 365, "tope": None})
    if pf.get("tna_max") and pf.get("entidad_max") not in (None, "manual"):
        out.append({"nombre": f"Plazo fijo {str(pf['entidad_max']).title()}", "tipo": "plazo_fijo",
                    "tna": pf["tna_max"], "rend_30d": pf["tna_max"] * 30 / 365, "tope": None})
    usados = set()
    for b in billeteras(bench):
        usados.add(str(b["fuente"]).lower())
        out.append({"nombre": b["nombre"], "tipo": "billetera", "tna": b["tna"],
                    "rend_30d": _rend_compuesto_30d(b["tna"]), "tope": b["tope"],
                    "fuente": b["fuente"]})
    fondos = [f for f in ((bench or {}).get("fci") or {}).get("fondos") or []
              if f["fondo"].lower() not in usados]
    for f in fondos[:FCI_TOP]:
        out.append({"nombre": f["fondo"], "tipo": "fondo", "tna": f["tna"],
                    "rend_30d": _rend_compuesto_30d(f["tna"]), "tope": None})
    out.sort(key=lambda o: o["rend_30d"], reverse=True)
    return out


def format_summary_net(rates, bench, cfg):
    """Versión breve del comparador para el resumen antes del cierre."""
    import calculadora
    opciones = opciones_30d(rates, bench, cfg)
    cauciones = [o for o in opciones if o["tipo"] == "caucion"]
    lines = ["<b>Proyección neta en 30 días</b> · solo plazos exactos con lectura reciente"]
    pf = next((o for o in opciones if o["nombre"] == "Plazo fijo (promedio)"), None)
    infl = (bench.get("inflacion") or {}).get("mensual")
    for o in cauciones:
        net = o["rend_30d"]
        parts = [f"{o['nombre']}: {calculadora.fmt_pct_ar(net)} neto"]
        if pf:
            parts.append(f"{fmt_pts(net - pf['rend_30d'])} vs plazo fijo promedio")
        if infl is not None and infl > -100:
            real = ((1 + net / 100) / (1 + infl / 100) - 1) * 100
            parts.append(f"{calculadora.fmt_pct_ar(real, signed=True)} real estimado")
        lines.append(" · ".join(parts))
    lines.extend([calculadora.describir_costos(cfg),
                  "Proyección a tasa constante. Confirmá la tasa disponible en tu bróker."])
    return "\n".join(lines)


_ICONO = {"caucion": "📈", "plazo_fijo": "🏦", "billetera": "📱", "fondo": "💼"}


def format_conviene(rates, bench, cfg=None, monto=None, when=None):
    """Texto de /comparar: todas las opciones en 30 días y si conviene caucionar."""
    import calculadora
    cfg = cfg or calculadora.config_costos()
    ops = opciones_30d(rates, bench, cfg)
    if not ops:
        return "Sin datos para comparar."
    titulo = "<b>¿Conviene caucionar?</b> · rinde en 30 días"
    if monto:
        titulo += f" con {calculadora.fmt_pesos(monto)}"
    lines = [titulo]
    if when:
        lines.append(f"<i>Tasas de caución {when}</i>")
    lines.append("")
    for i, o in enumerate(ops, 1):
        pesos = f" → {calculadora.fmt_pesos(monto * o['rend_30d'] / 100)}" if monto else ""
        neta = " neta" if o["tipo"] == "caucion" else ""
        tope = ""
        if o.get("tope"):
            tope = f" (hasta {calculadora.fmt_pesos(o['tope'])})"
        lines.append(f"{i}. {_ICONO.get(o['tipo'], '•')} {o['nombre']}: "
                     f"<b>{calculadora.fmt_pct_ar(o['rend_30d'])}</b> "
                     f"({calculadora.fmt_pct_ar(o['tna'])} TNA{neta}){tope}{pesos}")

    cauciones = [o for o in ops if o["tipo"] == "caucion"]
    otras = [o for o in ops if o["tipo"] != "caucion"]
    lines.append("")
    if cauciones and otras:
        mejor_c, mejor_o = cauciones[0], otras[0]
        dif = mejor_c["rend_30d"] - mejor_o["rend_30d"]
        if dif > 0:
            lines.append(f"En esta proyección, {mejor_c['nombre']} le gana a "
                         f"{mejor_o['nombre']} por {calculadora.fmt_pct_ar(dif)} en el mes.")
        else:
            lines.append(f"En esta proyección rinde más {mejor_o['nombre']}: le saca "
                         f"{calculadora.fmt_pct_ar(-dif)} en el mes a {mejor_c['nombre']}.")
    infl = ((bench or {}).get("inflacion") or {}).get("mensual")
    if infl is not None and cauciones:
        real = ((1 + cauciones[0]["rend_30d"] / 100) / (1 + infl / 100) - 1) * 100
        lines.append(f"Inflación estimada {calculadora.fmt_pct_ar(infl)} mensual: "
                     f"la caución da {calculadora.fmt_pct_ar(real, signed=True)} real.")
    notas = [calculadora.describir_costos(cfg),
             "Proyección a tasa constante; último tramo prorrateado. /comision para cambiar de bróker."]
    fci = (bench or {}).get("fci") or {}
    if fci.get("fecha"):
        f = fci["fecha"]
        notas.append(f"Fondos y billeteras: rinde del último día publicado ({f[8:10]}/{f[5:7]}), anualizado.")
    if any(o.get("tope") for o in ops):
        notas.append("Las cuentas con tope pagan esa tasa solo hasta ese monto.")
    lines += ["", "<i>" + " ".join(notas) + "</i>"]
    return "\n".join(lines)
