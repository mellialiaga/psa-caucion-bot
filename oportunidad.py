# -*- coding: utf-8 -*-
"""
"CAUCIONÁ YA": avisa cuando la tasa de ahora es un buen momento para colocar.

Quien coloca en caución gana más con la tasa más alta, así que el aviso sale
cuando se cumplen las dos cosas a la vez, para un plazo (por defecto 1D):

1) La tasa está alta: igual o por encima del percentil CAUCIONAR_PCTL (80 por
   defecto) de todas las lecturas de ese plazo en las últimas
   CAUCIONAR_WINDOW_DAYS días, sin contar hoy.
2) No conviene esperar: en los días pasados, desde esta misma hora, la tasa
   mejoró al menos CAUCIONAR_MARGEN puntos más tarde en ese día en menos del
   CAUCIONAR_MAX_PROB_MEJORA de los casos (30 % por defecto).

Lo que "aprende" es el patrón de horarios: cuantos más días hay en el
histórico, mejor sabe a qué hora suele estar la tasa más alta. Hasta tener
CAUCIONAR_MIN_DAYS días con al menos CAUCIONAR_MIN_READINGS lecturas cada uno,
no avisa (está aprendiendo) y /horarios dice cuánto le falta.

Para no molestar: un aviso por plazo por día como máximo, y solo entre
CAUCIONAR_DESDE y CAUCIONAR_HASTA (hora AR). El bot solo avisa: no opera.
"""

import os
from datetime import timedelta

from comun import fmt_pct, to_ar

CAUCIONAR_ENABLED = os.getenv("CAUCIONAR_ENABLED", "1") == "1"
CAUCIONAR_TERMS = [t.strip().upper() for t in os.getenv("CAUCIONAR_TERMS", "1D").split(",") if t.strip()]
CAUCIONAR_WINDOW_DAYS = int(os.getenv("CAUCIONAR_WINDOW_DAYS", "28"))
CAUCIONAR_MIN_DAYS = int(os.getenv("CAUCIONAR_MIN_DAYS", "10"))
CAUCIONAR_MIN_READINGS = int(os.getenv("CAUCIONAR_MIN_READINGS", "3"))
CAUCIONAR_PCTL = float(os.getenv("CAUCIONAR_PCTL", "80"))
CAUCIONAR_MAX_PROB_MEJORA = float(os.getenv("CAUCIONAR_MAX_PROB_MEJORA", "0.3"))
CAUCIONAR_MARGEN = float(os.getenv("CAUCIONAR_MARGEN", "0.5"))
CAUCIONAR_DESDE = os.getenv("CAUCIONAR_DESDE", "11:00")
CAUCIONAR_HASTA = os.getenv("CAUCIONAR_HASTA", "16:30")


def _hhmm(text):
    h, m = str(text).split(":")
    return int(h) * 60 + int(m)


def _minutes(dt):
    return dt.hour * 60 + dt.minute


def past_days(rows, term, today, window_days=None):
    """{fecha: [(minuto_del_día, tna), ...]} de los días anteriores a hoy."""
    window_days = window_days or CAUCIONAR_WINDOW_DAYS
    start = today - timedelta(days=window_days)
    days = {}
    for r in rows:
        if r.get("term") != term:
            continue
        loc = to_ar(r["ts"])
        d = loc.date()
        if d >= today or d < start:
            continue
        days.setdefault(d, []).append((_minutes(loc), float(r["tna"])))
    for d in days:
        days[d].sort()
    return days


def usable_days(days, min_readings=None):
    min_readings = min_readings or CAUCIONAR_MIN_READINGS
    return {d: v for d, v in days.items() if len(v) >= min_readings}


def percentile(values, p):
    vals = sorted(values)
    if not vals:
        return None
    k = (len(vals) - 1) * p / 100
    lo = int(k)
    hi = min(lo + 1, len(vals) - 1)
    return vals[lo] + (vals[hi] - vals[lo]) * (k - lo)


def prob_mejora(days, minute, margen=None):
    """
    Entre los días con una lectura a esta hora (o antes) y alguna después,
    qué parte mejoró al menos `margen` puntos más tarde ese mismo día.
    Devuelve (proporción, días contados).
    """
    margen = CAUCIONAR_MARGEN if margen is None else margen
    better = total = 0
    for readings in days.values():
        before = [t for m, t in readings if m <= minute]
        after = [t for m, t in readings if m > minute]
        if not before or not after:
            continue
        total += 1
        if max(after) >= before[-1] + margen:
            better += 1
    if total == 0:
        return None, 0
    return better / total, total


