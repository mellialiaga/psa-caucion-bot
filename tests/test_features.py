# -*- coding: utf-8 -*-
"""Pruebas con datos simulados (no llaman a BYMA ni a Telegram)."""

import os
import sys
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import adaptativo  # noqa: E402
import agregados  # noqa: E402
import caucion_alerta as ca  # noqa: E402
import comandos  # noqa: E402
import comparacion  # noqa: E402
import resumen  # noqa: E402
import umbrales  # noqa: E402
from comun import AR_TZ  # noqa: E402


def row(ts, term, tna):
    return {"ts": ts, "timestamp": ts.isoformat(), "term": term, "tna": tna, "source": "BYMA"}


class TestParseRates(unittest.TestCase):
    def test_terms_and_tolerance(self):
        rows = [
            {"plazo": "3", "tna": "26.5"},   # viernes: el "1 día" es a 3 días
            {"plazo": 7, "tna": 27.0},
            {"plazo": 7, "tna": 27.4},
            {"plazo": 29, "tna": "0.29"},    # fracción -> 29 %
        ]
        r = ca.parse_rates(rows, [1, 7, 30])
        self.assertEqual(r["1D"], 26.5)
        self.assertAlmostEqual(r["7D"], 27.2)
        self.assertEqual(r["30D"], 29.0)

    def test_missing_term(self):
        r = ca.parse_rates([{"plazo": 1, "tna": 25}], [1, 7, 30])
        self.assertEqual(r, {"1D": 25.0, "7D": None, "30D": None})


class TestUmbrales(unittest.TestCase):
    def test_parse_env(self):
        self.assertEqual(umbrales.parse_threshold_env("1D=28, 7=27,5;30D=29.5"),
                         {"1D": 28.0, "7D": 27.0, "30D": 29.5})

    def test_cross_once_and_rearm(self):
        above, below, st = {"1D": 28.0}, {"7D": 25.0}, {}
        ev, st = umbrales.check_thresholds({"1D": 27.0, "7D": 26}, above, below, st)
        self.assertEqual(ev, [])
        ev, st = umbrales.check_thresholds({"1D": 28.2, "7D": 24.9}, above, below, st)
        self.assertEqual([(e["term"], e["kind"]) for e in ev], [("1D", "sube"), ("7D", "baja")])
        # Sigue arriba: no repite
        ev, st = umbrales.check_thresholds({"1D": 29.0, "7D": 24.0}, above, below, st)
        self.assertEqual(ev, [])
        # Baja apenas (dentro de la histéresis): no se rearma
        ev, st = umbrales.check_thresholds({"1D": 27.8, "7D": 25.2}, above, below, st)
        ev, st = umbrales.check_thresholds({"1D": 28.1, "7D": 24.8}, above, below, st)
        self.assertEqual(ev, [])
        # Baja bien y vuelve a subir: avisa de nuevo
        ev, st = umbrales.check_thresholds({"1D": 27.0, "7D": 26.0}, above, below, st)
        ev, st = umbrales.check_thresholds({"1D": 28.5, "7D": 24.0}, above, below, st)
        self.assertEqual(len(ev), 2)

    def test_threshold_change_rearms(self):
        st = {}
        ev, st = umbrales.check_thresholds({"1D": 30}, {"1D": 28}, {}, st)
        self.assertEqual(len(ev), 1)
        ev, st = umbrales.check_thresholds({"1D": 30}, {"1D": 29}, {}, st)
        self.assertEqual(len(ev), 1)

    def test_overrides(self):
        state = {"threshold_overrides": {"1D": {"sube": 31}, "30D": {"sube": None, "baja": None}}}
        above, below = umbrales.effective_thresholds({"1D": 28, "7D": 28, "30D": 28}, {}, state)
        self.assertEqual(above, {"1D": 31.0, "7D": 28})


