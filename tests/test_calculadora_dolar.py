# -*- coding: utf-8 -*-
"""Calculadora, comparación ampliada y dólar (datos simulados, sin red)."""

import contextlib
import io
import os
import sys
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
sys.path.insert(0, os.path.join(REPO, "scripts"))

import calculadora  # noqa: E402
import comandos  # noqa: E402
import comparacion  # noqa: E402
import comun  # noqa: E402
import dolar  # noqa: E402

CFG = {"comision_anual": 1.0, "derecho_mercado": 0.045, "garantias": 0.045,
       "iva": 21.0, "iva_comision": True, "origen": "prueba"}


class TestMontos(unittest.TestCase):
    def test_parse(self):
        casos = {
            "50.000.000": 50_000_000, "50000000": 50_000_000, "$ 1.500.000,50": 1_500_000.5,
            "50M": 50_000_000, "1,5M": 1_500_000, "1.5m": 1_500_000, "2,5millones": 2_500_000,
            "300k": 300_000, "1.500": 1_500, "1,500": 1_500, "100": 100,
        }
        for txt, esperado in casos.items():
            self.assertAlmostEqual(calculadora.parse_monto(txt), esperado, msg=txt)
        for malo in ("", "abc", "-5", "0", "10x", None):
            self.assertIsNone(calculadora.parse_monto(malo), malo)

    def test_formato(self):
        self.assertEqual(calculadora.fmt_pesos(1234567.8), "$1.234.568")
        self.assertEqual(calculadora.fmt_pesos(-50), "-$50")
        self.assertEqual(calculadora.fmt_pct_ar(22.155), "22,16%")


class TestGanancia(unittest.TestCase):
    def test_un_dia(self):
        g = calculadora.ganancia(50_000_000, 33.0, 1, CFG)
        bruto = 50_000_000 * 0.33 / 365
        futuro = 50_000_000 + bruto
        com = futuro * 0.01 / 365
        byma = futuro * 0.0009 / 90
        self.assertAlmostEqual(g["bruto"], bruto)
        self.assertAlmostEqual(g["costos"], (com + byma) * 1.21)
        self.assertAlmostEqual(g["neto"], bruto - (com + byma) * 1.21)
        self.assertLess(g["tna_neta"], 33.0)

    def test_derechos_byma_topean_a_90_dias(self):
        g120 = calculadora.ganancia(1_000_000, 30.0, 120, CFG)
        futuro = 1_000_000 * (1 + 0.30 * 120 / 365)
        self.assertAlmostEqual(g120["byma"], futuro * 0.0009)

    def test_sin_iva_en_comision(self):
        cfg = dict(CFG, iva_comision=False)
        g = calculadora.ganancia(1_000_000, 30.0, 7, cfg)
        self.assertAlmostEqual(g["iva"], g["byma"] * 0.21)

    def test_renovando_30_dias_capitaliza(self):
        simple = calculadora.ganancia(1_000_000, 30.0, 1, CFG)["neto"] * 30
        self.assertGreater(calculadora.neto_renovando(1_000_000, 30.0, 1, 30, CFG), simple)
        # 7 días: 4 renovaciones y 2 días proporcionales
        self.assertGreater(calculadora.neto_renovando(1_000_000, 30.0, 7, 30, CFG), 0)

    def test_monto_de_usuario(self):
        users = [{"chat_id": "111", "capital": 2_000_000}]
        self.assertEqual(calculadora.monto_de_usuario({}, "111", users), 2_000_000)
        self.assertEqual(calculadora.monto_de_usuario({"montos": {"111": 5e6}}, "111", users), 5e6)
        self.assertIsNone(calculadora.monto_de_usuario({}, "222", users))


BROKERS_RAW = {"comisiones": [
    {"entidad": "iol", "nombreComercial": "InvertirOnline", "producto": "cauciones", "operacion": "colocadora",
     "moneda": "ARS", "tasaAnualEquivalente": 0.018, "tasaEsTope": False, "ivaAdicional": True},
    {"entidad": "iol", "nombreComercial": "InvertirOnline", "producto": "cauciones", "operacion": "colocadora",
     "moneda": "USD", "tasaAnualEquivalente": 0.005},
    {"entidad": "iol", "nombreComercial": "InvertirOnline", "producto": "acciones", "operacion": "compra",
     "moneda": "ARS", "tasaAnualEquivalente": 0.005},
    {"entidad": "balanz", "nombreComercial": "Balanz", "producto": "cauciones", "operacion": "ambas",
     "moneda": "ARS", "tasaAnualEquivalente": 0.005, "tasaEsTope": True, "ivaAdicional": False},
    {"entidad": "puente", "nombreComercial": "Puente", "producto": "cauciones", "operacion": "colocadora",
     "moneda": "ARS", "tasaAnualEquivalente": None},
]}


