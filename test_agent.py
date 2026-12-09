"""Offline tests: no API keys, no network. Run with: python -m unittest -v"""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

import agent
import guardrails

ACCOUNT = {"equity": 100_000.0, "last_equity": 100_000.0, "cash": 50_000.0, "buying_power": 50_000.0}


def check(symbol="AAPL", side="buy", qty=10, price=200.0, positions=None, account=None, orders=0):
    return guardrails.check_order({"symbol": symbol, "side": side, "qty": qty},
                                  account or ACCOUNT, positions or {}, price, orders)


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


class FakeBroker:
    def __init__(self):
        self.submitted = []

    def account(self): return dict(ACCOUNT)
    def market_open(self): return True
    def positions(self): return {}
    def latest_price(self, symbol): return 200.0
    def bars(self, symbol, days): return [{"date": "2026-12-08", "close": 200.0}] * days
    def news(self, symbol): return []

    def submit_order(self, symbol, side, qty):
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
