# -*- coding: utf-8 -*-
"""
Cotizaciones del dólar y aviso de saltos.

Fuente: DolarApi (https://dolarapi.com/v1/dolares), pública y gratuita, sin
clave. Devuelve oficial, blue, bolsa (MEP), contado con liquidación,
mayorista, cripto y tarjeta, con compra, venta y hora de actualización.

El aviso de saltos está apagado por defecto (DOLAR_AVISOS=1 lo prende). Avisa
cuando el precio de venta de un dólar se movió DOLAR_SALTO_PCT % o más contra
la referencia: el último valor del día hábil anterior. Después de avisar, la
referencia pasa a ser el valor avisado, así un mismo salto no se repite en
cada corrida; si sigue moviéndose otro DOLAR_SALTO_PCT %, vuelve a avisar.
Sólo se revisa cuando el bot corre (en el horario del cron).
"""

import logging
import os
from datetime import datetime

import requests

from comun import to_ar

log = logging.getLogger("caucion")

DOLAR_URL = os.getenv("DOLAR_URL", "https://dolarapi.com/v1/dolares")
DOLAR_ENABLED = os.getenv("DOLAR_ENABLED", "1") == "1"
DOLAR_AVISOS = os.getenv("DOLAR_AVISOS", "0") == "1"


def _env_float(name, default):
    raw = os.getenv(name, "").strip()
    try:
        return float(raw.replace(",", ".")) if raw else default
    except ValueError:
        return default


DOLAR_SALTO_PCT = _env_float("DOLAR_SALTO_PCT", 2.0)
DOLAR_CASAS = [c.strip() for c in os.getenv("DOLAR_CASAS", "oficial,bolsa,contadoconliqui,blue").split(",") if c.strip()]

NOMBRES = {
    "oficial": "Oficial",
    "bolsa": "MEP",
    "contadoconliqui": "CCL",
    "blue": "Blue",
    "mayorista": "Mayorista",
    "cripto": "Cripto",
    "tarjeta": "Tarjeta",
}
ORDEN = ["oficial", "bolsa", "contadoconliqui", "blue", "mayorista", "cripto", "tarjeta"]


def parse_dolares(data):
    """[{casa, compra, venta, fechaActualizacion}] -> {casa: {compra, venta, fecha}}."""
    out = {}
    for d in data or []:
        if not isinstance(d, dict) or str(d.get("moneda", "USD")).upper() != "USD":
            continue
        casa = str(d.get("casa") or "").strip().lower()
        try:
            venta = float(d.get("venta"))
        except (TypeError, ValueError):
            continue
        if not casa or venta <= 0:
            continue
        try:
            compra = float(d.get("compra")) if d.get("compra") is not None else None
        except (TypeError, ValueError):
            compra = None
        out[casa] = {"compra": compra, "venta": venta, "fecha": d.get("fechaActualizacion")}
    return out


def fetch_dolares(get=None):
    get = get or requests.get
    try:
        r = get(DOLAR_URL, timeout=15)
        r.raise_for_status()
        return parse_dolares(r.json())
    except Exception as e:
        log.warning("No se pudo leer el dólar: %s", e)
        return {}


def _fmt(x):
    if x is None:
        return "—"
    return "$" + f"{x:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".").rstrip("0").rstrip(",")


def _hora(iso):
    try:
        return to_ar(datetime.fromisoformat(str(iso).replace("Z", "+00:00"))).strftime("%d/%m %H:%M")
    except (TypeError, ValueError):
        return None