class TestComision(unittest.TestCase):
    def test_parse_brokers(self):
        b = calculadora.parse_brokers(BROKERS_RAW)
        self.assertEqual([(x["slug"], x["anual"]) for x in b], [("iol", 1.8), ("balanz", 0.5)])
        self.assertFalse(b[1]["iva_adicional"])

    def test_config_por_estado(self):
        brokers = calculadora.parse_brokers(BROKERS_RAW)
        self.assertEqual(calculadora.config_costos({"comision": {"anual": 0.7}}, brokers)["comision_anual"], 0.7)
        cfg = calculadora.config_costos({"comision": {"broker": "balanz"}}, brokers)
        self.assertEqual(cfg["comision_anual"], 0.5)
        self.assertFalse(cfg["iva_comision"])
        self.assertIn("Balanz", cfg["origen"])

    def test_buscar_broker(self):
        brokers = calculadora.parse_brokers(BROKERS_RAW)
        self.assertEqual(calculadora.buscar_broker(brokers, "Invertir Online")["slug"], "iol")
        self.assertEqual(calculadora.buscar_broker(brokers, "IOL")["slug"], "iol")
        self.assertIsNone(calculadora.buscar_broker(brokers, "nadie"))


FCI_HOY = [
    {"fondo": "Mercado Fondo - Clase A", "fecha": "2026-12-15", "vcp": 1001.0, "patrimonio": 9e12},
    {"fondo": "Grande Pesos - Clase B", "fecha": "2026-12-15", "vcp": 2000.0, "patrimonio": 1e12},
    {"fondo": "Chico Pesos", "fecha": "2026-12-15", "vcp": 1010.0, "patrimonio": 1e8},
    {"fondo": "Ahorro Dólares - Clase A", "fecha": "2026-12-15", "vcp": 1001.0, "patrimonio": 9e12},
    {"fondo": "Viejo Pesos", "fecha": "2026-11-01", "vcp": 1001.0, "patrimonio": 9e12},
]
FCI_AYER = [
    {"fondo": "Mercado Fondo - Clase A", "fecha": "2026-12-14", "vcp": 1000.5, "patrimonio": 9e12},
    {"fondo": "Grande Pesos - Clase B", "fecha": "2026-12-12", "vcp": 1996.0, "patrimonio": 1e12},
    {"fondo": "Chico Pesos", "fecha": "2026-12-14", "vcp": 1000.0, "patrimonio": 1e8},
    {"fondo": "Ahorro Dólares - Clase A", "fecha": "2026-12-14", "vcp": 1000.9, "patrimonio": 9e12},
    {"fondo": "Viejo Pesos", "fecha": "2026-10-31", "vcp": 1000.0, "patrimonio": 9e12},
]


