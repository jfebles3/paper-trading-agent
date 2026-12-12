"""Offline tests: no API keys, no network. Run with: python -m unittest -v"""
import json
import math
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

import numpy as np
import pandas as pd

import agent
import broker
import config
import guardrails
import indicators

ACCOUNT = {"equity": 100_000.0, "last_equity": 100_000.0, "cash": 50_000.0, "buying_power": 50_000.0}


def check(symbol="AAPL", side="buy", qty=10, price=200.0, positions=None, account=None, orders=0,
          open_orders=(), market_open=True, **order):
    return guardrails.check_order({"symbol": symbol, "side": side, "qty": qty, **order},
                                  account or ACCOUNT, positions or {}, price, orders,
                                  open_orders=list(open_orders), market_open=market_open)


HELD = {"AAPL": {"qty": 5, "market_value": 1000.0}}


def open_order(side="buy", qty=10, limit_price=None, symbol="AAPL"):
    return {"symbol": symbol, "side": side, "qty": qty, "limit_price": limit_price}


class GuardrailTests(unittest.TestCase):
    def test_normal_buy_passes(self):
        self.assertIsNone(check())

    def test_symbol_off_watchlist(self):
        self.assertIn("not on the watchlist", check(symbol="GME"))

    def test_position_cap(self):
        # 60 x $200 = $12,000, over 10% of $100k
        self.assertIn("cap", check(qty=60))

    def test_cap_counts_existing_shares(self):
        held = {"AAPL": {"qty": 40, "market_value": 8_000.0}}
        self.assertIn("cap", check(qty=15, positions=held))  # 8,000 + 3,000 > 10,000

    def test_no_short_selling(self):
        self.assertIn("no short selling", check(side="sell", qty=5))

    def test_sell_what_you_hold(self):
        self.assertIsNone(check(side="sell", qty=5, positions={"AAPL": {"qty": 5, "market_value": 1000.0}}))

    def test_loss_limit_blocks_buys_not_sells(self):
        down = {**ACCOUNT, "equity": 97_000.0}
        self.assertIn("daily loss limit", check(account=down))
        self.assertIsNone(check(side="sell", qty=1, account=down,
                                positions={"AAPL": {"qty": 5, "market_value": 1000.0}}))

    def test_order_limit(self):
        self.assertIn("orders this run", check(orders=guardrails.MAX_ORDERS_PER_RUN))

    def test_buying_power(self):
        self.assertIn("buying power", check(qty=40, account={**ACCOUNT, "buying_power": 1_000.0}))

    def test_bad_qty(self):
        self.assertIn("whole number", check(qty=0))

    def test_market_order_blocked_when_closed(self):
        self.assertIn("market is closed", check(market_open=False))
        self.assertIn("market is closed", check(side="sell", qty=1, positions=HELD, market_open=False))

    def test_limit_order_allowed_when_closed(self):
        self.assertIsNone(check(type="limit", limit_price=199.0, market_open=False))

    def test_limit_needs_price(self):
        self.assertIn("limit price", check(type="limit"))

    def test_open_buys_count_toward_cap(self):
        # 40 queued at $200 = $8,000, plus 15 x $200 = $3,000, over $10,000
        self.assertIn("open buy orders", check(qty=15, open_orders=[open_order(qty=40)]))
        self.assertIsNone(check(qty=15, open_orders=[open_order(qty=40, symbol="MSFT")]))  # other symbols don't count

    def test_queued_limit_buy_valued_at_limit(self):
        self.assertIn("cap", check(qty=1, open_orders=[open_order(qty=10, limit_price=990.0)]))

    def test_open_sells_reduce_shares_available(self):
        self.assertIn("open sell orders", check(side="sell", qty=5, positions=HELD,
                                                open_orders=[open_order(side="sell", qty=1)]))
        self.assertIsNone(check(side="sell", qty=4, positions=HELD, open_orders=[open_order(side="sell", qty=1)]))

    def test_limit_cost_uses_limit_price(self):
        self.assertIn("cap", check(qty=10, type="limit", limit_price=1_100.0))  # $11,000 at the limit

    def test_stop_and_take_profit_sides(self):
        self.assertIsNone(check(stop_loss=190.0, take_profit=220.0))
        self.assertIn("below the entry", check(stop_loss=200.0))
        self.assertIn("above the entry", check(take_profit=199.0))
        self.assertIn("only be attached to a buy", check(side="sell", qty=1, positions=HELD, stop_loss=190.0))


