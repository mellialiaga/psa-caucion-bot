# -*- coding: utf-8 -*-
"""
Umbrales que se ajustan solos y aprenden de tus respuestas.

1) Umbral adaptativo
   Para cada plazo mira las lecturas de los últimos ADAPT_WINDOW_DAYS días en
   la misma franja horaria (hora AR ± ADAPT_HOUR_SPAN), sin contar el día de
   hoy. Con eso calcula lo "normal" (promedio y desvío) y avisa cuando la tasa
   se aleja más de k desvíos. k es la sensibilidad de cada plazo: arranca en
   ADAPT_K y cambia con tus respuestas.

   Un plazo con umbral fijo (ALERT_ABOVE / ALERT_BELOW o /umbral) usa el fijo
   y no el adaptativo.

2) Aprender de tus respuestas
   Cada alerta trae dos botones: "Me sirvió" y "Fue ruido".
   - Fue ruido: sube k (avisa menos) en FEEDBACK_NOISE_STEP.
   - Me sirvió: baja k (avisa un poco más) en FEEDBACK_USEFUL_STEP.
   k queda entre ADAPT_K_MIN y ADAPT_K_MAX. Cada alerta cuenta una sola vez.
"""

import math
import os
import uuid
from datetime import timedelta

from comun import fmt_pct, now_ar, to_ar

ADAPT_WINDOW_DAYS = int(os.getenv("ADAPT_WINDOW_DAYS", "28"))
ADAPT_HOUR_SPAN = int(os.getenv("ADAPT_HOUR_SPAN", "1"))
ADAPT_MIN_POINTS = int(os.getenv("ADAPT_MIN_POINTS", "15"))
ADAPT_MIN_STD = float(os.getenv("ADAPT_MIN_STD", "0.25"))
ADAPT_K = float(os.getenv("ADAPT_K", "2.0"))
ADAPT_K_MIN = float(os.getenv("ADAPT_K_MIN", "1.25"))
ADAPT_K_MAX = float(os.getenv("ADAPT_K_MAX", "4.0"))
ADAPT_DIRECTIONS = {
    d.strip() for d in os.getenv("ADAPT_DIRECTIONS", "sube,baja").split(",") if d.strip()
}
FEEDBACK_NOISE_STEP = float(os.getenv("FEEDBACK_NOISE_STEP", "0.25"))
FEEDBACK_USEFUL_STEP = float(os.getenv("FEEDBACK_USEFUL_STEP", "0.1"))
ALERT_LOG_MAX = 60


# ──────────────────────────────────────────────
# Lo "normal" por plazo y horario
# ──────────────────────────────────────────────

def normal_stats(rows, term, now_local, window_days=None, hour_span=None):
    window_days = window_days or ADAPT_WINDOW_DAYS
    hour_span = ADAPT_HOUR_SPAN if hour_span is None else hour_span
    today = now_local.date()
    start = today - timedelta(days=window_days)
    vals = []
    for r in rows:
        if r["term"] != term:
            continue
        loc = to_ar(r["ts"])
        d = loc.date()
        if d >= today or d < start:
            continue
        if abs(loc.hour - now_local.hour) > hour_span:
            continue
        vals.append(r["tna"])
    n = len(vals)
    if n < ADAPT_MIN_POINTS:
        return {"n": n}
    mean = sum(vals) / n
    var = sum((v - mean) ** 2 for v in vals) / (n - 1) if n > 1 else 0.0
    std = max(math.sqrt(var), ADAPT_MIN_STD)
    return {"n": n, "mean": round(mean, 4), "std": round(std, 4)}


def get_k(state, term):
    return float((state.get("sensitivity") or {}).get(term, ADAPT_K))


def bands(stats, k):
    if "mean" not in stats:
        return None
    return {
        "mean": round(stats["mean"], 2),
        "low": round(stats["mean"] - k * stats["std"], 2),
        "high": round(stats["mean"] + k * stats["std"], 2),
        "k": round(k, 2),
        "n": stats["n"],
    }


def check_adaptive(rates, rows, terms, state, now_local, directions=None):
    """
    Devuelve (eventos, estado_adaptativo_nuevo, bandas_por_plazo).
    Una vez que avisa en una dirección, no repite hasta que la tasa vuelve
    a estar a menos de (k - 1) desvíos del promedio.
    """
    directions = ADAPT_DIRECTIONS if directions is None else directions
    st_all = {k: dict(v) for k, v in (state.get("adaptive_alerts") or {}).items()}
    events, all_bands = [], {}

    for term in terms:
        k = get_k(state, term)
        stats = normal_stats(rows, term, now_local)
        b = bands(stats, k)
        all_bands[term] = b or {"n": stats.get("n", 0), "k": round(k, 2)}
        tna = rates.get(term)
        if b is None or tna is None:
            continue
        z = (tna - stats["mean"]) / stats["std"]
        st = st_all.setdefault(term, {"sube_armed": True, "baja_armed": True})

        for kind in ("sube", "baja"):
            armed_key = f"{kind}_armed"
            out = z >= k if kind == "sube" else z <= -k
            back = z < k - 1 if kind == "sube" else z > -(k - 1)
            if st.get(armed_key, True) and out and kind in directions:
                events.append({
                    "term": term, "kind": kind, "tna": tna, "mode": "adaptativo",
                    "mean": b["mean"], "low": b["low"], "high": b["high"],
                    "k": b["k"], "z": round(z, 2), "hour": now_local.hour,
                })
                st[armed_key] = False
            elif not st.get(armed_key, True) and back:
                st[armed_key] = True

    return events, st_all, all_bands


