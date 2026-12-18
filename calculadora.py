# -*- coding: utf-8 -*-
"""
Calculadora de ganancia neta de una caución colocadora.

Costos que se descuentan (todos configurables):
- Comisión del broker: % anual sobre el monto futuro, proporcional a los días
  (CAUCION_COMISION_ANUAL, por defecto 1 %; con /comision se cambia o se toma
  la de un broker de la lista de ArgentinaDatos).
- Derecho de mercado BYMA: 0,045 % proporcional al plazo hasta 90 días
  (CAUCION_DERECHO_MERCADO).
- Administración de garantías BYMA: 0,045 % proporcional al plazo hasta 90
  días (CAUCION_GARANTIAS).
- IVA sobre todo lo anterior (CAUCION_IVA, 21 %).

Fuente de los derechos de BYMA: tabla "Derechos de mercado sobre operaciones"
(abril 2026), referencia 06: proporcional al plazo hasta 90 días, sobre el
mayor valor (el monto futuro). No incluye impuestos sobre la ganancia.
"""

import os
import re

from comun import label_days


def _env_float(name, default):
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw.replace("%", "").replace(",", "."))
    except ValueError:
        return default


COMISION_ANUAL = _env_float("CAUCION_COMISION_ANUAL", 1.0)
DERECHO_MERCADO = _env_float("CAUCION_DERECHO_MERCADO", 0.045)
GARANTIAS = _env_float("CAUCION_GARANTIAS", 0.045)
IVA = _env_float("CAUCION_IVA", 21.0)
PRORRATEO_BYMA_DIAS = 90


# ── Montos ───────────────────────────────────────

_MULT = {"k": 1e3, "mil": 1e3, "m": 1e6, "mm": 1e6, "millon": 1e6, "millones": 1e6, "palo": 1e6, "palos": 1e6}


def parse_monto(texto):
    """
    '50.000.000', '50000000', '$ 1.500.000,50', '50M', '1,5 millones', '300k'
    -> float. Devuelve None si no se entiende o no es positivo.
    """
    if texto is None:
        return None
    t = str(texto).strip().lower().replace("$", "").replace(" ", "")
    t = t.replace("ó", "o")
    m = re.fullmatch(r"([0-9][0-9.,]*)([a-z]*)", t)
    if not m:
        return None
    num, suf = m.group(1), m.group(2)
    if suf and suf not in _MULT:
        return None
    mult = _MULT.get(suf, 1)
    if "," in num and "." in num:
        # Formato argentino: punto de miles y coma decimal.
        num = num.replace(".", "").replace(",", ".")
    elif "," in num:
        partes = num.split(",")
        num = num.replace(",", ".") if len(partes) == 2 and len(partes[1]) != 3 else num.replace(",", "")
    elif num.count(".") > 1 or (num.count(".") == 1 and len(num.split(".")[1]) == 3 and mult == 1):
        num = num.replace(".", "")
    try:
        v = float(num) * mult
    except ValueError:
        return None
    return v if v > 0 else None


def fmt_pesos(x, decimales=0):
    """1234567.8 -> '$1.234.568' (formato argentino)."""
    if x is None:
        return "—"
    s = f"{abs(x):,.{decimales}f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"-${s}" if x < 0 else f"${s}"


def fmt_pct_ar(x, signed=False):
    if x is None:
        return "—"
    s = f"{x:+.2f}" if signed else f"{x:.2f}"
    return s.replace(".", ",") + "%"


# ── Configuración de costos ──────────────────────

def config_costos(state=None, brokers=None, chat_id=None):
    """
    Costos vigentes. /comision guarda en el estado un número (% anual) o el
    nombre de un broker de la lista de ArgentinaDatos.
    """
    cfg = {
        "comision_anual": COMISION_ANUAL,
        "derecho_mercado": DERECHO_MERCADO,
        "garantias": GARANTIAS,
        "iva": IVA,
        "iva_comision": True,
        "origen": "variable CAUCION_COMISION_ANUAL" if os.getenv("CAUCION_COMISION_ANUAL") else "valor por defecto",
    }
    state = state or {}
    elegido = ((state.get("comisiones_por_chat") or {}).get(str(chat_id))
               or state.get("comision") or {})
    broker = elegido.get("broker") or os.getenv("CAUCION_BROKER", "").strip().lower() or None
    if elegido.get("anual") is not None:
        cfg["comision_anual"] = float(elegido["anual"])
        cfg["origen"] = "la que elegiste con /comision"
    elif _norm(broker) in {"bull", "bullmarket", "bullmarketbrokers"}:
        cfg.update(comision_anual=1.0, derecho_mercado=0.045, garantias=0.0,
                   iva=21.0, iva_comision=True, broker="Bull Market",
                   origen="Bull Market, referencia colocadora")
    elif broker:
        fila = buscar_broker(brokers, broker)
        if fila:
            cfg["comision_anual"] = fila["anual"]
            cfg["iva_comision"] = fila["iva_adicional"]
            cfg["origen"] = f"{fila['nombre']} (ArgentinaDatos)"
            cfg["broker"] = fila["nombre"]
    return cfg


def parse_brokers(data):
    """
    Filas de caución colocadora en pesos de /v1/finanzas/brokers/comisiones.
    Devuelve [{"slug", "nombre", "plan", "anual" (%), "iva_adicional", "tope"}].
    """
    filas = (data or {}).get("comisiones") if isinstance(data, dict) else data
    out = []
    for c in filas or []:
        if not isinstance(c, dict):
            continue
        if c.get("producto") != "cauciones" or c.get("moneda") != "ARS":
            continue
        if c.get("operacion") not in ("colocadora", "ambas"):
            continue
        anual = c.get("tasaAnualEquivalente")
        if anual is None:
            continue
        try:
            anual = float(anual) * 100
        except (TypeError, ValueError):
            continue
        out.append({
            "slug": str(c.get("entidad") or "").lower(),
            "nombre": c.get("nombreComercial") or c.get("entidad"),
            "plan": c.get("plan"),
            "anual": round(anual, 4),
            "iva_adicional": bool(c.get("ivaAdicional")),
            "tope": bool(c.get("tasaEsTope")),
        })
    return out


