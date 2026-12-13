# -*- coding: utf-8 -*-
"""
Alertas por umbral.

Cada plazo (1D, 7D, 30D) puede tener un umbral "sube" (avisa cuando la tasa
llega o pasa ese valor) y uno "baja" (avisa cuando cae a ese valor o menos).
Para no repetir el aviso a cada lectura, una vez que avisó el umbral queda
"desarmado" hasta que la tasa vuelve a cruzarlo con un margen (histéresis).

Los umbrales por defecto vienen de variables de entorno y se pueden cambiar
desde Telegram con /umbral (se guardan en state.json).
"""

from comun import fmt_pct, now_ar


def parse_threshold_env(raw):
    """'1D=28, 7D=28,30D=29.5' -> {'1D': 28.0, '7D': 28.0, '30D': 29.5}"""
    out = {}
    for part in (raw or "").replace(";", ",").split(","):
        part = part.strip()
        if not part or "=" not in part:
            continue
        k, v = part.split("=", 1)
        k = k.strip().upper()
        if not k.endswith("D"):
            k = k + "D"
        try:
            out[k] = float(v.strip().replace("%", "").replace(",", "."))
        except ValueError:
            continue
    return out


def effective_thresholds(defaults_above, defaults_below, state):
    """
    Combina los valores por defecto con los cambios hechos por /umbral.
    state["threshold_overrides"] = {"1D": {"sube": 30, "baja": None}, ...}
    Un valor None en el override significa "apagado".
    """
    above = dict(defaults_above)
    below = dict(defaults_below)
    for term, ov in (state.get("threshold_overrides") or {}).items():
        if "sube" in ov:
            if ov["sube"] is None:
                above.pop(term, None)
            else:
                above[term] = float(ov["sube"])
        if "baja" in ov:
            if ov["baja"] is None:
                below.pop(term, None)
            else:
                below[term] = float(ov["baja"])
    return above, below


def check_thresholds(rates, above, below, alert_state, hysteresis=0.5):
    """
    rates: {"1D": 27.1, "7D": 28.0, "30D": None}
    alert_state: {"1D": {"sube_thr": 28, "sube_armed": True, ...}, ...}
    Devuelve (eventos, nuevo_alert_state). Cada evento es un dict con
    term, kind ("sube"|"baja"), threshold y tna.
    """
    events = []
    new_state = {k: dict(v) for k, v in (alert_state or {}).items()}

    for kind, table in (("sube", above), ("baja", below)):
        for term, thr in table.items():
            tna = rates.get(term)
            st = new_state.setdefault(term, {})
            key_thr, key_armed = f"{kind}_thr", f"{kind}_armed"

            # Si cambió el umbral, se vuelve a armar desde cero.
            if st.get(key_thr) != thr:
                st[key_thr] = thr
                st[key_armed] = True

            if tna is None:
                continue

            if kind == "sube":
                crossed = tna >= thr
                rearm = tna < thr - hysteresis
            else:
                crossed = tna <= thr
                rearm = tna > thr + hysteresis

            if st.get(key_armed, True) and crossed:
                events.append({"term": term, "kind": kind, "threshold": thr, "tna": tna})
                st[key_armed] = False
            elif not st.get(key_armed, True) and rearm:
                st[key_armed] = True

        # Limpia el estado de umbrales que ya no existen para este tipo.
        for term, st in new_state.items():
            if term not in table:
                st.pop(f"{kind}_thr", None)
                st.pop(f"{kind}_armed", None)

    return events, new_state


def format_threshold_alert(events, capital=None):
    hora = now_ar().strftime("%H:%M")
    lines = ["<b>PSA Caucion Bot · Alerta de tasa</b>", f"Hora: {hora} hs AR", ""]
    for e in events:
        if e["kind"] == "sube":
            lines.append(
                f"📈 <b>{e['term']}</b> llegó a {fmt_pct(e['tna'])} TNA "
                f"(tu umbral: {fmt_pct(e['threshold'])} o más)"
            )
        else:
            lines.append(
                f"📉 <b>{e['term']}</b> bajó a {fmt_pct(e['tna'])} TNA "
                f"(tu umbral: {fmt_pct(e['threshold'])} o menos)"
            )
    if capital:
        one = next((e for e in events if e["term"] == "1D"), None)
        if one:
            renta = capital * one["tna"] / 100 / 365
            lines += ["", f"Renta diaria est. a 1D: ${renta:,.0f}"]
    lines += ["", "Cambialo con /umbral"]
    return "\n".join(lines)


def muted_terms(state):
    return {t for t, ov in (state.get("threshold_overrides") or {}).items() if ov.get("off")}


def describe_thresholds(above, below, terms, muted=(), adaptive=True):
    lines = ["<b>Umbrales de alerta</b>"]
    for t in terms:
        a = above.get(t)
        b = below.get(t)
        parts = []
        if a is not None:
            parts.append(f"sube a {fmt_pct(a)}")
        if b is not None:
            parts.append(f"baja a {fmt_pct(b)}")
        if t in muted:
            desc = "apagado"
        elif parts:
            desc = "fijo, " + " · ".join(parts)
        else:
            desc = "adaptativo (avisa si sale de lo normal)" if adaptive else "sin umbral"
        lines.append(f"{t}: {desc}")
    lines += [
        "",
        "Para cambiar:",
        "/umbral 1D 30  (umbral fijo: avisa si 1D llega a 30%)",
        "/umbral 7D baja 25  (umbral fijo: avisa si 7D cae a 25%)",
        "/umbral 30D auto  (vuelve al adaptativo)",
        "/umbral 30D off  (apaga los avisos de 30D)",
        "/umbral reset  (todos vuelven a los valores de inicio)",
    ]
    return "\n".join(lines)
