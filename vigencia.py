"""Reglas conservadoras para comparar cauciones sin confundir datos con ofertas."""
from datetime import datetime, timedelta
from math import isfinite

from comun import label_days, to_ar

MAX_AGE = timedelta(minutes=25)
NO_CURRENT = ("No hay tasas BYMA recientes para los plazos exactos consultados. "
              "No se emite una comparación. Confirmá las puntas en tu bróker.")


def decision_rates(observations, observed_terms, reading, now):
    """Exige lectura de esta consulta, misma rueda y vencimiento exacto."""
    if not reading or now.tzinfo is None:
        return {}
    local = to_ar(now)
    if local.weekday() >= 5 or not 11 <= local.hour < 17:
        return {}
    out = {}
    for term, obs in observations.items():
        if not obs or obs.get("timestamp") != reading:
            continue
        try:
            ts = datetime.fromisoformat(reading)
            days = label_days(term)
            tna = obs["tna"]
            if (ts.tzinfo is not None and to_ar(ts).date() == local.date()
                    and timedelta() <= now - ts < MAX_AGE
                    and days > 0 and (observed_terms or {}).get(term, days) == days
                    and isfinite(tna)):
                out[term] = tna
        except (ValueError, KeyError, TypeError):
            continue
    return out