def format_dolar(quotes, state=None, umbral=None):
    if not quotes:
        return "No pude leer el dólar ahora. Probá en un rato."
    lines = ["<b>Dólar</b> (compra / venta)"]
    oficial = (quotes.get("oficial") or {}).get("venta")
    ref = ((state or {}).get("dolar") or {}).get("cierre") or {}
    for casa in ORDEN + sorted(set(quotes) - set(ORDEN)):
        q = quotes.get(casa)
        if not q:
            continue
        extra = []
        if casa != "oficial" and oficial and casa not in ("mayorista", "tarjeta"):
            extra.append(f"brecha {((q['venta'] / oficial - 1) * 100):+.1f}%".replace(".", ","))
        if ref.get(casa):
            extra.append(f"hoy {((q['venta'] / ref[casa] - 1) * 100):+.1f}%".replace(".", ","))
        tail = f"  <i>({', '.join(extra)})</i>" if extra else ""
        lines.append(f"<b>{NOMBRES.get(casa, casa.title())}:</b> {_fmt(q['compra'])} / {_fmt(q['venta'])}{tail}")
    horas = [h for h in (_hora(q.get("fecha")) for q in quotes.values()) if h]
    if horas:
        lines.append(f"<i>Actualizado {max(horas)} · DolarApi</i>")
    umbral = DOLAR_SALTO_PCT if umbral is None else umbral
    if DOLAR_AVISOS:
        lines.append(f"Aviso de saltos: prendido, desde {str(umbral).replace('.', ',')}%.")
    else:
        lines.append("Aviso de saltos: apagado (variable DOLAR_AVISOS=1 para prenderlo).")
    return "\n".join(lines)


def umbral_actual(state):
    v = ((state or {}).get("dolar") or {}).get("salto_pct")
    return float(v) if v else DOLAR_SALTO_PCT


def apply_salto(args, state):
    """/dolar salto 1,5 -> cambia el umbral. Devuelve (cambió, error)."""
    if len(args) < 2 or args[0].lower() not in ("salto", "umbral", "aviso"):
        return False, None
    if args[1].lower() in ("reset", "default"):
        (state.setdefault("dolar", {})).pop("salto_pct", None)
        return True, None
    try:
        v = float(args[1].replace("%", "").replace(",", "."))
    except ValueError:
        return False, "No entendí el valor. Ejemplo: /dolar salto 1,5"
    if not 0.1 <= v <= 50:
        return False, "El salto tiene que estar entre 0,1% y 50%."
    state.setdefault("dolar", {})["salto_pct"] = v
    return True, None


def check_saltos(quotes, state, today, umbral=None, casas=None):
    """
    Compara cada cotización con su referencia. Devuelve (eventos, nuevo
    estado del dólar). Un evento: {casa, nombre, venta, ref, cambio_pct}.
    `today` es la fecha AR (YYYY-MM-DD).
    """
    umbral = umbral_actual(state) if umbral is None else umbral
    casas = DOLAR_CASAS if casas is None else casas
    st = dict((state or {}).get("dolar") or {})
    ultimo = dict(st.get("ultimo") or {})
    if st.get("ref_fecha") != today:
        # Día nuevo: la referencia es el último valor visto antes de hoy.
        st["ref"] = dict(ultimo)
        st["cierre"] = dict(ultimo)
        st["ref_fecha"] = today
    ref = dict(st.get("ref") or {})
    eventos = []
    for casa in casas:
        q = quotes.get(casa)
        if not q:
            continue
        venta = q["venta"]
        base = ref.get(casa)
        if not base:
            ref[casa] = venta
            st.setdefault("cierre", {}).setdefault(casa, venta)
            continue
        cambio = (venta / base - 1) * 100
        if abs(cambio) >= umbral:
            eventos.append({"casa": casa, "nombre": NOMBRES.get(casa, casa.title()),
                            "venta": venta, "ref": base, "cambio_pct": cambio})
            ref[casa] = venta
    for casa, q in quotes.items():
        ultimo[casa] = q["venta"]
    st.update({"ref": ref, "ultimo": ultimo})
    return eventos, st


def format_saltos(eventos, umbral):
    lines = ["<b>💵 Salto del dólar</b>"]
    for e in eventos:
        flecha = "⬆️" if e["cambio_pct"] > 0 else "⬇️"
        pct = f"{e['cambio_pct']:+.2f}%".replace(".", ",")
        lines.append(f"{flecha} <b>{e['nombre']}</b>: {_fmt(e['venta'])} ({pct} desde {_fmt(e['ref'])})")
    lines.append(f"<i>Aviso desde {str(umbral).replace('.', ',')}% · /dolar para ver todos · "
                 f"/dolar salto N para cambiarlo</i>")
    return "\n".join(lines)
