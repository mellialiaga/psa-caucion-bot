# -*- coding: utf-8 -*-
"""Resumen diario al cierre: tasa de cada plazo y cómo se movió contra ayer."""

from comun import fmt_pct, fmt_pts, to_ar


def parse_hhmm(raw, default=(17, 0)):
    try:
        h, m = str(raw).strip().split(":")
        return int(h), int(m)
    except Exception:
        return default


def summary_due(now_local, state, after_hhmm="17:00"):
    """True si es día hábil, ya pasó la hora de cierre y hoy no se mandó."""
    if now_local.weekday() >= 5:
        return False
    h, m = parse_hhmm(after_hhmm)
    if (now_local.hour, now_local.minute) < (h, m):
        return False
    return state.get("last_summary_date") != now_local.date().isoformat()


def day_stats(rows, terms):
    """Agrupa por día (hora AR) y plazo: cierre, mínimo, máximo."""
    days = {}
    for r in rows:
        if r["term"] not in terms:
            continue
        d = to_ar(r["ts"]).date().isoformat()
        st = days.setdefault(d, {}).setdefault(r["term"], {"vals": []})
        st["vals"].append(r["tna"])
    out = {}
    for d, per_term in days.items():
        out[d] = {
            t: {"close": v["vals"][-1], "min": min(v["vals"]), "max": max(v["vals"]), "n": len(v["vals"])}
            for t, v in per_term.items()
        }
    return out


def build_summary(rows, terms, today_iso, comparison_text=None):
    """
    Devuelve el texto del resumen o None si hoy no hubo datos
    (por ejemplo, un feriado).
    """
    stats = day_stats(rows, terms)
    today = stats.get(today_iso)
    if not today:
        return None
    prev_days = sorted(d for d in stats if d < today_iso)
    prev_iso = prev_days[-1] if prev_days else None
    prev = stats.get(prev_iso, {}) if prev_iso else {}

    lines = [f"<b>PSA Caucion Bot · Cierre {today_iso[8:10]}/{today_iso[5:7]}</b>", ""]
    for t in terms:
        cur = today.get(t)
        if not cur:
            lines.append(f"<b>{t}:</b> sin datos hoy")
            continue
        delta = None
        if prev.get(t):
            delta = round(cur["close"] - prev[t]["close"], 2)
        arrow = "➖" if delta is None or abs(delta) < 0.005 else ("🔺" if delta > 0 else "🔻")
        line = f"{arrow} <b>{t}:</b> {fmt_pct(cur['close'])} TNA"
        if delta is not None:
            line += f" ({fmt_pts(delta)} vs {prev_iso[8:10]}/{prev_iso[5:7]})"
        lines.append(line)
        lines.append(f"     rango del día {fmt_pct(cur['min'])} – {fmt_pct(cur['max'])}")

    if comparison_text:
        lines += ["", comparison_text]
    return "\n".join(lines)
