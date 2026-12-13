# -*- coding: utf-8 -*-
"""
Pruebas de confiabilidad (PSA-01 a PSA-06; PSA-08 en test_reloj.py del informe del 13/12/2026).
Todo con dobles: no se llama a BYMA ni a Telegram, y el reloj es fijo.
"""

import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import caucion_alerta as ca  # noqa: E402
import comandos  # noqa: E402
from comun import AR_TZ  # noqa: E402

UTC = timezone.utc


def row(ts, term, tna, source="BYMA"):
    return {"ts": ts, "timestamp": ts.isoformat(), "term": term, "tna": tna, "source": source}


class TestCalidadDeLectura(unittest.TestCase):
    """PSA-01: error, vacío, parcial y vigente son estados distintos."""

    def test_timeouts_are_error_not_no_data(self):
        def boom(_s):
            raise TimeoutError("read timed out")
        rows, err = ca.fetch_byma_cauciones_with_retry(None, max_retries=3, fetch=boom, wait=0)
        self.assertEqual(rows, [])
        self.assertIn("TimeoutError", err)
        self.assertEqual(ca.classify_quality({"1D": None, "7D": None}, err), "error")

    def test_empty_200_is_no_data(self):
        rows, err = ca.fetch_byma_cauciones_with_retry(None, max_retries=2, fetch=lambda s: [], wait=0)
        self.assertEqual((rows, err), ([], None))
        self.assertEqual(ca.classify_quality({"1D": None, "7D": None}, err), "no_data")

    def test_partial_and_ok(self):
        self.assertEqual(ca.classify_quality({"1D": 30.0, "7D": None}), "partial")
        self.assertEqual(ca.classify_quality({"1D": 30.0, "7D": 31.0}), "ok")

    def test_recovers_after_a_failure(self):
        calls = iter([TimeoutError("x"), [{"plazo": 1, "tna": 30}]])

        def flaky(_s):
            v = next(calls)
            if isinstance(v, Exception):
                raise v
            return v
        rows, err = ca.fetch_byma_cauciones_with_retry(None, max_retries=3, fetch=flaky, wait=0)
        self.assertEqual(len(rows), 1)
        self.assertIsNone(err)


class TestHoraDelDato(unittest.TestCase):
    """PSA-01: la hora mostrada es la de la observación, no la de la corrida."""

    def setUp(self):
        self.friday = datetime(2026, 12, 11, 19, 50, tzinfo=UTC)   # vie 16:50 AR
        self.monday_run = datetime(2026, 12, 14, 13, 0, tzinfo=UTC)  # lun 10:00 AR
        self.rows = [row(self.friday, "1D", 30.0), row(self.friday, "7D", 31.0)]

    def test_dashboard_updated_at_is_observation_time(self):
        with mock.patch.object(ca, "now_utc_iso", return_value=self.monday_run.isoformat()):
            d = ca.build_dashboard({"1D": None, "7D": None, "30D": None}, self.rows, "error")
        self.assertEqual(d["kpis"]["updated_at"], self.friday.isoformat())
        self.assertEqual(d["kpis"]["checked_at"], self.monday_run.isoformat())
        self.assertEqual(d["kpis"]["quality"], "error")
        self.assertEqual(d["kpis"]["as_of"]["1D"], self.friday.isoformat())

    def test_tasa_shows_date_of_old_value(self):
        as_of = {"1D": self.friday.astimezone(AR_TZ), "7D": self.friday.astimezone(AR_TZ)}
        txt = comandos.format_tasa({"1D": 30.0, "7D": 31.0}, "N/A", "10:00",
                                   as_of=as_of, current_iso=self.monday_run.isoformat())
        self.assertIn("dato del 11/12 16:50", txt)
        self.assertIn("No hay lectura nueva", txt)
        self.assertNotIn("[N/A]", txt)

    def test_tasa_current_value_has_no_date(self):
        now = self.monday_run
        as_of = {"1D": now.astimezone(AR_TZ)}
        txt = comandos.format_tasa({"1D": 30.0}, "BUENA", "10:00", as_of=as_of, current_iso=now.isoformat())
        self.assertNotIn("dato del", txt)
        self.assertIn("[BUENA]", txt)