def _norm(s):
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


def buscar_broker(brokers, nombre):
    """Primera fila cuyo slug o nombre coincide (sin mayúsculas ni espacios)."""
    n = _norm(nombre)
    if not n:
        return None
    for b in brokers or []:
        if n in (_norm(b.get("slug")), _norm(b.get("nombre"))):
            return b
    for b in brokers or []:
        if n in _norm(b.get("nombre")) or n in _norm(b.get("slug")):
            return b
    return None


# ── Cálculo ──────────────────────────────────────

def ganancia(monto, tna, dias, cfg=None):
    """
    Ganancia de una caución colocadora de `monto` a `dias` días con `tna` (%).
    Devuelve bruto, costos, neto y TNA neta.
    """
    cfg = cfg or config_costos()
    if monto is None or tna is None or not dias:
        return None
    interes = monto * tna / 100 * dias / 365
    futuro = monto + interes
    comision = futuro * cfg["comision_anual"] / 100 * dias / 365
    prorrata = min(dias, PRORRATEO_BYMA_DIAS) / PRORRATEO_BYMA_DIAS
    byma = futuro * (cfg["derecho_mercado"] + cfg["garantias"]) / 100 * prorrata
    base_iva = byma + (comision if cfg.get("iva_comision", True) else 0)
    iva = base_iva * cfg["iva"] / 100
    costos = comision + byma + iva
    neto = interes - costos
    return {
        "monto": monto,
        "dias": dias,
        "tna": tna,
        "bruto": interes,
        "comision": comision,
        "byma": byma,
        "iva": iva,
        "costos": costos,
        "neto": neto,
        "tna_neta": neto / monto * 365 / dias * 100,
    }


def neto_renovando(monto, tna, dias, horizonte=30, cfg=None):
    """Ganancia neta acumulada en `horizonte` días renovando capital e intereses."""
    if monto is None or tna is None or not dias:
        return None
    capital = monto
    hecho = 0
    while hecho + dias <= horizonte:
        g = ganancia(capital, tna, dias, cfg)
        capital += g["neto"]
        hecho += dias
    resto = horizonte - hecho
    if resto > 0:
        # Último tramo proporcional, para comparar a 30 días exactos.
        g = ganancia(capital, tna, dias, cfg)
        capital += g["neto"] * resto / dias
    return capital - monto


def tna_neta(tna, dias, cfg=None):
    """TNA después de costos (no depende del monto)."""
    g = ganancia(1_000_000, tna, dias, cfg)
    return g["tna_neta"] if g else None


def monto_de_usuario(state, chat_id, users=None):
    """El monto guardado con /monto o, si no hay, el capital de USERS_JSON."""
    m = ((state or {}).get("montos") or {}).get(str(chat_id))
    if m:
        return float(m)
    for u in users or []:
        if str(u.get("chat_id")) == str(chat_id) and u.get("capital"):
            try:
                return float(u["capital"])
            except (TypeError, ValueError):
                return None
    return None


def describir_costos(cfg):
    iva = f" + IVA {cfg['iva']:g}%".replace(".", ",")
    com = fmt_pct_ar(cfg["comision_anual"])
    byma = f"{cfg['derecho_mercado'] + cfg['garantias']:g}%".replace(".", ",")
    return (f"Costos: comisión {com} anual ({cfg['origen']}), derechos BYMA {byma} "
            f"cada 90 días{iva}. Sin impuesto a las ganancias.")


def format_calculo(monto, rates, cfg, terms=None, cuando=None, comparables=None):
    """
    Texto de /calcular. `rates` {plazo: TNA}; `cuando` texto con la hora del
    dato; `comparables` lista [(nombre, tna, rinde_30d_pct)] para mostrar en
    30 días.
    """
    terms = terms or list(rates.keys())
    titulo = f"<b>Calculadora · {fmt_pesos(monto)}</b>"
    lines = [titulo]
    if cuando:
        lines.append(f"<i>Tasas BYMA {cuando}</i>")
    lines.append("")
    alguno = False
    for t in terms:
        tna = rates.get(t)
        if tna is None:
            lines.append(f"<b>{t}</b>: sin tasa")
            continue
        alguno = True
        dias = label_days(t)
        g = ganancia(monto, tna, dias, cfg)
        lines.append(f"<b>{t}</b> {fmt_pct_ar(tna)} TNA → ganás <b>{fmt_pesos(g['neto'])}</b> neto en {dias} "
                     f"{'día' if dias == 1 else 'días'}")
        lines.append(f"     bruto {fmt_pesos(g['bruto'])} − costos {fmt_pesos(g['costos'])} · "
                     f"TNA neta {fmt_pct_ar(g['tna_neta'])}")
        if dias < 30:
            lines.append(f"     renovando 30 días: {fmt_pesos(neto_renovando(monto, tna, dias, 30, cfg))}")
    if not alguno:
        return "Todavía no tengo tasas de caución para calcular."
    if comparables:
        lines += ["", "<b>Lo mismo en 30 días en otras opciones</b>"]
        for nombre, tna, rend in comparables:
            if tna is None or rend is None:
                continue
            lines.append(f"{nombre} ({fmt_pct_ar(tna)} TNA): {fmt_pesos(monto * rend / 100)}")
    lines += ["", describir_costos(cfg)]
    return "\n".join(lines)
