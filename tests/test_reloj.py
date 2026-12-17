# -*- coding: utf-8 -*-
"""
PSA-08 del informe del 13/12/2026: un solo reloj.

La simulación fija la hora una vez y todos los módulos la leen de
comun.now_utc(). Se corre la misma historia con dos fechas de sistema
distintas: salvo los IDs aleatorios, mensajes, decisiones y horas coinciden.
"""

import contextlib
import io
import json
import os
import re
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
sys.path.insert(0, os.path.join(REPO, "scripts"))

import comun  # noqa: E402

AR = timezone(timedelta(hours=-3))


def _reloj_de_sistema(momento):
    """Una clase datetime cuyo now() devuelve otra fecha: simula la hora del sistema."""
    class FalsoDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return momento.astimezone(tz) if tz else momento.replace(tzinfo=None)

        @classmethod
        def utcnow(cls):
            return momento.astimezone(timezone.utc).replace(tzinfo=None)
    return FalsoDatetime


def _sin_ids(texto):
    return re.sub(r"\b[0-9a-f]{8}\b", "<id>", texto)


class TestUnSoloReloj(unittest.TestCase):
    def setUp(self):
        self.cwd = os.getcwd()
        self.addCleanup(os.chdir, self.cwd)
        self.addCleanup(comun.fijar_reloj, None)
        self.env = mock.patch.dict(os.environ, {})
        self.env.start()
        self.addCleanup(self.env.stop)

    def _correr(self, sistema):
        import importlib

        import simular
        falso = _reloj_de_sistema(sistema)
        nombres = ("comun", "adaptativo", "agregados", "caucion_alerta", "comandos", "comparacion")
        modulos = [importlib.import_module(n) for n in nombres]
        recargar = importlib.reload

        def recargar_con_reloj_falso(m):
            m = recargar(m)
            if hasattr(m, "datetime"):
                m.datetime = falso
            return m

        with tempfile.TemporaryDirectory() as work, contextlib.ExitStack() as pila:
            for m in modulos:
                if hasattr(m, "datetime"):
                    pila.enter_context(mock.patch.object(m, "datetime", falso))
            pila.enter_context(mock.patch.object(simular, "datetime", falso))
            pila.enter_context(mock.patch.object(importlib, "reload", recargar_con_reloj_falso))
            pila.enter_context(contextlib.redirect_stdout(io.StringIO()))
            pila.enter_context(contextlib.redirect_stderr(io.StringIO()))
            corridas = simular.escenario(work, end=datetime(2026, 12, 14, 14, 0, tzinfo=AR),
                                         imprimir=lambda *_: None)
            with open(os.path.join(work, "docs", "data", "state.json"), encoding="utf-8") as f:
                estado = json.load(f)
            with open(os.path.join(work, "docs", "data", "dashboard.json"), encoding="utf-8") as f:
                tablero = json.load(f)
        recargar(sys.modules["caucion_alerta"])  # deja el módulo con el datetime real
        mensajes = [(m.isoformat(), [(c, _sin_ids(t)) for c, t in env]) for m, env in corridas]
        decisiones = [(a.get("ts") or a.get("at"), a.get("term"), a.get("kind") or a.get("tipo"))
                      for a in estado.get("alerts_log", [])]
        return mensajes, decisiones, estado.get("last_notify_at"), tablero["kpis"].get("checked_at")

    def test_misma_historia_con_dos_fechas_de_sistema(self):
        # importar después de crear los parches: el módulo se recarga en escenario()
        # 14:00:30 hs AR (medio minuto después de la historia) y una fecha lejana
        a = self._correr(datetime(2026, 12, 14, 17, 0, 30, tzinfo=timezone.utc))
        b = self._correr(datetime(2031, 3, 2, 4, 30, tzinfo=timezone.utc))
        self.assertTrue(a[0][0][1], "la primera corrida tiene que mandar algo")
        self.assertEqual(a, b)
        # y la hora es la de la historia, no la del sistema
        self.assertTrue(a[3].startswith("2026-12-14T19:05"), a[3])


class TestCacheDeReferencias(unittest.TestCase):
    """La antigüedad del caché de referencias se mide con el reloj fijado."""

    def test_cache_fresco_segun_el_reloj_de_la_historia(self):
        import comparacion
        self.addCleanup(comun.fijar_reloj, None)
        bajado = datetime(2020, 5, 4, 12, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as d:
            ruta = os.path.join(d, "benchmarks.json")
            with open(ruta, "w", encoding="utf-8") as f:
                json.dump({"fetched_at": bajado.isoformat(), "plazo_fijo": {"tna_promedio": 0.2},
                           "version": comparacion.BENCH_VERSION}, f)
            comun.fijar_reloj(bajado + timedelta(hours=1))
            with mock.patch.object(comparacion, "fetch_benchmarks", side_effect=AssertionError("no debía bajar")):
                datos = comparacion.get_benchmarks(ruta)
        self.assertEqual(datos["plazo_fijo"]["tna_promedio"], 0.2)


class TestLimiteDeDedup(unittest.TestCase):
    """El dedup usa el mismo reloj: justo antes de 30 minutos frena, justo después no."""

    def setUp(self):
        import caucion_alerta as ca
        self.ca = ca
        self.addCleanup(comun.fijar_reloj, None)
        p = mock.patch.object(ca, "NOTIFY_ON_BAND_CHANGE", False)  # modo siempre-notificar
        p.start()
        self.addCleanup(p.stop)
        self.t0 = datetime(2026, 12, 14, 17, 0, tzinfo=timezone.utc)
        self.state = {"last_band": "BUENA", "last_notify_at": self.t0.isoformat()}

    def _en(self, delta):
        comun.fijar_reloj(self.t0 + delta)
        return self.ca.should_notify("BUENA", self.state)

    def test_un_segundo_antes(self):
        notify, motivo = self._en(timedelta(minutes=self.ca.DEDUP_MINUTES) - timedelta(seconds=1))
        self.assertFalse(notify)
        self.assertIn("dedup", motivo)

    def test_justo_en_el_limite_y_despues(self):
        self.assertTrue(self._en(timedelta(minutes=self.ca.DEDUP_MINUTES))[0])
        self.assertTrue(self._en(timedelta(minutes=self.ca.DEDUP_MINUTES, seconds=1))[0])

    def test_reloj_sin_zona_se_rechaza(self):
        with self.assertRaises(ValueError):
            comun.fijar_reloj(datetime(2026, 12, 14, 17, 0))


if __name__ == "__main__":
    unittest.main()