# ──────────────────────────────────────────────
# Mensajes y botones
# ──────────────────────────────────────────────

def new_alert_id():
    return uuid.uuid4().hex[:8]


def feedback_keyboard(alert_id):
    return {
        "inline_keyboard": [[
            {"text": "👍 Me sirvió", "callback_data": f"fb:{alert_id}:up"},
            {"text": "🔕 Fue ruido", "callback_data": f"fb:{alert_id}:down"},
        ]]
    }


def done_keyboard(label):
    return {"inline_keyboard": [[{"text": label, "callback_data": "fb:done"}]]}


def format_adaptive_alert(events, capital=None):
    hora = now_ar().strftime("%H:%M")
    lines = ["<b>PSA Caucion Bot · Tasa fuera de lo normal</b>", f"Hora: {hora} hs AR", ""]
    for e in events:
        icon, word = ("📈", "por encima") if e["kind"] == "sube" else ("📉", "por debajo")
        lines.append(f"{icon} <b>{e['term']}</b> está en {fmt_pct(e['tna'])} TNA, {word} de lo normal para las {e['hour']} hs")
        lines.append(f"     normal: {fmt_pct(e['low'])} – {fmt_pct(e['high'])} (promedio {fmt_pct(e['mean'])})")
    if capital:
        one = next((e for e in events if e["term"] == "1D"), None)
        if one:
            renta = capital * one["tna"] / 100 / 365
            lines += ["", f"Renta diaria est. a 1D: ${renta:,.0f}"]
    lines += ["", "¿Te sirvió este aviso? Tu respuesta ajusta cuánto aviso."]
    return "\n".join(lines)


# ──────────────────────────────────────────────
# Registro de alertas y feedback
# ──────────────────────────────────────────────

def log_alert(state, alert_id, events, ts_iso):
    log = list(state.get("alerts_log") or [])
    log.append({
        "id": alert_id,
        "ts": ts_iso,
        "terms": sorted({e["term"] for e in events}),
        "mode": events[0].get("mode", "fijo") if events else "fijo",
        "feedback": None,
    })
    state["alerts_log"] = log[-ALERT_LOG_MAX:]


def apply_feedback(state, alert_id, value, terms_fixed=()):
    """
    value: "up" (me sirvió) o "down" (fue ruido). alert_id None = última alerta.
    Devuelve el texto de confirmación.
    """
    log = state.get("alerts_log") or []
    entry = None
    if alert_id:
        entry = next((a for a in log if a["id"] == alert_id), None)
    elif log:
        entry = log[-1]
    if entry is None:
        return "No encontré ese aviso. Puede que sea muy viejo."
    if entry.get("feedback"):
        prev = "te sirvió" if entry["feedback"] == "up" else "fue ruido"
        return f"Ese aviso ya estaba marcado como que {prev}."

    entry["feedback"] = value
    sens = state.setdefault("sensitivity", {})
    stats = state.setdefault("feedback_stats", {})
    parts = []
    for term in entry.get("terms", []):
        s = stats.setdefault(term, {"up": 0, "down": 0})
        s[value] += 1
        k = float(sens.get(term, ADAPT_K))
        if value == "down":
            k = min(ADAPT_K_MAX, k + FEEDBACK_NOISE_STEP)
        else:
            k = max(ADAPT_K_MIN, k - FEEDBACK_USEFUL_STEP)
        sens[term] = round(k, 2)
        note = f"{term}: aviso cuando se aleja {k:.2f} desvíos de lo normal"
        if term in terms_fixed:
            note += " (hoy usa umbral fijo; cambialo con /umbral)"
        parts.append(note)

    head = "Anotado: fue ruido, voy a avisar menos." if value == "down" else "Anotado: te sirvió, sigo atento."
    return head + "\n" + "\n".join(parts)


def describe_sensitivity(state, terms, fixed_terms=()):
    lines = ["<b>Sensibilidad de los avisos</b>",
             "Aviso cuando la tasa se aleja de lo normal más de:"]
    stats = state.get("feedback_stats") or {}
    for t in terms:
        k = get_k(state, t)
        s = stats.get(t, {})
        extra = f" · 👍 {s.get('up', 0)} / 🔕 {s.get('down', 0)}" if s else ""
        fixed = " (usa umbral fijo)" if t in fixed_terms else ""
        lines.append(f"{t}: {k:.2f} desvíos{extra}{fixed}")
    lines += ["", "Más desvíos = menos avisos. Se ajusta con los botones de cada aviso,",
              "o con /ruido y /sirvio sobre el último. /sensibilidad reset vuelve al inicio."]
    return "\n".join(lines)
