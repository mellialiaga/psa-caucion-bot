import unittest
from datetime import datetime, timedelta, timezone

from vigencia import decision_rates


class Vigencia(unittest.TestCase):
    def test_only_current_exact_term(self):
        now = datetime(2026, 12, 18, 19, 10, tzinfo=timezone.utc)
        stamp = now.isoformat()
        obs = {"1D": {"timestamp": stamp, "tna": 22.2},
               "7D": {"timestamp": (now - timedelta(minutes=5)).isoformat(), "tna": 28},
               "30D": {"timestamp": stamp, "tna": 26}}
        self.assertEqual(decision_rates(obs, {"30D": 31}, stamp, now), {"1D": 22.2})
        self.assertEqual(decision_rates(obs, {}, stamp, now + timedelta(minutes=25)), {})
        self.assertEqual(decision_rates(obs, {}, stamp, now - timedelta(seconds=1)), {})
        self.assertEqual(decision_rates(obs, {}, stamp, now.replace(hour=20)), {})
        self.assertEqual(decision_rates(obs, {}, stamp, now + timedelta(days=1)), {})


class Telegram(unittest.TestCase):
    def test_rejects_missing_rates_even_with_benchmarks(self):
        from unittest.mock import patch

        import caucion_alerta as bot

        now = datetime(2026, 12, 18, 19, 10, tzinfo=timezone.utc)
        # Hay una tasa recién leída, pero el instrumento vence en 3 días.
        stamp = now.isoformat()
        observed = {"1D": {"timestamp": stamp, "tna": 22.2}}
        users = [{"chat_id": "101"}]
        commands = ("/comparar", "/calcular 1000000")
        updates = [{"update_id": i, "message": {"chat": {"id": 101}, "text": cmd}}
                   for i, cmd in enumerate(commands, 1)]
        with patch.object(bot, "now_utc", return_value=now), \
             patch.object(bot.comandos, "fetch_updates", return_value=updates), \
             patch.object(bot, "send_telegram", return_value=True) as send:
            bot.process_commands({}, users, observed, None, [], None, stamp, {"1D": 3},
                                 bench={"plazo_fijo": {"tna_promedio": 19}})
        self.assertEqual(send.call_count, 2)
        for call in send.call_args_list:
            self.assertIn("No se emite una comparación", call.args[2])
            self.assertNotIn("Conviene caucionar", call.args[2])

    def test_daily_summary_uses_cost_profile_for_each_recipient(self):
        from unittest.mock import patch

        import caucion_alerta as bot

        users = [{"chat_id": "101"}, {"chat_id": "202"}]
        state = {"comisiones_por_chat": {"101": {"broker": "bullmarket"}, "202": {"anual": 2.0}}}
        with patch.object(bot, "today_summary_text", return_value="Tasas del día"), \
             patch.object(bot, "send_telegram", return_value=True) as send:
            bot.send_daily_summary(state, users, [], None, today="2026-12-18",
                                   bench={"plazo_fijo": {"tna_promedio": 19}}, decision={"1D": 22.2})
        self.assertEqual(send.call_count, 2)
        delivered = {str(call.args[1]): call.args[2] for call in send.call_args_list}
        self.assertIn("Bull Market", delivered["101"])
        self.assertIn("2,00% anual", delivered["202"])
        self.assertIn("Proyección neta", delivered["101"])