class ConfigTests(unittest.TestCase):
    def write(self, text):
        path = Path(tempfile.mkdtemp()) / "config.toml"
        path.write_text(text)
        return path

    def test_repo_config_loads(self):
        self.assertIn("SPY", config.load()["limits"]["watchlist"])

    def test_bad_values_explain_themselves(self):
        base = 'watchlist = ["aapl"]\nmax_position_pct = 0.1\nmax_orders_per_run = 3\ndaily_loss_limit_pct = 0.02\n'
        self.assertEqual(config.load(self.write("[limits]\n" + base))["limits"]["watchlist"], ["AAPL"])
        with self.assertRaisesRegex(ValueError, "between 0 and 1"):
            config.load(self.write("[limits]\n" + base.replace("0.1", "10")))
        with self.assertRaisesRegex(ValueError, "missing 'watchlist'"):
            config.load(self.write("[limits]\n" + base.split("\n", 1)[1]))

    def test_save_env_keeps_other_lines(self):
        env = Path(tempfile.mkdtemp()) / ".env"
        env.write_text("# keys\nALPACA_API_KEY_ID=\nOTHER=1\n")
        with mock.patch.dict(os.environ, {}, clear=False):
            config.save_env({"ALPACA_API_KEY_ID": "k", "ALPACA_API_SECRET_KEY": "s"}, env)
            self.assertEqual(os.environ["ALPACA_API_SECRET_KEY"], "s")
        self.assertEqual(env.read_text(), "# keys\nALPACA_API_KEY_ID=k\nOTHER=1\nALPACA_API_SECRET_KEY=s\n")

    def test_dotenv_strips_quotes(self):
        env = Path(tempfile.mkdtemp()) / ".env"
        env.write_text('PTA_TEST_KEY="abc"\n# comment\n')
        with mock.patch.dict(os.environ, {}, clear=False):
            config.load_dotenv(env)
            self.assertEqual(os.environ["PTA_TEST_KEY"], "abc")


