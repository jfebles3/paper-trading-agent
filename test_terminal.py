"""Offline tests for the Streamlit terminal, using the fake broker. Run with: python -m unittest -v"""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import streamlit as st
from streamlit.testing.v1 import AppTest

import agent
from test_agent import FakeBroker


class TerminalTests(unittest.TestCase):
    def setUp(self):
        st.cache_resource.clear()
        st.cache_data.clear()
        self.broker = FakeBroker()
        self.log = Path(tempfile.mkdtemp()) / "log.jsonl"
        for patch in (mock.patch("broker.AlpacaPaper", lambda: self.broker),
                      mock.patch.object(agent, "LOG_PATH", self.log)):
            patch.start()
            self.addCleanup(patch.stop)

    def app(self):
        at = AppTest.from_file("terminal.py", default_timeout=30).run()
        self.assertFalse(at.exception, at.exception)
        return at

    def place_button(self, at):
        return next(b for b in at.button if b.label == "Place order")

    def test_order_needs_a_reason_then_sends_and_logs(self):
        at = self.app()
        self.assertTrue(self.place_button(at).disabled)
        at.text_area[0].input("Testing a buy").run()
        self.place_button(at).click().run()
        self.assertEqual(self.broker.submitted, [("AAPL", "buy", 1)])
        entry = json.loads(self.log.read_text())
        self.assertEqual((entry["type"], entry["order_type"], entry["source"], entry["reason"], entry["status"]),
                         ("order", "market", "manual", "Testing a buy", "submitted"))
        self.assertIn("Sent: buy 1 AAPL", at.success[0].value)
        self.assertEqual(at.text_area[0].value, "")  # cleared so the same order isn't sent twice by accident
        self.assertEqual(len(at.dataframe[-1].value), 1)  # shows up in the journal

    def test_market_order_blocked_when_closed(self):
        self.broker.is_open = False
        at = self.app()
        at.text_area[0].input("why").run()
        self.assertIn("market is closed", at.error[0].value)
        self.assertTrue(self.place_button(at).disabled)

    def test_cancel_open_order(self):
        self.broker.orders = [{"id": "o1", "symbol": "AAPL", "side": "buy", "type": "limit", "qty": 2.0,
                               "limit_price": 150.0, "stop_price": None, "status": "new", "submitted_at": ""}]
        at = self.app()
        next(b for b in at.button if b.label == "Cancel").click().run()
        self.assertEqual(self.broker.orders, [])

    def test_missing_keys_shows_setup(self):
        mock.patch.stopall()  # use the real broker class, with no keys set
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch("config.load_dotenv"):
            at = AppTest.from_file("terminal.py", default_timeout=30).run()
        self.assertIn("Copy .env.example to .env", at.error[0].value)


if __name__ == "__main__":
    unittest.main()