class TestFondosYBilleteras(unittest.TestCase):
    def test_parse_fci(self):
        r = comparacion.parse_fci(FCI_HOY, FCI_AYER, min_patrimonio=1e9)
        nombres = [f["fondo"] for f in r["fondos"]]
        self.assertNotIn("Ahorro Dólares - Clase A", nombres)   # no es en pesos
        self.assertNotIn("Viejo Pesos", nombres)                 # dato viejo
        self.assertNotIn("Chico Pesos", nombres)                 # TNA absurda (>200 %)
        mf = next(f for f in r["fondos"] if f["fondo"].startswith("Mercado"))
        self.assertAlmostEqual(mf["tna"], round((1001 / 1000.5 - 1) * 365 * 100, 2))
        grande = next(f for f in r["fondos"] if f["fondo"].startswith("Grande"))
        self.assertEqual(grande["dias"], 3)                      # fin de semana
        self.assertEqual(r["fecha"], "2026-12-15")

    def test_cuentas_remuneradas(self):
        c = comparacion.parse_cuentas_remuneradas("Naranja X=20:1.000.000; Ualá Plus=24,5 ;malo=x;vacio")
        self.assertEqual(c, [{"nombre": "Naranja X", "tna": 20.0, "tope": 1_000_000.0},
                             {"nombre": "Ualá Plus", "tna": 24.5, "tope": None}])

    def _bench(self):
        fci = comparacion.parse_fci(FCI_HOY, FCI_AYER, min_patrimonio=0)
        return {"plazo_fijo": {"tna_promedio": 20.0, "tna_max": 24.0, "entidad_max": "BANCO BICA S.A."},
                "inflacion": {"mensual": 1.5, "fecha": "2026-11-30"}, "fci": fci}

    def test_billeteras_y_opciones_sin_repetir(self):
        bench = self._bench()
        mapping = [("Mercado Pago", "Mercado Fondo - Clase A"), ("Inexistente", "No Existe")]
        b = comparacion.billeteras(bench, mapping, [{"nombre": "Naranja X", "tna": 20.0, "tope": 1e6}])
        self.assertEqual({x["nombre"] for x in b}, {"Mercado Pago", "Naranja X"})
        with mock.patch.dict(os.environ, {"BILLETERAS_FCI": "Mercado Pago=Mercado Fondo - Clase A",
                                          "CUENTAS_REMUNERADAS": ""}):
            ops = comparacion.opciones_30d({"1D": 30.0, "7D": None}, bench, CFG)
        nombres = [o["nombre"] for o in ops]
        self.assertIn("Caución 1D renovada", nombres)
        self.assertIn("Mercado Pago", nombres)
        self.assertNotIn("Mercado Fondo - Clase A", nombres)     # ya está como billetera
        self.assertEqual(ops, sorted(ops, key=lambda o: o["rend_30d"], reverse=True))

    def test_veredicto(self):
        bench = self._bench()
        with mock.patch.dict(os.environ, {"CUENTAS_REMUNERADAS": ""}):
            alto = comparacion.format_conviene({"1D": 35.0}, bench, CFG, monto=1_000_000)
            bajo = comparacion.format_conviene({"1D": 15.0}, bench, CFG)
        self.assertIn("En esta proyección,", alto)
        self.assertIn("$", alto)
        self.assertIn("En esta proyección rinde más", bajo)
        self.assertIn("real", alto)

    def test_cache_viejo_sin_version_se_vuelve_a_bajar(self):
        with tempfile.TemporaryDirectory() as d:
            ruta = os.path.join(d, "b.json")
            comun.write_json(ruta, {"fetched_at": comun.now_utc_iso(), "plazo_fijo": {"tna_promedio": 1}})
            nuevo = {"fetched_at": comun.now_utc_iso(), "version": comparacion.BENCH_VERSION,
                     "plazo_fijo": {"tna_promedio": 2}}
            with mock.patch.object(comparacion, "fetch_benchmarks", return_value=nuevo) as f:
                datos = comparacion.get_benchmarks(ruta)
            f.assert_called_once()
            self.assertEqual(datos["plazo_fijo"]["tna_promedio"], 2)


DOLARES = [
    {"moneda": "USD", "casa": "oficial", "compra": 1595, "venta": 1645, "fechaActualizacion": "2026-12-16T17:55:00.000Z"},
    {"moneda": "USD", "casa": "blue", "compra": 1680, "venta": 1700, "fechaActualizacion": "2026-12-16T20:55:00.000Z"},
    {"moneda": "USD", "casa": "bolsa", "compra": 1648.5, "venta": 1653.6},
    {"moneda": "USD", "casa": "rota", "compra": 1, "venta": "x"},
]


