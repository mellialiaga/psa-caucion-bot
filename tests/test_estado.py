# -*- coding: utf-8 -*-
"""
PSA-07 del informe del 13/12/2026: el estado del bot no queda público.

Estado ficticio con dos perfiles, cifrado en data/state.enc; el tablero público
no lleva cursores, historial de avisos, respuestas ni umbrales; el estado se
recupera después de un reinicio; sin la clave en producción no se corre.
"""

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
sys.path.insert(0, os.path.join(REPO, "scripts"))

import comun  # noqa: E402
import estado  # noqa: E402

CLAVE = "clave-de-prueba-larga-y-ficticia-123"

DOS_PERFILES = {
    "tg_update_offset": 4242,
    "last_band": "BUENA",
    "sensitivity": {"111": {"7D": 1.5}, "222": {"1D": 2.5}},
    "feedback_stats": {"7D": {"up": 3, "down": 1}},
    "alerts_log": [{"id": "a1b2c3d4", "chat": "111", "term": "7D"}, {"id": "e5f6a7b8", "chat": "222", "term": "1D"}],
    "threshold_alerts": {"7D": "above"},
}


class TestCifrado(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="psa-estado-")
        self.ruta = os.path.join(self.dir, "data", "state.enc")

    def test_ida_y_vuelta_con_dos_perfiles(self):
        estado.guardar(self.ruta, DOS_PERFILES, CLAVE)
        texto = open(self.ruta, encoding="utf-8").read()
        for dato in ("4242", "111", "222", "a1b2c3d4", "BUENA", "sensitivity"):
            self.assertNotIn(dato, texto)
        self.assertEqual(estado.cargar(self.ruta, CLAVE), DOS_PERFILES)

    def test_clave_equivocada_o_archivo_alterado_no_se_toma_como_vacio(self):
        estado.guardar(self.ruta, DOS_PERFILES, CLAVE)
        with self.assertRaises(estado.EstadoIlegible):
            estado.cargar(self.ruta, "otra-clave")
        sobre = json.load(open(self.ruta, encoding="utf-8"))
        sobre["datos"] = sobre["datos"][:-6] + "AAAAAA"
        json.dump(sobre, open(self.ruta, "w", encoding="utf-8"))
        with self.assertRaises(estado.EstadoIlegible):
            estado.cargar(self.ruta, CLAVE)

    def test_importa_el_state_json_viejo_y_lo_borra(self):
        viejo = os.path.join(self.dir, "state.json")
        json.dump(DOS_PERFILES, open(viejo, "w", encoding="utf-8"))
        st = estado.cargar(self.ruta, CLAVE, ruta_vieja=viejo)
        self.assertEqual(st, DOS_PERFILES)
        estado.guardar(self.ruta, st, CLAVE, ruta_vieja=viejo)
        self.assertFalse(os.path.exists(viejo))
        self.assertEqual(estado.cargar(self.ruta, CLAVE, ruta_vieja=viejo), DOS_PERFILES)

    def test_sin_clave_no_cifra(self):
        with self.assertRaises(estado.FaltaClave):
            estado.cifrar({}, "")


class TestBotDePuntaAPunta(unittest.TestCase):
    """La simulación completa (dos corridas) con la clave puesta."""

    def setUp(self):
        self.cwd = os.getcwd()
        self.addCleanup(os.chdir, self.cwd)
        self.addCleanup(comun.fijar_reloj, None)

    def _escenario(self, env):
        import simular
        work = tempfile.mkdtemp(prefix="psa-run-")
        with mock.patch.dict(os.environ, env), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            simular.escenario(work, imprimir=lambda *_: None)
        return work

    def test_estado_cifrado_y_tablero_publico_sin_datos_internos(self):
        work = self._escenario({"PSA_STATE_KEY": CLAVE, "PSA_REQUIRE_STATE_KEY": "1"})
        self.assertFalse(os.path.exists(os.path.join(work, "docs", "data", "state.json")))
        enc = os.path.join(work, "data", "state.enc")
        st = estado.cargar(enc, CLAVE)
        # recuperado tras dos corridas (dos procesos lógicos): cursor y banda guardados
        self.assertIn("tg_update_offset", st)
        self.assertTrue(st.get("last_band"))

        tablero = json.load(open(os.path.join(work, "docs", "data", "dashboard.json"), encoding="utf-8"))
        texto = json.dumps(tablero)
        self.assertNotIn("thresholds", tablero)
        self.assertNotIn("feedback", tablero.get("adaptive", {}))
        for interno in ("tg_update_offset", "alerts_log", "sensitivity", "chat_id"):
            self.assertNotIn(interno, texto)
        self.assertIn("kpis", tablero)  # el tablero sigue funcionando

    def test_umbrales_publicos_solo_si_se_piden(self):
        work = self._escenario({"PSA_STATE_KEY": CLAVE, "PUBLIC_DASHBOARD_THRESHOLDS": "1"})
        tablero = json.load(open(os.path.join(work, "docs", "data", "dashboard.json"), encoding="utf-8"))
        self.assertIn("thresholds", tablero)

    def test_produccion_sin_clave_no_corre_ni_toca_archivos(self):
        import caucion_alerta as ca
        work = tempfile.mkdtemp(prefix="psa-sinclave-")
        os.chdir(work)
        llamado = []
        with mock.patch.dict(os.environ, {"PSA_REQUIRE_STATE_KEY": "1", "PSA_STATE_KEY": ""}), \
                mock.patch.object(ca, "read_market", side_effect=lambda: llamado.append(1)), \
                contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as fin:
                ca.main()
        self.assertEqual(fin.exception.code, 2)
        self.assertEqual(llamado, [])
        self.assertEqual(os.listdir(os.path.join(work, "docs", "data")), [])

    def test_clave_equivocada_detiene_sin_pisar_el_estado(self):
        import caucion_alerta as ca
        work = tempfile.mkdtemp(prefix="psa-otraclave-")
        os.chdir(work)
        estado.guardar(os.path.join("data", "state.enc"), DOS_PERFILES, CLAVE)
        antes = open(os.path.join("data", "state.enc"), encoding="utf-8").read()
        with mock.patch.dict(os.environ, {"PSA_REQUIRE_STATE_KEY": "1", "PSA_STATE_KEY": "otra"}), \
                mock.patch.object(ca, "read_market", side_effect=AssertionError("no debía leer el mercado")), \
                contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as fin:
                ca.main()
        self.assertEqual(fin.exception.code, 3)
        self.assertEqual(open(os.path.join("data", "state.enc"), encoding="utf-8").read(), antes)


if __name__ == "__main__":
    unittest.main()
