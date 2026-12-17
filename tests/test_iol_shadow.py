import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "iol_shadow.py"


class IolShadowTests(unittest.TestCase):
    def setUp(self):
        self.byma = {"quality": "ok", "kpis": {"source": "BYMA",
            "last_7d": 24.1, "observed_terms": {"7D": 6},
            "as_of": {"7D": "2026-12-16T18:01:00Z"}}}
        self.iol = {"currency": "ARS", "term_days": 7, "quotes": {
            "error": None, "meta": {"status_code": 200, "timestamp": "2026-12-16T18:02:00Z",
                "trace_id": "synthetic-not-for-output"},
            "data": [{"position": 1, "bid": {"rate": 23.9, "amount": 10},
                      "ask": {"rate": 24.2, "amount": 15}}]}}

    def run_cli(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            byma, iol = root / "byma.json", root / "iol.json"
            byma.write_text(json.dumps(self.byma))
            iol.write_text(json.dumps(self.iol))
            return subprocess.run([sys.executable, str(SCRIPT), "--byma", str(byma),
                "--iol", str(iol), "--term", "7"], capture_output=True, text=True)

    def test_compares_without_implying_parity_or_leaking_metadata(self):
        process = self.run_cli()
        self.assertEqual(process.returncode, 0, process.stderr)
        result = json.loads(process.stdout)
        self.assertFalse(result["eligible_as_fallback"])
        self.assertFalse(result["duration_matches"])
        self.assertEqual(result["timestamps_gap_seconds"], 60)
        self.assertEqual(result["iol_book_ask_tna"], 24.2)
        self.assertNotIn("synthetic-not-for-output", process.stdout)

    def test_provider_error_fails_closed(self):
        self.iol["quotes"]["error"] = {"message": "private response"}
        process = self.run_cli()
        self.assertEqual(process.returncode, 2)
        self.assertEqual(process.stdout, "")
        self.assertNotIn("private response", process.stderr)

    def test_wrong_currency_and_term_fail_closed(self):
        for attr, value in (("currency", "USD"), ("term_days", 6)):
            with self.subTest(attr=attr):
                old, self.iol[attr] = self.iol[attr], value
                self.assertEqual(self.run_cli().returncode, 2)
                self.iol[attr] = old

    def test_empty_book_has_no_rate(self):
        self.iol["quotes"]["data"] = []
        result = json.loads(self.run_cli().stdout)
        self.assertIsNone(result["iol_book_bid_tna"])
        self.assertIsNone(result["iol_book_ask_tna"])