class TestDolar(unittest.TestCase):
    def test_parse_y_formato(self):
        q = dolar.parse_dolares(DOLARES)
        self.assertEqual(set(q), {"oficial", "blue", "bolsa"})
        txt = dolar.format_dolar(q, {})
        self.assertIn("<b>MEP:</b> $1.648,5 / $1.653,6", txt)
        self.assertIn("brecha +3,3%", txt)
        self.assertIn("apagado", txt)
        self.assertIn("No pude leer", dolar.format_dolar({}, {}))

    def test_saltos(self):
        q = lambda v: {"blue": {"compra": v - 20, "venta": v}, "oficial": {"compra": 1, "venta": 1645}}
        st = {}
        ev, st["dolar"] = dolar.check_saltos(q(1700), st, "2026-12-15", umbral=2.0, casas=["blue", "oficial"])
        self.assertEqual(ev, [])                                    # primera vez: sólo referencia
        ev, st["dolar"] = dolar.check_saltos(q(1720), st, "2026-12-15", umbral=2.0, casas=["blue"])
        self.assertEqual(ev, [])                                    # +1,2 %
        ev, st["dolar"] = dolar.check_saltos(q(1740), st, "2026-12-15", umbral=2.0, casas=["blue"])
        self.assertEqual([e["casa"] for e in ev], ["blue"])         # +2,35 % desde 1700
        ev, st["dolar"] = dolar.check_saltos(q(1745), st, "2026-12-15", umbral=2.0, casas=["blue"])
        self.assertEqual(ev, [])                                    # no repite el mismo salto
        # Día nuevo: la referencia es el último valor de ayer (1745).
        ev, st["dolar"] = dolar.check_saltos(q(1700), st, "2026-12-16", umbral=2.0, casas=["blue"])
        self.assertEqual(len(ev), 1)
        self.assertLess(ev[0]["cambio_pct"], 0)
        self.assertEqual(st["dolar"]["cierre"]["blue"], 1745)
        self.assertIn("⬇️ <b>Blue</b>: $1.700 (-2,58% desde $1.745)", dolar.format_saltos(ev, 2.0))

    def test_umbral_por_comando(self):
        st = {}
        self.assertEqual(dolar.apply_salto(["salto", "1,5"], st), (True, None))
        self.assertEqual(dolar.umbral_actual(st), 1.5)
        self.assertIsNotNone(dolar.apply_salto(["salto", "99"], st)[1])
        self.assertEqual(dolar.apply_salto([], st), (False, None))
        dolar.apply_salto(["salto", "reset"], st)
        self.assertEqual(dolar.umbral_actual(st), dolar.DOLAR_SALTO_PCT)


class TestComandos(unittest.TestCase):
    def test_split_calcular(self):
        terms = ["1D", "7D", "30D"]
        self.assertEqual(comandos.split_calcular(["1.000.000", "7d"], terms), (1_000_000, ["7D"], None))
        self.assertEqual(comandos.split_calcular([], terms), (None, [], None))
        self.assertIsNotNone(comandos.split_calcular(["5D"], terms)[2])
        self.assertIsNotNone(comandos.split_calcular(["mucho"], terms)[2])

    def test_handler_con_chat(self):
        vistos = []

        @comandos.con_chat
        def h(args, chat_id=None):
            vistos.append(chat_id)
            return "ok"
        upd = [{"update_id": 5, "message": {"chat": {"id": 111}, "text": "/monto 5M"}}]
        replies, off = comandos.handle_updates(upd, ["111"], {"monto": h})
        self.assertEqual((replies, off, vistos), ([("111", "ok")], 6, ["111"]))


class TestPuntaAPunta(unittest.TestCase):
    """El aviso de saltos del dólar sólo sale con DOLAR_AVISOS prendido."""

    def _correr(self, avisos):
        import simular
        original = simular.fake_get
        llamadas = {"n": 0}

        def get(url, timeout=0, **kw):
            if "dolarapi" in url:
                llamadas["n"] += 1
                if llamadas["n"] > 1:   # segunda corrida: el blue salta 5 %
                    return simular.Resp([dict(d, venta=d["venta"] * 1.05) if d["casa"] == "blue" else d
                                         for d in simular.DOLARES])
            return original(url, timeout, **kw)

        cwd = os.getcwd()
        self.addCleanup(os.chdir, cwd)
        with tempfile.TemporaryDirectory() as work, \
                mock.patch.dict(os.environ, {}), \
                mock.patch.object(simular, "fake_get", get), \
                mock.patch.object(dolar, "DOLAR_AVISOS", avisos), \
                contextlib.redirect_stdout(io.StringIO()):
            corridas = simular.escenario(work)
        return [t for _, msgs in corridas for _, t in msgs]

    def test_apagado_por_defecto(self):
        self.assertFalse(any("Salto del dólar" in t for t in self._correr(False)))

    def test_prendido(self):
        textos = self._correr(True)
        self.assertEqual(sum("Salto del dólar" in t for t in textos), 1)
        self.assertTrue(any("Calculadora" in t for t in textos))
        self.assertTrue(any("¿Conviene caucionar?" in t for t in textos))


if __name__ == "__main__":
    unittest.main()