class TestTLS(unittest.TestCase):
    """PSA-02: las dos llamadas a BYMA validan el certificado."""

    def test_both_calls_verify(self):
        seen = []

        class Sess:
            headers = {}

            def get(self, url, **kw):
                seen.append(kw.get("verify"))

            def post(self, url, **kw):
                seen.append(kw.get("verify"))

                class R:
                    def raise_for_status(self):
                        pass

                    def json(self):
                        return []
                return R()

        with mock.patch.object(ca.requests, "Session", return_value=Sess()):
            s = ca.make_byma_session()
            ca.fetch_byma_cauciones(s)
        self.assertEqual(len(seen), 2)
        self.assertTrue(all(v is not False and v is not None for v in seen))

    def test_invalid_certificate_is_error_without_sample(self):
        import requests

        def bad(_s):
            raise requests.exceptions.SSLError("certificate verify failed")
        rows, err = ca.fetch_byma_cauciones_with_retry(None, max_retries=1, fetch=bad, wait=0)
        self.assertEqual(rows, [])
        self.assertEqual(ca.classify_quality({"1D": None}, err), "error")


class TestSpread(unittest.TestCase):
    """PSA-03: un spread por instante, sin mezclar momentos."""

    def setUp(self):
        self.t1 = datetime(2026, 12, 14, 14, 0, tzinfo=UTC)
        self.t2 = self.t1 + timedelta(minutes=10)

    def test_two_batches_two_spreads(self):
        rows = [row(self.t1, "1D", 30), row(self.t1, "7D", 35), row(self.t1, "30D", 36),
                row(self.t2, "1D", 32), row(self.t2, "7D", 39), row(self.t2, "30D", 40)]
        self.assertEqual([p["v"] for p in ca.spread_series(rows)], [5, 7])

    def test_order_of_terms_does_not_matter(self):
        rows = [row(self.t1, "7D", 35), row(self.t1, "30D", 36), row(self.t1, "1D", 30),
                row(self.t2, "30D", 40), row(self.t2, "1D", 32), row(self.t2, "7D", 39)]
        self.assertEqual([p["v"] for p in ca.spread_series(rows)], [5, 7])

    def test_batch_missing_a_term_does_not_inherit(self):
        rows = [row(self.t1, "1D", 30), row(self.t1, "7D", 35), row(self.t2, "1D", 32)]
        self.assertEqual([p["v"] for p in ca.spread_series(rows)], [5])


class TestPlazoYBandas(unittest.TestCase):
    """PSA-04: plazo real visible y una lectura sin 1D no dispara cambio de banda."""

    def test_observed_term_is_reported(self):
        obs = {}
        rates = ca.parse_rates([{"plazo": 3, "tna": 30}, {"plazo": 7, "tna": 31}], [1, 7], observed=obs)
        self.assertEqual(rates["1D"], 30)
        self.assertEqual(obs, {"1D": 3, "7D": 7})
        self.assertEqual(ca.term_note("1D", obs), " (plazo 3 días)")
        self.assertEqual(ca.term_note("7D", obs), "")

    def test_na_band_does_not_notify(self):
        for band in ("N/A", "SIN_HISTORICO"):
            notify, _ = ca.should_notify(band, {"last_band": "BUENA"})
            self.assertFalse(notify)

    def test_real_transition_still_notifies(self):
        notify, why = ca.should_notify("EXCELENTE", {"last_band": "BUENA"})
        self.assertTrue(notify)
        self.assertIn("BUENA -> EXCELENTE", why)