def hourly_profile(days):
    """{hora: tasa promedio} con las lecturas de los días pasados."""
    by_hour = {}
    for readings in days.values():
        for m, t in readings:
            by_hour.setdefault(m // 60, []).append(t)
    return {h: round(sum(v) / len(v), 2) for h, v in sorted(by_hour.items())}


def evaluar(rates, rows, state, now_local, terms=None):
    """
    Devuelve (eventos, estado_nuevo, info_por_plazo).
    estado_nuevo va en state["caucionar"]: {"ultimo_aviso": {plazo: "AAAA-MM-DD"}}.
    """
    terms = CAUCIONAR_TERMS if terms is None else terms
    st = dict(state.get("caucionar") or {})
    last = dict(st.get("ultimo_aviso") or {})
    today = now_local.date()
    minute = _minutes(now_local)
    in_window = _hhmm(CAUCIONAR_DESDE) <= minute <= _hhmm(CAUCIONAR_HASTA)
    events, info = [], {}

    for term in terms:
        days = usable_days(past_days(rows, term, today))
        ready = len(days)
        info[term] = {"dias": ready, "faltan": max(0, CAUCIONAR_MIN_DAYS - ready)}
        tna = rates.get(term)
        if tna is None or ready < CAUCIONAR_MIN_DAYS:
            continue
        values = [t for readings in days.values() for _, t in readings]
        corte = percentile(values, CAUCIONAR_PCTL)
        prob, n = prob_mejora(days, minute)
        perfil = hourly_profile(days)
        mejor_hora = max(perfil, key=perfil.get) if perfil else None
        info[term].update({"corte": round(corte, 2), "prob_mejora": prob, "n": n,
                           "mejor_hora": mejor_hora})
        if not in_window or last.get(term) == today.isoformat():
            continue
        if tna < corte:
            continue
        if prob is None or n < max(3, CAUCIONAR_MIN_DAYS // 2) or prob > CAUCIONAR_MAX_PROB_MEJORA:
            continue
        events.append({"term": term, "tna": tna, "corte": round(corte, 2),
                       "prob_mejora": round(prob, 2), "n": n, "mejor_hora": mejor_hora})
        last[term] = today.isoformat()

    st["ultimo_aviso"] = last
    return events, st, info


def format_caucionar(events, capital=None):
    lines = []
    for e in events:
        veces = round(e["prob_mejora"] * 10)
        lines.append(
            f"🚀 <b>CAUCIONÁ YA</b> · {e['term']} a <b>{fmt_pct(e['tna'])}</b> TNA\n"
            f"Está en el {100 - int(CAUCIONAR_PCTL)} % más alto de las últimas "
            f"{CAUCIONAR_WINDOW_DAYS // 7} semanas (corte {fmt_pct(e['corte'])}). "
            f"Desde esta hora, la tasa mejoró después en {veces} de cada 10 días."
        )
        if capital:
            try:
                ganancia = float(capital) * e["tna"] / 100 / 365
                lines.append(f"Con {float(capital):,.0f} serían unos ${ganancia:,.0f} por día.".replace(",", "."))
            except (TypeError, ValueError):
                pass
    lines.append("<i>Es un aviso, no una orden: el bot no opera por vos.</i>")
    return "\n".join(lines)


def format_horarios(rows, now_local, terms=None):
    """Texto de /horarios: a qué hora suele estar más alta la tasa, o cuánto falta para saberlo."""
    terms = CAUCIONAR_TERMS if terms is None else terms
    out = ["<b>Horarios de la caución</b>"]
    for term in terms:
        days = usable_days(past_days(rows, term, now_local.date()))
        if len(days) < CAUCIONAR_MIN_DAYS:
            out.append(f"{term}: estoy aprendiendo ({len(days)} de {CAUCIONAR_MIN_DAYS} días con datos). "
                       "Hasta entonces no mando CAUCIONÁ YA.")
            continue
        perfil = hourly_profile(days)
        mejor = max(perfil, key=perfil.get)
        filas = "\n".join(f"{h:02d} h: {fmt_pct(v)}{'  ← la más alta' if h == mejor else ''}"
                          for h, v in perfil.items())
        out.append(f"{term}, promedio por hora en {len(days)} días:\n{filas}")
    return "\n\n".join(out)
