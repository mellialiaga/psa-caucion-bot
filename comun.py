# -*- coding: utf-8 -*-
"""Utilidades compartidas: hora de Argentina, JSON, Telegram y formato."""

import json
import logging
import os
from datetime import datetime, timedelta, timezone

import requests

log = logging.getLogger("caucion")

AR_TZ = timezone(timedelta(hours=-3))

# Con DRY_RUN=1 los mensajes se imprimen en el log en vez de mandarse a Telegram.
DRY_RUN = os.getenv("DRY_RUN", "0") == "1"


# Reloj único (PSA-08). Toda la lógica pide la hora acá; la simulación y las
# pruebas fijan un momento con fijar_reloj() y ningún módulo mezcla el reloj
# real con el ficticio.
_reloj = None


def fijar_reloj(momento=None):
    """Fija la hora que ven todos los módulos (None vuelve al reloj real)."""
    global _reloj
    if momento is not None and momento.tzinfo is None:
        raise ValueError("fijar_reloj necesita una hora con zona")
    _reloj = momento


def now_utc():
    return _reloj.astimezone(timezone.utc) if _reloj is not None else datetime.now(timezone.utc)


def now_ar():
    return now_utc().astimezone(AR_TZ)


def now_utc_iso():
    return now_utc().replace(microsecond=0).isoformat()


def to_ar(ts):
    """Convierte un datetime (con zona) a hora de Argentina."""
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(AR_TZ)


def ensure_dir(path):
    os.makedirs(path, exist_ok=True)


def write_json(path, obj):
    d = os.path.dirname(path)
    if d:
        ensure_dir(d)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def load_json(path, default=None):
    if not os.path.exists(path):
        return default
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def fmt_pct(x, signed=False):
    if x is None:
        return "—"
    return f"{x:+.2f}%" if signed else f"{x:.2f}%"


def fmt_pts(x):
    if x is None:
        return "—"
    return f"{x:+.2f} pts"


def term_label(days):
    return f"{int(days)}D"


def label_days(label):
    return int(str(label).upper().rstrip("D"))


def send_telegram(token, chat_id, text, reply_markup=None):
    if DRY_RUN:
        extra = f"\n[botones: {reply_markup}]" if reply_markup else ""
        log.info("[DRY_RUN] Telegram -> %s:\n%s%s", chat_id, text, extra)
        return True
    payload = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if reply_markup:
        payload["reply_markup"] = reply_markup
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json=payload,
            timeout=15,
        )
        if r.status_code != 200:
            log.warning("Telegram error %s: %s", r.status_code, r.text[:200])
        return r.status_code == 200
    except Exception as e:
        log.warning("Telegram exception: %s", type(e).__name__)
        return False


def telegram_call(token, method, payload):
    """Llamada genérica a la API de Telegram; los errores sólo se registran."""
    if DRY_RUN:
        log.info("[DRY_RUN] Telegram %s: %s", method, payload)
        return True
    try:
        r = requests.post(f"https://api.telegram.org/bot{token}/{method}", json=payload, timeout=15)
        if r.status_code != 200:
            log.info("Telegram %s %s: %s", method, r.status_code, r.text[:200])
        return r.status_code == 200
    except Exception as e:
        log.info("Telegram %s exception: %s", method, type(e).__name__)
        return False
