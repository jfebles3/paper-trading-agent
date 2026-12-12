"""Regression and simulation tests, entirely offline."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import numpy as np
import pandas as pd

import agent
import broker
import coach
import execution
import indicators
import intraday
import providers
import research
from test_agent import ACCOUNT, FakeBroker, check, order


class Safety(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "events.jsonl"
        self.b = FakeBroker()

    def session(self, dry=False):
        return agent.Session(self.b, dry, self.path)

    def test_timeout_persists_until_broker_confirmation(self):
        self.b.submit_order = mock.Mock(side_effect=TimeoutError())
        unknown = self.session().propose_order(order())
        self.assertEqual(unknown["status"], "unknown")
        self.b.lookup = mock.Mock(side_effect=OSError("offline"))
        self.assertTrue(execution.sync(self.b, self.path))
        self.assertEqual(self.session().propose_order(order())["status"], "blocked")
        self.b.submit_order.assert_called_once()
        self.b.lookup = mock.Mock(return_value={"order_id": "123", "broker_status": "filled",
                                                "filled_qty": 10, "filled_price": 201.5})
        self.assertEqual(execution.sync(self.b, self.path), [])
        self.b.lookup.assert_called_once_with(unknown["client_order_id"])
        records, errors = execution.journal(self.path, "order")
        self.assertEqual((errors, len(records), records[0]["filled_price"]), (0, 2, 201.5))
        execution.sync(self.b, self.path)
        self.b.lookup.assert_called_once()

    def test_order_alpaca_never_received_clears_after_a_wait(self):
        self.b.submit_order = mock.Mock(side_effect=TimeoutError())
        self.assertEqual(self.session().propose_order(order())["status"], "unknown")
        self.b.lookup = mock.Mock(side_effect=broker.NotFound("Alpaca returned 404"))
        self.assertIn("not at Alpaca yet", execution.sync(self.b, self.path)[0])  # could still be in flight
        self.assertEqual(self.session().propose_order(order())["status"], "blocked")
        with mock.patch.object(execution, "NOT_SENT_AFTER", 0):
            self.assertEqual(execution.sync(self.b, self.path), [])
        self.b.submit_order = mock.Mock(return_value={"order_id": "9", "broker_status": "new"})
        self.assertEqual(self.session().propose_order(order())["status"], "submitted")
        statuses = [e["status"] for e in execution.journal(self.path, "order")[0]]
        self.assertIn("not_sent", statuses)

    def test_unknown_receipt_and_restart(self):
        self.b.submit_order = mock.Mock(return_value={})
        self.assertEqual(self.session().propose_order(order())["status"], "unknown")
        self.assertEqual(self.session().propose_order(order(symbol="MSFT"))["status"], "blocked")
        self.b.submit_order.assert_called_once()

    def test_rejected_is_distinct(self):
        self.b.submit_order = mock.Mock(side_effect=broker.Rejected("bad price"))
        self.assertEqual(self.session().propose_order(order())["status"], "rejected")

    def test_reserved_simulated_orders(self):
        s = self.session(True)
        self.assertEqual(s.propose_order(order(qty=45))["status"], "dry_run")
        self.assertEqual(s.propose_order(order())["status"], "blocked")
        self.b.account = lambda: {**ACCOUNT, "buying_power": 9500.}
        self.assertEqual(s.propose_order(order(symbol="MSFT"))["status"], "blocked")
        self.assertFalse(self.b.submitted)

    def test_no_double_simulated_sell(self):
        self.b.positions = lambda: {"AAPL": {"qty": 15}}
        s = self.session(True)
        self.assertEqual(s.propose_order(order(side="sell"))["status"], "dry_run")
        self.assertEqual(s.propose_order(order(side="sell"))["status"], "blocked")

    def test_boundaries(self):
        self.assertTrue(check(account={**ACCOUNT, "equity": 98000.}))
        self.assertTrue(check(price=float("nan")))
        self.assertTrue(check(qty=True))
        self.assertTrue(check(account={**ACCOUNT, "buying_power": float("inf")}))
        self.assertTrue(check(stop_loss=.004))
        self.assertTrue(check(open_orders=[{"symbol": "AAPL", "side": "buy", "qty": -1}]))
        self.assertTrue(check(qty=3, account={**ACCOUNT, "equity": 5000., "last_equity": 5000.}))

    def test_stale_buy_quote(self):
        b = object.__new__(broker.AlpacaPaper)
        b._call = lambda *a: {"trade": {"p": 20, "t": "2001-01-01T00:00:00Z"}}
        with self.assertRaises(ValueError):
            b.latest_price("AAPL", require_recent=True)

    def test_partial_candle_ignored(self):
        bars = self.b.bars("AAPL", 202)
        bars[-1]["close"] = 10000
        facts = indicators.daily_snapshot(bars, bars[-1]["date"])
        self.assertEqual(facts["sessions"], 201)
        self.assertEqual(facts["close"], bars[-2]["close"])

    def test_tool_adapter(self):
        call = {"id": "abc", "function": {"name": "propose_order", "arguments": json.dumps(order())}}
        with mock.patch.object(providers, "completion", side_effect=[{"tool_calls": [call]}, {"content": "done"}]):
            s = self.session(True)
            self.assertEqual(agent.run_compatible(s), "done")
            self.assertEqual(len(s.orders), 1)
            self.assertFalse(self.b.submitted)

    def test_repeat_id_stops(self):
        call = {"id": "abc", "function": {"name": "propose_order", "arguments": json.dumps(order())}}
        with mock.patch.object(providers, "completion", return_value={"tool_calls": [call, call]}):
            s = self.session(True)
            with self.assertRaises(RuntimeError):
                agent.run_compatible(s)
            self.assertEqual(len(s.orders), 1)


class ProviderTests(unittest.TestCase):
    idea = {"on_topic": True, "answer": "Observe.", "action": "buy", "confidence": "low",
            "entry": 100, "stop": 99, "target": 102}

    def test_prices_checked_after_rounding(self):
        for stop in [99.999, True, float("nan")]:
            with self.assertRaises(coach.CoachError):
                coach.validated(dict(self.idea, stop=stop), 100, 0, .03)
        with self.assertRaises(coach.CoachError):
            coach.ticket_fill(self.idea, 5000, 5, .10)

    def test_paste_rejects_unexpected_fields(self):
        with self.assertRaises(coach.CoachError):
            coach.decode(json.dumps(dict(self.idea, qty=5000)))

    @mock.patch.dict(os.environ, {"AI_BASE_URL": "http://localhost:11434/v1", "AI_MODEL": "local",
                                  "FMP_API_KEY": "other", "ALPACA_API_SECRET_KEY": "private"}, clear=True)
    def test_compatible_coach(self):
        coach._recent_calls.clear()
        response = {"choices": [{"message": {"role": "assistant", "content": json.dumps(self.idea)}}]}
        with mock.patch.object(providers, "request", return_value=response) as http:
            self.assertEqual(coach.suggest("chart", 100, 0, .03)["action"], "buy")
            self.assertEqual(http.call_args.args[0], "http://localhost:11434/v1/chat/completions")
            self.assertNotIn("private", str(http.call_args))
            self.assertEqual(coach.cli_env(), {})

    def test_insecure_or_ambiguous_urls(self):
        for base in ("http://example.org", "http://localhost@remote.com", "https://host/?key=value"):
            with mock.patch.dict(os.environ, {"AI_BASE_URL": base, "AI_MODEL": "m"}):
                with self.assertRaises(RuntimeError):
                    providers.settings()

    @mock.patch.dict(os.environ, {"FMP_API_KEY": "example"})
    def test_profile_identity(self):
        with mock.patch.object(providers, "request", return_value=[{"symbol": "AAPL", "sector": "Tech"}]):
            self.assertEqual(providers.company("AAPL")["sector"], "Tech")
            with self.assertRaises(RuntimeError):
                providers.company("MSFT")


class Simulations(unittest.TestCase):
    def setUp(self):
        self.dates = pd.bdate_range("2020-01-01", periods=210)
        self.raw = pd.DataFrame([
            dict(date=date, symbol=symbol, open=100., high=110., low=98., volume=100,
                 close=101. if symbol == "AAPL" and i >= 200 else 100.)
            for i, date in enumerate(self.dates) for symbol in ("SPY", "AAPL")])

    def replay(self, **kwargs):
        return research.replay(research.validate(self.raw), "Crossover", self.dates[201], research.Plan(**kwargs))

    def test_known_trade_and_cost(self):
        stats, curve, trades = self.replay()
        self.assertEqual(len(trades), 1)
        self.assertEqual(trades.iloc[0].session, str(self.dates[201].date()))
        self.assertEqual(trades.iloc[0].qty, 4)
        self.assertAlmostEqual(curve.equity.iloc[-1], 5003.8)
        self.assertAlmostEqual(stats["cost"], .20)
        self.assertLess(self.replay(bps=20)[1].equity.iloc[-1], 5003.8)

    def test_no_future_information(self):
        _, before, trades = self.replay()
        self.raw.loc[self.raw.date >= self.dates[204], "close"] = 99.
        _, after, changed = self.replay()
        pd.testing.assert_frame_equal(before.iloc[:3], after.iloc[:3])
        self.assertEqual(changed.iloc[0].qty, trades.iloc[0].qty)

    def test_historical_lot(self):
        self.raw["lot"] = np.where(self.raw.symbol == "AAPL", 10., 1.)
        self.assertEqual(self.replay()[2].iloc[0].status, "no capacity")

    def test_open_gap_rejected(self):
        self.raw.loc[self.raw.date == self.dates[201], ["open", "high"]] = 130.
        self.assertEqual(self.replay()[2].iloc[0].status, "no capacity")

    def test_invalid_data(self):
        for data in (self.raw.iloc[:-1], self.raw.assign(high=900), self.raw.assign(close=np.inf),
                     pd.concat([self.raw, self.raw.iloc[:1]])):
            with self.assertRaises(ValueError):
                research.validate(data)

    def test_stress_reproducible(self):
        a = np.tile([.01, -.02, .005], 100)
        stress = research.drawdown_stress(a)
        self.assertEqual(stress, research.drawdown_stress(a))
        self.assertLessEqual(stress[1], stress[0])

    def test_morning_completed_bar_and_exit(self):
        raw = pd.DataFrame([dict(date=t, symbol=s, volume=100, open=100., low=99.,
                                 high=103. if i >= 6 else 101., close=102. if i >= 6 else 100.)
                            for i, t in enumerate(pd.date_range("2024-01-03 09:30", periods=19, freq="5min"))
                            for s in ("AAPL", "SPY")])
        for minutes, entry in [(5, "10:05:00"), (15, "10:15:00")]:
            stats, _, trades = intraday.morning(intraday.prepare(raw), minutes)
            self.assertEqual(trades.iloc[0].entry_time, entry)
            self.assertEqual(trades.iloc[0].exit_time, "11:00:00")
            self.assertAlmostEqual(stats["return_pct"], -.008)
        with self.assertRaises(ValueError):
            intraday.prepare(raw.iloc[:-1])
