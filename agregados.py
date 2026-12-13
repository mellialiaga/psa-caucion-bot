# -*- coding: utf-8 -*-
"""Agregados por semana y por mes para los gráficos del dashboard."""

from datetime import timedelta

from comun import to_ar


def _period_key(local_dt, period):
    if period == "week":
        iso = local_dt.isocalendar()
        start = (local_dt - timedelta(days=local_dt.weekday())).date()
        return f"{iso[0]}-S{iso[1]:02d}", start.isoformat()
    start = local_dt.date().replace(day=1)
    return local_dt.strftime("%Y-%m"), start.isoformat()


def aggregate(rows, term, period):
    """
    rows: lista de {"ts": datetime, "term": "1D", "tna": float}, ordenada.
    Devuelve [{"period", "start", "avg", "min", "max", "close", "n"}] por
    semana (lunes a domingo, hora AR) o por mes.
    """
    groups = {}
    order = []
    for r in rows:
        if r["term"] != term:
            continue
        key, start = _period_key(to_ar(r["ts"]), period)
        if key not in groups:
            groups[key] = {"period": key, "start": start, "vals": []}
            order.append(key)
        groups[key]["vals"].append(r["tna"])

    out = []
    for key in order:
        g = groups[key]
        vals = g["vals"]
        out.append({
            "period": g["period"],
            "start": g["start"],
            "avg": round(sum(vals) / len(vals), 2),
            "min": round(min(vals), 2),
            "max": round(max(vals), 2),
            "close": round(vals[-1], 2),
            "n": len(vals),
        })
    return out


def build_aggregates(rows, terms):
    return {
        "weekly": {t: aggregate(rows, t, "week") for t in terms},
        "monthly": {t: aggregate(rows, t, "month") for t in terms},
    }