class TestEntregas(unittest.TestCase):
    """PSA-05: el estado sólo avanza con lo que Telegram confirmó."""

    USERS = [{"name": "A", "chat_id": "1"}, {"name": "B", "chat_id": "2"}]

    def test_broadcast_returns_per_recipient(self):
        with mock.patch.object(ca, "send_telegram", side_effect=lambda tok, chat, *a, **k: chat == "1"):
            res = ca.broadcast(self.USERS, lambda u: "hola")
        self.assertEqual(res, {"1": True, "2": False})

    def test_summary_rejected_everywhere_is_not_marked_sent(self):
        state = {}
        with mock.patch.object(ca, "today_summary_text", return_value="cierre"), \
                mock.patch.object(ca, "send_telegram", return_value=False):
            ca.send_daily_summary(state, self.USERS, [], None, today="2026-12-14")
        self.assertNotEqual(state.get("last_summary_date"), "2026-12-14")

    def test_summary_retries_only_the_rejected_recipient(self):
        state = {}
        with mock.patch.object(ca, "today_summary_text", return_value="cierre"), \
                mock.patch.object(ca, "send_telegram", side_effect=lambda tok, chat, *a, **k: chat == "1"):
            ca.send_daily_summary(state, self.USERS, [], None, today="2026-12-14")
        self.assertEqual(state["summary_delivered"]["chats"], ["1"])
        self.assertNotIn("last_summary_date", state)

        sent_to = []

        def ok(tok, chat, *a, **k):
            sent_to.append(chat)
            return True
        with mock.patch.object(ca, "today_summary_text", return_value="cierre"), \
                mock.patch.object(ca, "send_telegram", side_effect=ok):
            ca.send_daily_summary(state, self.USERS, [], None, today="2026-12-14")
        self.assertEqual(sent_to, ["2"])
        self.assertEqual(state["last_summary_date"], "2026-12-14")


class TestComandosUnaVez(unittest.TestCase):
    """PSA-06: el cursor se guarda con el efecto y no se confirma antes."""

    def test_offset_not_acknowledged_before_saving(self):
        updates = [{"update_id": 7, "message": {"chat": {"id": 1}, "text": "/umbral 1D 30"}}]
        calls = []

        def fetch(token, offset=None, get=None):
            calls.append(offset)
            return updates if offset is None else []

        state = {}
        with mock.patch.object(ca, "TG_BOT_TOKEN", "t"), \
                mock.patch.object(ca.comandos, "fetch_updates", side_effect=fetch), \
                mock.patch.object(ca, "send_telegram", return_value=True):
            ca.process_commands(state, [{"chat_id": "1"}], {t: None for t in ca.TERMS},
                                "N/A", [], None, datetime.now(UTC).isoformat())
        # Una sola lectura (sin offset): no se confirmó a Telegram el 8 antes de guardar.
        self.assertEqual(calls, [None])
        self.assertEqual(state["tg_update_offset"], 8)
        self.assertEqual(state["threshold_overrides"]["1D"]["sube"], 30.0)

    def test_replay_after_lost_save_applies_once(self):
        """Si el guardado se pierde, la próxima corrida parte del estado anterior."""
        updates = [{"update_id": 7, "message": {"chat": {"id": 1}, "text": "/umbral 1D 30"}}]
        with tempfile.TemporaryDirectory():
            for _ in range(2):  # dos corridas sobre el mismo estado persistido (vacío)
                state = {}
                with mock.patch.object(ca, "TG_BOT_TOKEN", "t"), \
                        mock.patch.object(ca.comandos, "fetch_updates", return_value=updates), \
                        mock.patch.object(ca, "send_telegram", return_value=True):
                    ca.process_commands(state, [{"chat_id": "1"}], {t: None for t in ca.TERMS},
                                        "N/A", [], None, datetime.now(UTC).isoformat())
                self.assertEqual(state["threshold_overrides"], {"1D": {"sube": 30.0}})


if __name__ == "__main__":
    unittest.main()
