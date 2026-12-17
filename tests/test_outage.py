"""Source outages must not leave the dashboard stuck or publish fake rates."""
import contextlib
import io
import json
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

import caucion_alerta as ca
from comun import AR_TZ, fijar_reloj

NOW = datetime(2026, 12, 17, 16, 7, tzinfo=AR_TZ)
TODAY = NOW.date().isoformat()
PAST = NOW.replace(hour=13, minute=10)
ROW = {"term": "1D", "tna": 12.5, "ts": PAST,
       "timestamp": PAST.isoformat(), "source": "BYMA"}


class SourceOutage(unittest.TestCase):
    def setUp(self):
        fijar_reloj(NOW)
        self.addCleanup(fijar_reloj)

    def test_save_status_and_state_without_current_rates_or_market_alerts(self):
        for actions in (True, False):
            with self.subTest(actions=actions), tempfile.TemporaryDirectory() as tmp:
                state = {}
                path = Path(tmp) / "dashboard.json"
                sent = MagicMock(return_value=True)
                saved = MagicMock()
                rows = MagicMock(return_value=0)
                with patch.multiple(ca, DATA_DIR=tmp, DASHBOARD_JSON=str(path),
                                    SUMMARY_AFTER_AR="15:50", SUMMARY_BEFORE_AR="17:00",
                                    DAILY_SUMMARY=True, TG_BOT_TOKEN="dummy", COMMANDS_ENABLED=False,
                                    BENCHMARKS_ENABLED=False, ADAPTIVE_ENABLED=False,
                                    load_state=lambda: state, save_state=saved,
                                    read_market=lambda: (dict.fromkeys(ca.TERMS), "error", {}),
                                    load_history=lambda: [ROW], append_history=rows,
                                    get_users=lambda: [{"chat_id": "1"}], send_telegram=sent), \
                     patch.object(ca.dolar, "DOLAR_ENABLED", False), \
                     patch.dict(os.environ, {"GITHUB_ACTIONS": str(actions).lower()}), \
                     contextlib.redirect_stdout(io.StringIO()) as stdout:
                    if actions:
                        ca.main()
                        self.assertIn("::warning title=BYMA no disponible::", stdout.getvalue())
                    else:
                        with self.assertRaises(SystemExit) as ex:
                            ca.main()
                        self.assertEqual(ex.exception.code, 1)
                dashboard = json.loads(path.read_text())
                self.assertEqual(dashboard["quality"], "error")
                self.assertIsNone(dashboard["kpis"]["last_1d"])
                self.assertEqual(dashboard["kpis"]["updated_at"], PAST.isoformat())
                self.assertNotEqual(dashboard["kpis"]["checked_at"], PAST.isoformat())
                rows.assert_called_once_with([])
                saved.assert_called_once_with(state)
                sent.assert_called_once()
                alert = sent.call_args.args[2]
                self.assertIn("BYMA no respondió", alert)
                self.assertIn("13:10", alert)
                self.assertNotIn("12.5", alert)
                self.assertNotIn("last_summary_date", state)

    def test_outage_retries_only_failed_chat_and_can_follow_with_real_summary(self):
        users = [{"chat_id": x} for x in ("1", "2", "3")]
        state = {"summary_delivered": {"date": TODAY, "chats": ["3"]}}
        with patch.object(ca, "send_telegram", side_effect=[True, False, True]) as send:
            ca.send_source_outage_notice(state, users, [ROW], TODAY)
            ca.send_source_outage_notice(state, users, [ROW], TODAY)
            ca.send_source_outage_notice(state, users, [ROW], TODAY)
            self.assertEqual([call.args[1] for call in send.call_args_list], ["1", "2", "2"])
        with patch.object(ca, "send_telegram", return_value=True) as send:
            ca.send_daily_summary(state, users, [ROW], None, today=TODAY)
            self.assertEqual([call.args[1] for call in send.call_args_list], ["1", "2"])
        self.assertEqual(state["last_summary_date"], TODAY)

    def test_cutoff(self):
        def due(h, m):
            return ca.resumen.summary_due(NOW.replace(hour=h, minute=m), {}, "15:50", "17:00")
        for h, m, expected in [(15, 49, False), (15, 50, True), (16, 59, True), (17, 0, False), (17, 10, False)]:
            self.assertEqual(due(h, m), expected)
