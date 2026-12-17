import unittest
from unittest.mock import patch

import adaptativo
import caucion_alerta as bot


DASHBOARD_LINK = '<a href="https://mellialiaga.github.io/ars-repo-rate-alerts/">Ver tablero de cauciones</a>'


class DashboardLinkTests(unittest.TestCase):
    def test_automatic_report_preserves_feedback_buttons(self):
        keyboard = adaptativo.feedback_keyboard("demo")
        with patch.object(bot, "send_telegram", return_value=True) as send:
            result = bot.broadcast([{"chat_id": "101"}], lambda u: "<b>Reporte</b>", keyboard)
        self.assertEqual(result, {"101": True})
        self.assertIn("<b>Reporte</b>", send.call_args.args[2])
        self.assertEqual(send.call_args.args[2].count(DASHBOARD_LINK), 1)
        self.assertEqual(send.call_args.args[3], keyboard)

    def test_summary_command_includes_link_but_help_does_not(self):
        updates = [
            {"update_id": n, "message": {"chat": {"id": 101}, "text": command}}
            for n, command in enumerate(("/resumen", "/ayuda"), start=1)
        ]
        with patch.object(bot.comandos, "fetch_updates", return_value=updates), \
             patch.object(bot, "today_summary_text", return_value="Resumen de prueba"), \
             patch.object(bot, "send_telegram", return_value=True) as send:
            bot.process_commands({}, [{"chat_id": "101"}], {}, None, [], None)
        texts = [call.args[2] for call in send.call_args_list]
        self.assertEqual(len(texts), 2)
        self.assertIn(DASHBOARD_LINK, texts[0])
        self.assertNotIn(DASHBOARD_LINK, texts[1])
