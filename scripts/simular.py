#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Simulación de punta a punta con datos inventados.

No llama a BYMA, a ArgentinaDatos ni a Telegram: arma ~4 meses de histórico,
corre el bot dos veces (14:00 y 17:05 hs AR) y muestra en pantalla los
mensajes que habría mandado. Deja el dashboard generado en la carpeta que se
pase como argumento (por defecto, una carpeta temporal) para verlo en el
navegador.

Uso:  python scripts/simular.py [carpeta_salida]
"""

import csv
import math
import os
import random
import shutil
import sys
import tempfile
from datetime import datetime, timedelta, timezone

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

AR = timezone(timedelta(hours=-3))


def fake_history(path, end_ar, days=120):
    random.seed(7)
    rows = []
    d = end_ar - timedelta(days=days)
    while d.date() < end_ar.date():
        if d.weekday() < 5:
            k = (end_ar - d).days
            base = 25 + 3 * math.sin(k / 9) + random.uniform(-0.6, 0.6)
            for h in range(11, 17):
                ts = d.replace(hour=h, minute=0, second=0, microsecond=0)
                for term, add in (("1D", 0), ("7D", 0.8), ("30D", 1.6)):
                    tna = round(base + add + random.uniform(-0.8, 0.8), 2)
                    rows.append([ts.astimezone(timezone.utc).isoformat(), "BYMA", term, tna])
        d += timedelta(days=1)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["timestamp", "source", "term", "tna"])
        w.writerows(rows)


class Resp:
    def __init__(self, data):
        self.data = data
        self.status_code = 200

    def raise_for_status(self):
        pass

    def json(self):
        return self.data


def fake_get(url, timeout=0, **kw):
    if "plazoFijo" in url:
        return Resp([
            {"entidad": "BANCO DE LA NACION ARGENTINA", "tnaClientes": 0.1925},
            {"entidad": "BANCO DE GALICIA Y BUENOS AIRES S.A.", "tnaClientes": 0.1825},
            {"entidad": "Banco X", "tnaClientes": 0.22},
        ])
    return Resp([{"fecha": "2026-09-30", "valor": 1.9}, {"fecha": "2026-10-31", "valor": 2.2}])


def escenario(work, end=None, imprimir=print):
    """Corre la historia de prueba en `work` con un único reloj ficticio.

    Devuelve [(momento, [(chat, texto), ...]), ...] por corrida. La hora del
    sistema no influye: todos los módulos leen comun.now_utc().
    """
    os.chdir(work)
    os.makedirs("docs/data", exist_ok=True)

    os.environ.update({"TG_BOT_TOKEN": "fake-token", "TG_CHAT_ID": "111", "DRY_RUN": "1"})

    import importlib

    import comun
    comun.DRY_RUN = True
    import caucion_alerta as ca
    import comandos
    import comparacion
    importlib.reload(ca)

    end = end or datetime(2026, 12, 14, 14, 0, tzinfo=AR)   # lunes
    fake_history(ca.HISTORY_CSV, end)

    sent = []
    def fake_send(token, chat, text, reply_markup=None):
        if reply_markup:
            botones = " | ".join(b["text"] for fila in reply_markup["inline_keyboard"] for b in fila)
            text += f"\n[botones: {botones}]"
        sent.append((chat, text))
        return True
    ca.send_telegram = fake_send
    comparacion.requests.get = fake_get
    corridas = []

    def run(at_ar, rates, updates):
        comun.fijar_reloj(at_ar)
        ca.read_market = lambda: (rates, "ok", {})
        pending = list(updates() if callable(updates) else updates)

        def fetch(token, offset=None, get=None):
            out_ = [u for u in pending if offset is None or u["update_id"] >= offset]
            return out_
        comandos.fetch_updates = fetch
        ca.comandos.fetch_updates = fetch
        sent.clear()
        try:
            ca.main()
        finally:
            comun.fijar_reloj(None)
        corridas.append((at_ar, list(sent)))
        imprimir(f"\n════════ Corrida {at_ar:%d/%m %H:%M} hs AR · mensajes que habría mandado: {len(sent)}")
        for chat, text in sent:
            imprimir(f"\n--- a {chat} ---\n{text}")

    ts = int(end.timestamp())
    run(end, {"1D": 33.0, "7D": 27.9, "30D": 34.5}, [
        {"update_id": 1, "message": {"chat": {"id": 111}, "text": "/tasa", "date": ts - 120}},
        {"update_id": 2, "message": {"chat": {"id": 111}, "text": "/umbral 7D baja 26", "date": ts - 60}},
        {"update_id": 3, "message": {"chat": {"id": 111}, "text": "/sensibilidad", "date": ts - 50}},
        {"update_id": 30, "message": {"chat": {"id": 222}, "text": "/tasa", "date": ts - 30}},
        {"update_id": 4, "message": {"chat": {"id": 111}, "text": "/comparar", "date": ts - 10}},
    ])
    def feedback_on_last_alert():
        st = ca.load_state()
        last = (st.get("alerts_log") or [{}])[-1]
        if not last.get("id"):
            return []
        return [{"update_id": 40, "callback_query": {
            "id": "cb-1", "data": f"fb:{last['id']}:down",
            "message": {"message_id": 900, "chat": {"id": 111}}}}]

    run(end.replace(hour=17, minute=5), {"1D": 27.6, "7D": 25.8, "30D": 28.7}, feedback_on_last_alert)
    return corridas


def main():
    out = sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp(prefix="psa-sim-")
    work = tempfile.mkdtemp(prefix="psa-run-")
    escenario(work)

    os.makedirs(out, exist_ok=True)
    with open(os.path.join(REPO, "docs", "index.html"), encoding="utf-8") as f:
        template = f.read()
    before, body, after = template.partition("<body>")
    if not body:
        raise ValueError("No se encontró <body> para etiquetar la demo")
    banner = (
        '\n  <aside style="padding: 12px 16px; background: #fef3c7; color: #332500; '
        'text-align: center; font-weight: 700">'
        'DEMO · Datos sintéticos: no son cotizaciones de BYMA.</aside>\n'
    )
    with open(os.path.join(out, "index.html"), "w", encoding="utf-8") as f:
        f.write(before + body + banner + after)
    os.makedirs(os.path.join(out, "data"), exist_ok=True)
    for f in ("dashboard.json", "state.json", "benchmarks.json"):
        p = os.path.join("docs", "data", f)
        if os.path.exists(p):
            shutil.copy(p, os.path.join(out, "data", f))
    print(f"\nDashboard simulado en: {out}  (servilo con: python -m http.server -d {out})")


if __name__ == "__main__":
    main()
