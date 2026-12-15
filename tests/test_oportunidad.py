# -*- coding: utf-8 -*-
"""CAUCIONÁ YA: tasa alta + poca chance de mejora más tarde, un aviso por día."""
import os
import sys
import unittest
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oportunidad as op  # noqa: E402
from comun import AR_TZ  # noqa: E402


def row(dt_local, tna, term="1D"):
    ts = dt_local.astimezone(AR_TZ)
    return {"ts": ts, "timestamp": ts.isoformat(), "term": term, "tna": tna, "source": "BYMA"}


HOY = datetime(2026, 12, 15, 12, 0, tzinfo=AR_TZ)


def historia(dias=12, patron=None):
    """Días hábiles pasados con lecturas 11, 12, ..., 16 h. Por defecto la tasa
    arranca alta y baja durante el día (lo mejor es temprano)."""
    patron = patron or {11: 25.0, 12: 24.5, 13: 24.0, 14: 23.5, 15: 23.0, 16: 22.5}
    rows, d, n = [], HOY.date() - timedelta(days=1), 0
    while n < dias:
        if d.weekday() < 5:
            for h, t in patron.items():
                rows.append(row(datetime(d.year, d.month, d.day, h, 0, tzinfo=AR_TZ), t))
            n += 1
        d -= timedelta(days=1)
    return rows


class Aprendiendo(unittest.TestCase):
    def test_sin_historial_no_avisa_y_dice_cuanto_falta(self):
        ev, st, info = op.evaluar({"1D": 40.0}, historia(dias=3), {}, HOY)
        self.assertEqual(ev, [])
        self.assertEqual(info["1D"], {"dias": 3, "faltan": 7})
        self.assertIn("estoy aprendiendo (3 de 10", op.format_horarios(historia(dias=3), HOY))

    def test_dias_con_pocas_lecturas_no_cuentan(self):
        pocas = historia(dias=12, patron={11: 25.0, 12: 24.0})
        self.assertEqual(op.evaluar({"1D": 40.0}, pocas, {}, HOY)[2]["1D"]["dias"], 0)


class Senal(unittest.TestCase):
    def test_avisa_con_tasa_alta_cuando_ya_no_suele_mejorar(self):
        ev, st, _ = op.evaluar({"1D": 25.2}, historia(), {}, HOY)
        self.assertEqual(len(ev), 1)
        self.assertEqual(ev[0]["term"], "1D")
        self.assertEqual(ev[0]["prob_mejora"], 0.0)
        self.assertEqual(ev[0]["mejor_hora"], 11)
        self.assertEqual(st["ultimo_aviso"]["1D"], "2026-12-15")

    def test_no_avisa_si_la_tasa_no_es_alta(self):
        self.assertEqual(op.evaluar({"1D": 23.0}, historia(), {}, HOY)[0], [])

    def test_no_avisa_si_suele_mejorar_mas_tarde(self):
        sube = historia(patron={11: 22.5, 12: 23.0, 13: 23.5, 14: 24.0, 15: 24.5, 16: 25.0})
        ev, _, info = op.evaluar({"1D": 26.0}, sube, {}, HOY)
        self.assertEqual(ev, [])
        self.assertEqual(info["1D"]["prob_mejora"], 1.0)
        self.assertEqual(info["1D"]["mejor_hora"], 16)

    def test_un_aviso_por_dia(self):
        _, st, _ = op.evaluar({"1D": 25.2}, historia(), {}, HOY)
        ev2, _, _ = op.evaluar({"1D": 26.0}, historia(), {"caucionar": st}, HOY + timedelta(minutes=10))
        self.assertEqual(ev2, [])
        manana = HOY + timedelta(days=1)
        ev3, _, _ = op.evaluar({"1D": 26.0}, historia(), {"caucionar": st}, manana)
        self.assertEqual(len(ev3), 1)

    def test_fuera_de_horario_no_avisa(self):
        temprano = HOY.replace(hour=10, minute=30)
        tarde = HOY.replace(hour=16, minute=45)
        for t in (temprano, tarde):
            self.assertEqual(op.evaluar({"1D": 30.0}, historia(), {}, t)[0], [])

    def test_hoy_no_cuenta_para_lo_normal(self):
        hoy_alto = historia() + [row(HOY.replace(hour=11), 40.0)]
        _, _, info = op.evaluar({"1D": 25.2}, hoy_alto, {}, HOY)
        self.assertLess(info["1D"]["corte"], 26)


class Mensajes(unittest.TestCase):
    def test_texto_del_aviso(self):
        ev, _, _ = op.evaluar({"1D": 25.2}, historia(), {}, HOY)
        txt = op.format_caucionar(ev, capital=1_000_000)
        self.assertIn("CAUCIONÁ YA", txt)
        self.assertIn("25.20%", txt)
        self.assertIn("0 de cada 10", txt)
        self.assertIn("690 por día", txt)
        self.assertIn("no opera por vos", txt)

    def test_horarios_marca_la_hora_mas_alta(self):
        txt = op.format_horarios(historia(), HOY)
        self.assertIn("11 h: 25.00%  ← la más alta", txt)

    def test_percentil(self):
        self.assertEqual(op.percentile([1, 2, 3, 4, 5], 50), 3)
        self.assertIsNone(op.percentile([], 80))


if __name__ == "__main__":
    unittest.main()
