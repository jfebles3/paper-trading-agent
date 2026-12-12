"""Offline tests for the Streamlit terminal, using the fake broker. Run with: python -m unittest -v"""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pandas as pd
import streamlit as st
from streamlit.testing.v1 import AppTest

import agent
import coach
from test_agent import FakeBroker


class TerminalTests(unittest.TestCase):
    def setUp(self):
        st.cache_resource.clear()
        st.cache_data.clear()
        self.broker = FakeBroker()
        self.log = Path(tempfile.mkdtemp()) / "log.jsonl"
        for patch in (mock.patch("broker.AlpacaPaper", lambda: self.broker),
                      mock.patch.object(agent, "LOG_PATH", self.log),
                      mock.patch("coach.status", return_value=(True, "Ready (Claude Pro)."))):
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

    def test_explain_chart_asks_coach_and_keeps_answer(self):
        with mock.patch("coach.ask", return_value="Price is above both averages.") as ask:
            at = self.app()
            next(b for b in at.button if b.label == "Explain this chart").click().run()
            self.assertIn("AAPL daily chart", ask.call_args.args[0])
            self.assertIn("Price is above both averages.", [m.value for m in at.text])
            at.text_area[0].input("still there?").run()  # any other click reruns the page
            self.assertIn("Price is above both averages.", [m.value for m in at.text])

    def test_coach_error_is_shown_not_crashing(self):
        with mock.patch("coach.ask", side_effect=coach.CoachError("Log in once")):
            at = self.app()
            next(b for b in at.button if b.label == "Ask the coach about this trade").click().run()
        self.assertFalse(at.exception)
        self.assertIn("Coach unavailable: Log in once", at.error[0].value)

    def test_off_topic_is_refused_and_logged(self):
        with mock.patch("coach.ask", side_effect=coach.OffTopic(coach.OFF_TOPIC)):
            at = self.app()
            next(b for b in at.button if b.label == "Explain this chart").click().run()
        self.assertEqual(at.warning[0].value, coach.OFF_TOPIC)
        entry = json.loads(self.log.read_text())
        self.assertEqual((entry["type"], entry["button"]), ("coach_refusal", "Explain this chart"))
        self.assertIn("AAPL daily chart", entry["prompt"])

    def test_intraday_chart_and_signal(self):
        at = self.app()
        self.assertTrue(any("Signal:" in m.value for m in at.markdown))
        with mock.patch("coach.ask", return_value="ok") as ask:
            next(r for r in at.radio if r.label == "Chart").set_value("5 min").run()
            self.assertFalse(at.exception, at.exception)
            next(b for b in at.button if b.label == "Explain this chart").click().run()
        self.assertIn("AAPL 5-minute chart", ask.call_args.args[0])
        self.assertIn("a day trader", ask.call_args.args[0])

    def test_chart_choices(self):
        at = self.app()
        self.assertTrue(any("Likely range" in m.value for m in at.markdown))
        at.multiselect[0].set_value([]).run()  # plain candles
        self.assertFalse(at.exception, at.exception)
        self.assertFalse(any("dashed green lines" in m.value or "(shaded cone)" in m.value for m in at.markdown))
        next(r for r in at.radio if r.label == "Chart").set_value("5 min").run()
        self.assertIn("VWAP", at.multiselect[0].value)
        self.assertNotIn("Candle patterns", at.multiselect[0].options)  # beginner view keeps it short
        self.assertEqual(len(at.get("vega_lite_chart")), 3)  # no MACD panel
        at.toggle[0].set_value(True).run()
        self.assertIn("Candle patterns", at.multiselect[0].options)
        self.assertEqual(len(at.get("vega_lite_chart")), 4)

    def test_ai_suggestion_draws_and_fills_ticket_without_sending(self):
        idea = {"action": "buy", "entry": 199.5, "stop": 195.0, "target": 210.0, "confidence": "medium",
                "answer": "Uptrend above the averages."}
        with mock.patch("coach.suggest", return_value=idea) as suggest:
            at = self.app()
            compare = lambda: next(b for b in at.button if b.label == "Compare with the AI")  # noqa: E731
            self.assertTrue(compare().disabled)  # your call comes first
            next(r for r in at.radio if r.label == "Your call").set_value("wait").run()
            next(t for t in at.text_input if t.label == "Why?").input("RSI is flat").run()
            compare().click().run()
        self.assertFalse(at.exception, at.exception)
        prompt = suggest.call_args.args[0]
        self.assertIn("swing trader", prompt)
        self.assertNotIn("RSI is flat", prompt)
        self.assertNotIn("My own call", prompt)
        self.assertTrue(any("You: **:gray[WAIT]** · AI: **:green[BUY]**" in m.value and "1 : 2.3" in m.value
                            for m in at.markdown))
        call = json.loads(self.log.read_text().splitlines()[0])
        self.assertEqual((call["type"], call["mine"], call["ai"], call["entry"]), ("call", "wait", "buy", 199.5))
        with mock.patch("coach.ask", return_value="RSI is 55 and rising, not flat.") as ask:
            next(b for b in at.button if b.label == "Critique my reasoning").click().run()
        self.assertIn("<learner_text>RSI is flat</learner_text>", ask.call_args.args[0])  # your reason only goes here
        self.assertIn("independent read was: buy", ask.call_args.args[0])
        self.assertTrue(any("not flat" in t.value for t in at.text))
        next(b for b in at.button if b.label == "Fill the order ticket").click().run()
        number = {n.label: n.value for n in at.number_input}
        self.assertEqual((number["Limit price ($)"], number["Stop price ($)"], number["Take-profit price ($)"]),
                         (199.5, 195.0, 210.0))
        self.assertEqual(number["Shares"], 50)  # $100,000 x 10% cap / $199.50, under the 1% risk size of 222
        self.assertEqual(self.broker.submitted, [])  # filling never sends
        at.text_area[0].input("Agree: trend up").run()
        self.place_button(at).click().run()
        self.assertEqual(self.broker.submitted, [("AAPL", "buy", 50)])
        self.assertEqual(next(n for n in at.number_input if n.label == "Shares").value, 1)  # ticket resets
        self.assertTrue(any("agreed with the AI on 0 of 1" in c.value for c in at.caption))  # journal tab

    def test_reason_box_is_capped(self):
        self.assertEqual(self.app().text_area[0].max_chars, coach.MAX_TEXT_CHARS)

    def test_review_trade_from_journal(self):
        self.log.write_text(json.dumps({"type": "order", "time": "2026-12-01T15:00:00+00:00", "source": "manual",
                                        "symbol": "MSFT", "side": "buy", "qty": 2, "price": 200.0,
                                        "status": "submitted", "reason": "uptrend"}) + "\n")
        with mock.patch("coach.ask", return_value="Good plan.") as ask:
            at = self.app()
            next(b for b in at.button if b.label == "Review this trade").click().run()
        self.assertIn("My reason at the time: <learner_text>uptrend</learner_text>", ask.call_args.args[0])
        self.assertIn("Days since: 5.", ask.call_args.args[0])

    def test_lab_without_broker(self):
        with mock.patch("broker.AlpacaPaper", side_effect=RuntimeError("offline")):
            at = self.app()
            next(b for b in at.button if b.label == "Open strategy lab").click().run()
            self.assertFalse(at.exception, at.exception)
            self.assertEqual(at.title[0].value, "Strategy lab")
            self.assertEqual(at.metric[2].value, "16")
            for value in ("5 minutes", "15 minutes"):
                at.radio[0].set_value(value).run()
                self.assertFalse(at.exception, at.exception)
            self.assertEqual(at.metric[2].value, "32")
            at.button[0].click().run()
            self.assertIn("Welcome", at.title[0].value)

    def test_manual_model_has_no_side_effects(self):
        at = self.app()
        next(r for r in at.radio if r.label == "Your call").set_value("wait").run()
        next(t for t in at.text_input if t.label == "Why?").input("No clear trend").run()
        idea = dict(on_topic=True, confidence="low", answer="Hold", action="wait",
                    entry=None, stop=None, target=None)
        next(t for t in at.text_input if t.label == "Paste the JSON reply").input(json.dumps(idea)).run()
        with mock.patch("coach.suggest") as suggest:
            next(b for b in at.button if b.label == "Check pasted idea").click().run()
            suggest.assert_not_called()
        self.assertFalse(at.exception, at.exception)
        self.assertFalse(self.broker.submitted)
        self.assertEqual(json.loads(self.log.read_text())["provider"], "pasted")

    def test_missing_keys_shows_setup(self):
        mock.patch.stopall()  # use the real broker class, with no keys set
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch("config.load_dotenv"):
            at = AppTest.from_file("terminal.py", default_timeout=30).run()
        self.assertIn("Copy .env.example to .env", at.code[0].value)  # the details, under the welcome
        self.assertEqual(at.title[0].value, "Welcome to your paper trading terminal")

    def test_setup_form_checks_keys_then_saves_them(self):
        def alpaca():
            if os.environ.get("ALPACA_API_KEY_ID") != "good":
                raise RuntimeError("Alpaca returned 401: unauthorized.")
            return self.broker
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch("config.load_dotenv"), \
                mock.patch("broker.AlpacaPaper", alpaca), mock.patch("config.save_env") as save:
            at = AppTest.from_file("terminal.py", default_timeout=30).run()
            at.text_input[0].input("bad")
            at.text_input[1].input("secret")
            at.button[0].click().run()
            self.assertIn("didn't accept these keys", at.error[0].value)
            save.assert_not_called()
            at.text_input[0].input("good")
            at.button[0].click().run()
            save.assert_called_once_with({"ALPACA_API_KEY_ID": "good", "ALPACA_API_SECRET_KEY": "secret"})
            self.assertFalse(at.exception, at.exception)
            self.assertEqual(at.tabs[0].label, "Trade")  # connected: the terminal shows


if __name__ == "__main__":
    unittest.main()