class TestComandos(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(comandos.parse_command("/umbral@PsaBot 1D 30"), ("umbral", ["1D", "30"]))
        self.assertEqual(comandos.parse_command("hola"), (None, []))

    def test_apply_umbral(self):
        terms = ["1D", "7D", "30D"]
        st = {}
        self.assertEqual(comandos.apply_umbral(["1d", "30"], st, terms), (True, None))
        self.assertEqual(comandos.apply_umbral(["7D", "baja", "25,5"], st, terms), (True, None))
        self.assertEqual(comandos.apply_umbral(["30", "off"], st, terms), (True, None))
        self.assertEqual(st["threshold_overrides"],
                         {"1D": {"sube": 30.0}, "7D": {"baja": 25.5}, "30D": {"sube": None, "baja": None, "off": True}})
        self.assertEqual(comandos.apply_umbral(["30D", "auto"], st, terms), (True, None))
        self.assertEqual(st["threshold_overrides"]["30D"], {"sube": None, "baja": None})
        changed, err = comandos.apply_umbral(["90D", "30"], st, terms)
        self.assertFalse(changed)
        self.assertIn("No conozco", err)
        self.assertEqual(comandos.apply_umbral(["reset"], st, terms), (True, None))
        self.assertEqual(st["threshold_overrides"], {})

    def test_handle_updates_only_allowed_chats(self):
        now = datetime(2026, 12, 14, 15, 0, tzinfo=timezone.utc)
        updates = [
            {"update_id": 10, "message": {"chat": {"id": 111}, "text": "/tasa", "date": int(now.timestamp()) - 60}},
            {"update_id": 11, "message": {"chat": {"id": 999}, "text": "/tasa", "date": int(now.timestamp())}},
            {"update_id": 12, "message": {"chat": {"id": 111}, "text": "/ayuda", "date": int(now.timestamp()) - 3600}},
            {"update_id": 13, "message": {"chat": {"id": 111}, "text": "gracias"}},
        ]
        replies, off = comandos.handle_updates(
            updates, ["111"], {"tasa": lambda a: "TASA", "ayuda": lambda a: "AYUDA"}, now=now)
        self.assertEqual(off, 14)
        self.assertEqual(replies[0], ("111", "TASA"))
        self.assertEqual(len(replies), 2)
        self.assertIn("Sobre tu mensaje", replies[1][1])


class TestResumen(unittest.TestCase):
    def test_due(self):
        mon_1705 = datetime(2026, 12, 14, 17, 5, tzinfo=AR_TZ)
        self.assertTrue(resumen.summary_due(mon_1705, {}, "17:00"))
        self.assertFalse(resumen.summary_due(mon_1705, {"last_summary_date": "2026-12-14"}, "17:00"))
        self.assertFalse(resumen.summary_due(mon_1705.replace(hour=16), {}, "17:00"))
        self.assertFalse(resumen.summary_due(datetime(2026, 12, 13, 17, 5, tzinfo=AR_TZ), {}, "17:00"))

    def test_summary_vs_previous_day(self):
        fri = datetime(2026, 12, 11, 15, 0, tzinfo=timezone.utc)  # 12:00 AR
        mon = datetime(2026, 12, 14, 15, 0, tzinfo=timezone.utc)
        rows = [row(fri, "1D", 25.0), row(fri, "7D", 26.0),
                row(mon, "1D", 26.5), row(mon + timedelta(hours=1), "1D", 27.0), row(mon, "7D", 25.5)]
        text = resumen.build_summary(rows, ["1D", "7D", "30D"], "2026-12-14")
        self.assertIn("1D:</b> 27.00% TNA (+2.00 pts vs 11/12)", text)
        self.assertIn("7D:</b> 25.50% TNA (-0.50 pts vs 11/12)", text)
        self.assertIn("30D:</b> sin datos hoy", text)
        self.assertIsNone(resumen.build_summary(rows, ["1D"], "2026-12-15"))


class TestComparacion(unittest.TestCase):
    PF = [{"entidad": "A", "tnaClientes": 0.20}, {"entidad": "B", "tnaClientes": 0.24}, {"entidad": "C", "tnaClientes": 0}]
    INF = [{"fecha": "2026-09-30", "valor": 1.9}, {"fecha": "2026-10-31", "valor": 2.2}]

    def test_parse(self):
        self.assertEqual(comparacion.parse_plazo_fijo(self.PF),
                         {"tna_promedio": 22.0, "tna_max": 24.0, "entidad_max": "B", "n_bancos": 2})
        self.assertEqual(comparacion.parse_inflacion(self.INF), {"mensual": 2.2, "fecha": "2026-10-31"})

    def test_compare_and_format(self):
        bench = {"plazo_fijo": comparacion.parse_plazo_fijo(self.PF),
                 "inflacion": comparacion.parse_inflacion(self.INF)}
        cmp = comparacion.compare({"1D": 27.0, "7D": 26.0, "30D": None}, bench)
        r1 = cmp["rows"][0]
        self.assertAlmostEqual(r1["rend_30d"], 2.24, places=2)   # 27% capitalizado 30 días
        self.assertAlmostEqual(cmp["plazo_fijo_30d"], 1.81, places=2)
        self.assertGreater(r1["vs_pf"], 0)
        self.assertAlmostEqual(r1["real"], 0.04, places=2)
        self.assertIsNone(cmp["rows"][2]["rend_30d"])
        text = comparacion.format_comparison(cmp)
        self.assertIn("supera el plazo fijo promedio", text)
        self.assertIn("dato 10/2026", text)

    def test_cache_and_fallback(self):
        import tempfile

        class Resp:
            def __init__(self, data, ok=True):
                self.data, self.ok = data, ok

            def raise_for_status(self):
                if not self.ok:
                    raise RuntimeError("HTTP 500")

            def json(self):
                return self.data

        calls = []

        def good(url, timeout=0):
            calls.append(url)
            return Resp(self.PF if "plazo" in url.lower() else self.INF)

        def bad(url, timeout=0):
            calls.append(url)
            return Resp(None, ok=False)

        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "b.json")
            b1 = comparacion.get_benchmarks(path, get=good)
            self.assertEqual(b1["plazo_fijo"]["tna_promedio"], 22.0)
            n = len(calls)
            comparacion.get_benchmarks(path, get=good)
            self.assertEqual(len(calls), n)  # usa el caché
            later = datetime.now(timezone.utc) + timedelta(days=2)
            b3 = comparacion.get_benchmarks(path, get=bad, now=later)
            self.assertEqual(b3["inflacion"]["mensual"], 2.2)  # conserva el último dato bueno