class BrokerTests(unittest.TestCase):
    def test_missing_keys_message(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(RuntimeError, "Copy .env.example to .env"):
                broker.AlpacaPaper()

    def test_intraday_bars_keep_the_time(self):
        with mock.patch.dict(os.environ, {"ALPACA_API_KEY_ID": "k", "ALPACA_API_SECRET_KEY": "s"}):
            client = broker.AlpacaPaper()
        bar = {"t": "2026-12-08T14:35:00Z", "o": 1, "h": 2, "l": 0.5, "c": 1.5, "v": 100}
        with mock.patch.object(client, "_call", return_value={"bars": [bar]}) as call:
            self.assertEqual(client.bars("AAPL", 300, "5Min")[0]["date"], "2026-12-08T14:35:00Z")
            self.assertEqual(call.call_args.args[2]["timeframe"], "5Min")
            self.assertEqual(client.bars("AAPL", 300)[0]["date"], "2026-12-08")  # daily stays a date


def ohlc(close, volume=1000.0):
    df = pd.DataFrame({"close": close})
    df["open"], df["high"], df["low"], df["volume"] = df["close"], df["close"] + 0.5, df["close"] - 0.5, volume
    df["SMA 50"], df["SMA 200"] = indicators.sma(df["close"], 50), indicators.sma(df["close"], 200)
    df["RSI"] = indicators.rsi(df["close"])
    return df


class IndicatorTests(unittest.TestCase):
    def test_rsi(self):
        self.assertEqual(indicators.rsi(pd.Series(range(1, 31), dtype=float)).iloc[-1], 100)
        zigzag = pd.Series([100 + (i % 2) for i in range(60)], dtype=float)
        self.assertAlmostEqual(indicators.rsi(zigzag).iloc[-1], 50, delta=5)
        self.assertTrue(indicators.rsi(pd.Series(range(10), dtype=float)).isna().all())  # not enough days yet

    def test_sma(self):
        self.assertEqual(indicators.sma(pd.Series([1.0, 2.0, 3.0]), 3).iloc[-1], 2.0)

    def test_levels_find_repeated_turns_but_not_one_off_spikes(self):
        df = ohlc([100 + 10 * math.sin(2 * math.pi * i / 20) for i in range(120)])  # swings 90 to 110, ends ~97
        df.loc[60, "high"] = 150.0  # a single spike isn't a level
        found = indicators.levels(df)
        self.assertEqual([(lv["kind"], lv["price"]) for lv in found], [("support", 89.5), ("resistance", 110.5)])
        self.assertGreaterEqual(min(lv["touches"] for lv in found), 4)
        self.assertEqual(indicators.levels(ohlc([100.0 + i for i in range(30)])), [])  # straight line: no turns

    def test_signal_score(self):
        up = ohlc([100 + i * 0.4 for i in range(250)])
        score, label, reasons = indicators.signal(up)
        self.assertEqual((score, label), (3, "Bullish"))  # trend +2, 20-day change +1, RSI over 70 counts 0
        self.assertIn("ran up fast", " ".join(text for _, text in reasons))
        self.assertEqual(indicators.signal(ohlc([200 - i * 0.4 for i in range(250)]))[:2], (-3, "Bearish"))
        spike = up.copy()
        spike.loc[249, "volume"] = 5000.0
        self.assertEqual(indicators.signal(spike)[0], 4)  # heavy volume on an up day adds a point
        score, label, reasons = indicators.signal(ohlc([100.0, 101.0, 100.5] * 4), bar="bar")
        self.assertEqual((score, label), (0, "Neutral"))  # too little history to say anything
        self.assertEqual([p for p, _ in reasons], [0])  # only the volume check, worth 0 at normal volume


def walk(n=300, seed=3):
    """Random-walk candles: no pattern to find."""
    rng = np.random.default_rng(seed)
    close = 100 * np.exp(np.cumsum(rng.normal(0, 0.015, n)))
    open_ = np.r_[close[0], close[:-1]]
    return pd.DataFrame({"date": pd.bdate_range(end="2026-12-08", periods=n), "open": open_, "close": close,
                         "high": np.maximum(open_, close) * (1 + abs(rng.normal(0, 0.006, n))),
                         "low": np.minimum(open_, close) * (1 - abs(rng.normal(0, 0.006, n))), "volume": 1000.0})


def candles(*rows):
    """Bars from (open, high, low, close) rows, after 6 flat bars at 100 so the 5-bar trend check has history."""
    rows = [(100, 100.5, 99.5, 100)] * 6 + list(rows)
    return pd.DataFrame(rows, columns=["open", "high", "low", "close"]).assign(volume=1000.0)


class PopularIndicatorTests(unittest.TestCase):
    def test_no_peeking_at_the_future(self):
        """A bar's value must be the same whether or not later bars exist, or the chart would redraw history."""
        full = indicators.add_all(walk(), intraday=True)
        columns = ["EMA 9", "MACD", "MACD signal", "BB upper", "BB lower", "ATR", "VWAP", "Pattern"]
        for t in (40, 150, 299):
            cut = indicators.add_all(walk().iloc[:t + 1].copy(), intraday=True)
            for c in columns:
                self.assertEqual(str(cut[c].iloc[-1])[:10], str(full[c].iloc[t])[:10], c)

    def test_flat_price_has_no_momentum_or_width(self):
        df = indicators.add_all(ohlc([50.0] * 60))
        self.assertAlmostEqual(df["MACD"].iloc[-1], 0)
        self.assertAlmostEqual(df["BB upper"].iloc[-1], 50)
        self.assertAlmostEqual(df["EMA 21"].iloc[-1], 50)

    def test_vwap_restarts_each_day(self):
        df = pd.DataFrame({"date": pd.to_datetime(["2026-12-07 15:50", "2026-12-07 15:55", "2026-12-08 09:30"]),
                           "high": [11, 21, 31], "low": [9, 19, 29], "close": [10, 20, 30], "volume": [1, 3, 5]})
        self.assertEqual(list(indicators.vwap(df)), [10, 17.5, 30])

    def test_candle_patterns(self):
        drop = [(100 - i, 100.5 - i, 99 - i, 99 - i) for i in range(1, 6)]
        found = indicators.candle_patterns(candles(*drop, (93.6, 94, 91, 93.8)))  # long lower wick after a drop
        self.assertEqual(found.iloc[-1], "Hammer")
        found = indicators.candle_patterns(candles((100, 100.2, 98.8, 99), (98.8, 101, 98.6, 100.6)))
        self.assertEqual(found.iloc[-1], "Bullish engulfing")
        found = indicators.candle_patterns(candles((99, 100.2, 98.8, 100), (100.2, 100.4, 98.5, 98.7)))
        self.assertEqual(found.iloc[-1], "Bearish engulfing")
        self.assertEqual(found.iloc[-2], "")

    def test_likely_range_is_calibrated_on_random_prices(self):
        df = walk(1000)
        inside, checked = indicators.range_record(df)
        self.assertGreater(checked, 900)
        self.assertAlmostEqual(inside, 0.68, delta=0.08)
        cone = indicators.likely_range(df, ahead=10)
        self.assertEqual(len(cone), 11)
        self.assertAlmostEqual(cone["low"].iloc[0], df["close"].iloc[-1])
        self.assertTrue((cone["high"].diff().dropna() > 0).all())  # widens further out

    def test_pattern_record_compares_with_any_bar(self):
        df = indicators.add_all(walk())
        n, hit, base = indicators.pattern_record(df)["Bullish engulfing"]
        self.assertGreater(n, 10)
        self.assertTrue(0 <= hit <= 1 and 0 <= base <= 1)


class FakeBroker:
    def __init__(self):
        self.submitted, self.orders, self.is_open = [], [], True

    def account(self): return dict(ACCOUNT)
    def market_open(self): return self.is_open
    def positions(self): return {}
    def open_orders(self): return list(self.orders)
    def latest_price(self, symbol, *, require_recent=False): return 200.0
    def news(self, symbol): return []
    def portfolio_history(self, period): return []
    def cancel_order(self, order_id): self.orders = [o for o in self.orders if o["id"] != order_id]

    def bars(self, symbol, days, timeframe="1Day"):
        if timeframe == "1Day":
            dates = pd.bdate_range(end="2026-12-08", periods=days).strftime("%Y-%m-%d")
        else:
            dates = pd.date_range(end="2026-12-08T20:55:00Z", periods=days, freq="5min").strftime("%Y-%m-%dT%H:%M:%SZ")
        return [{"date": d, "open": 199.0, "high": 202.0, "low": 198.0, "close": 200.0 + i % 3, "volume": 1000}
                for i, d in enumerate(dates)]

    def submit_order(self, symbol, side, qty, order_type="market", limit_price=None, stop_loss=None, take_profit=None,
                     *, client_order_id):
        self.submitted.append((symbol, side, qty))
        return {"order_id": "fake-1", "broker_status": "accepted"}


def order(**kw):
    return {"symbol": "AAPL", "side": "buy", "qty": 10, "reason": "test", **kw}


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.log = Path(tempfile.mkdtemp()) / "log.jsonl"
        self.broker = FakeBroker()

    def session(self, dry_run=False):
        return agent.Session(self.broker, dry_run=dry_run, log_path=self.log)

    def test_allowed_order_is_sent_and_logged(self):
        s = self.session()
        self.assertEqual(s.propose_order(order())["status"], "submitted")
        self.assertEqual(self.broker.submitted, [("AAPL", "buy", 10)])
        self.assertEqual(json.loads(self.log.read_text())["reason"], "test")

    def test_blocked_order_is_not_sent_or_counted(self):
        s = self.session()
        self.assertEqual(s.propose_order(order(qty=500))["status"], "blocked")
        self.assertEqual(self.broker.submitted, [])
        self.assertEqual(s.orders, [])

    def test_dry_run_never_sends(self):
        s = self.session(dry_run=True)
        self.assertEqual(s.propose_order(order())["status"], "dry_run")
        self.assertEqual(self.broker.submitted, [])

    def test_order_limit_across_calls(self):
        s = self.session()
        results = [s.propose_order(order(qty=1))["status"] for _ in range(guardrails.MAX_ORDERS_PER_RUN + 1)]
        self.assertEqual(results[-1], "blocked")
        self.assertEqual(len(self.broker.submitted), guardrails.MAX_ORDERS_PER_RUN)

    def test_market_closed_blocks_agent(self):
        self.broker.is_open = False
        self.assertIn("market is closed", self.session().propose_order(order())["why"])
        self.assertEqual(self.broker.submitted, [])

    def test_queued_orders_count_toward_cap(self):
        self.broker.orders = [{"symbol": "AAPL", "side": "buy", "qty": 45, "limit_price": None}]
        self.assertEqual(self.session().propose_order(order())["status"], "blocked")  # 45 + 10 shares x $200 > $10k

    def test_days_clamped(self):
        self.assertEqual(len(self.session().run_tool("get_price_history", {"symbol": "aapl", "days": 500})), 60)


class FakeClient:
    """Plays back scripted model responses so the agent loop can be tested without the API."""

    def __init__(self, responses):
        self.responses, self.requests = iter(responses), []
        self.beta = NS(messages=NS(create=self.create))

    def create(self, **kwargs):
        self.requests.append({**kwargs, "messages": list(kwargs["messages"])})  # snapshot: the loop keeps appending
        return next(self.responses)


def tool_use(id, name, input):
    return NS(type="tool_use", id=id, name=name, input=input)


class LoopTests(unittest.TestCase):
    def test_tool_calls_then_summary(self):
        client = FakeClient([
            NS(stop_reason="tool_use", content=[tool_use("t1", "get_account", {}),
                                                tool_use("t2", "propose_order", order())]),
            NS(stop_reason="end_turn", content=[NS(type="text", text="Bought 10 AAPL.")]),
        ])
        log = Path(tempfile.mkdtemp()) / "log.jsonl"
        broker = FakeBroker()
        summary = agent.run(agent.Session(broker, log_path=log), client)

        self.assertEqual(summary, "Bought 10 AAPL.")
        self.assertEqual(broker.submitted, [("AAPL", "buy", 10)])
        results = client.requests[1]["messages"][-1]["content"]
        self.assertEqual([r["tool_use_id"] for r in results], ["t1", "t2"])  # both results in one message

    def test_tool_error_goes_back_to_model(self):
        client = FakeClient([
            NS(stop_reason="tool_use", content=[tool_use("t1", "no_such_tool", {})]),
            NS(stop_reason="end_turn", content=[NS(type="text", text="done")]),
        ])
        agent.run(agent.Session(FakeBroker(), log_path=Path(tempfile.mkdtemp()) / "l"), client)
        result = client.requests[1]["messages"][-1]["content"][0]
        self.assertTrue(result["is_error"])

    def test_refusal_stops(self):
        client = FakeClient([NS(stop_reason="refusal", content=[])])
        self.assertIn("declined", agent.run(agent.Session(FakeBroker()), client))


if __name__ == "__main__":
    unittest.main()