class TestAgregados(unittest.TestCase):
    def test_week_and_month(self):
        base = datetime(2026, 11, 30, 15, 0, tzinfo=timezone.utc)  # lunes
        rows = [row(base + timedelta(days=i), "1D", 20 + i) for i in range(10)]
        w = agregados.aggregate(rows, "1D", "week")
        self.assertEqual([x["start"] for x in w], ["2026-11-30", "2026-12-07"])
        self.assertEqual(w[0]["avg"], 23.0)
        self.assertEqual((w[0]["min"], w[0]["max"], w[0]["close"], w[0]["n"]), (20, 26, 26, 7))
        m = agregados.aggregate(rows, "1D", "month")
        self.assertEqual([x["period"] for x in m], ["2026-11", "2026-12"])
        self.assertEqual(m[0]["n"], 1)


def history(days=30, base=25.0, wiggle=0.6, hours=(11, 12, 13, 14, 15, 16), term="1D",
            end=datetime(2026, 12, 14, 0, 0, tzinfo=AR_TZ)):
    rows = []
    for i in range(days, 0, -1):
        d = end - timedelta(days=i)
        if d.weekday() >= 5:
            continue
        for j, h in enumerate(hours):
            v = base + (wiggle if (i + j) % 2 else -wiggle)
            rows.append(row(d.replace(hour=h).astimezone(timezone.utc), term, v))
    return rows


class TestAdaptativo(unittest.TestCase):
    NOW = datetime(2026, 12, 14, 14, 10, tzinfo=AR_TZ)

    def test_normal_stats_uses_same_hours_and_excludes_today(self):
        rows = history()
        rows.append(row(self.NOW.astimezone(timezone.utc), "1D", 40.0))   # hoy: no cuenta
        st = adaptativo.normal_stats(rows, "1D", self.NOW)
        self.assertAlmostEqual(st["mean"], 25.0, delta=0.2)
        self.assertGreater(st["n"], 15)
        self.assertLess(st["n"], len(rows))            # sólo 13 a 15 hs

    def test_min_points(self):
        st = adaptativo.normal_stats(history(days=3), "1D", self.NOW)
        self.assertNotIn("mean", st)

    def test_alert_once_and_rearm(self):
        rows, state = history(), {}
        ev, state["adaptive_alerts"], b = adaptativo.check_adaptive({"1D": 25.3}, rows, ["1D"], state, self.NOW)
        self.assertEqual(ev, [])
        self.assertLess(b["1D"]["low"], 25.0)
        ev, state["adaptive_alerts"], _ = adaptativo.check_adaptive({"1D": 28.0}, rows, ["1D"], state, self.NOW)
        self.assertEqual([(e["term"], e["kind"]) for e in ev], [("1D", "sube")])
        ev, state["adaptive_alerts"], _ = adaptativo.check_adaptive({"1D": 28.5}, rows, ["1D"], state, self.NOW)
        self.assertEqual(ev, [])                       # no repite
        ev, state["adaptive_alerts"], _ = adaptativo.check_adaptive({"1D": 25.0}, rows, ["1D"], state, self.NOW)
        ev, state["adaptive_alerts"], _ = adaptativo.check_adaptive({"1D": 28.0}, rows, ["1D"], state, self.NOW)
        self.assertEqual(len(ev), 1)                   # volvió a lo normal y salió otra vez
        ev, state["adaptive_alerts"], _ = adaptativo.check_adaptive({"1D": 21.0}, rows, ["1D"], state, self.NOW)
        self.assertEqual([e["kind"] for e in ev], ["baja"])

    def test_feedback_changes_sensitivity(self):
        rows, state = history(), {}
        adaptativo.log_alert(state, "a1", [{"term": "1D", "mode": "adaptativo"}], "2026-12-14T17:10:00+00:00")
        msg = adaptativo.apply_feedback(state, "a1", "down")
        self.assertIn("fue ruido", msg)
        self.assertEqual(state["sensitivity"]["1D"], adaptativo.ADAPT_K + adaptativo.FEEDBACK_NOISE_STEP)
        self.assertIn("ya estaba marcado", adaptativo.apply_feedback(state, "a1", "up"))
        # Con más desvíos, una tasa que antes avisaba ya no avisa.
        st = adaptativo.normal_stats(rows, "1D", self.NOW)
        between = st["mean"] + (adaptativo.ADAPT_K + 0.1) * st["std"]
        ev, _, _ = adaptativo.check_adaptive({"1D": between}, rows, ["1D"], state, self.NOW)
        self.assertEqual(ev, [])
        ev, _, _ = adaptativo.check_adaptive({"1D": between}, rows, ["1D"], {}, self.NOW)
        self.assertEqual(len(ev), 1)
        # "Me sirvió" sobre la última alerta baja k, con piso.
        adaptativo.log_alert(state, "a2", [{"term": "1D", "mode": "adaptativo"}], "x")
        adaptativo.apply_feedback(state, None, "up")
        self.assertAlmostEqual(state["sensitivity"]["1D"], 2.15)
        for i in range(30):
            adaptativo.log_alert(state, f"b{i}", [{"term": "1D"}], "x")
            adaptativo.apply_feedback(state, None, "up")
        self.assertEqual(state["sensitivity"]["1D"], adaptativo.ADAPT_K_MIN)
        self.assertLessEqual(len(state["alerts_log"]), adaptativo.ALERT_LOG_MAX)

    def test_extract_feedback(self):
        upd = [
            {"update_id": 5, "callback_query": {"id": "cb1", "data": "fb:a1:down",
                                                "message": {"message_id": 77, "chat": {"id": 111}}}},
            {"update_id": 6, "callback_query": {"id": "cb2", "data": "fb:a1:down",
                                                "message": {"message_id": 78, "chat": {"id": 999}}}},
            {"update_id": 7, "callback_query": {"id": "cb3", "data": "fb:done",
                                                "message": {"message_id": 79, "chat": {"id": 111}}}},
        ]
        fb = comandos.extract_feedback(upd, ["111"])
        self.assertEqual(fb, [{"chat_id": "111", "message_id": 77, "callback_id": "cb1",
                               "alert_id": "a1", "value": "down"}])
        replies, off = comandos.handle_updates(upd, ["111"], {})
        self.assertEqual((replies, off), ([], 8))


if __name__ == "__main__":
    unittest.main()
