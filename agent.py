"""Paper-trading agent: Claude researches the watchlist and proposes trades.
guardrails.py decides whether each trade actually goes through.

Usage: python agent.py [--dry-run]
"""
import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import guardrails
from config import load_dotenv

MODEL = "claude-opus-5-5"
ROOT = Path(__file__).parent
LOG_PATH = ROOT / "logs" / "decisions.jsonl"
MAX_TURNS = 15

SYSTEM = f"""You manage a small paper-trading stock portfolio. It is fake money on Alpaca's paper account.

Each run: check the account and positions, look at recent prices and news for the watchlist symbols you care about, \
then decide whether to buy, sell, or do nothing. Doing nothing is a fine outcome when nothing stands out.

Use propose_order for every trade and give a one-sentence reason. Code checks each order against hard limits \
and may block it. If an order is blocked, read why and adjust or move on. Don't try to get around a limit.

Limits:
- Watchlist only: {", ".join(sorted(guardrails.WATCHLIST))}
- Any one symbol at most {guardrails.MAX_POSITION_PCT:.0%} of equity
- At most {guardrails.MAX_ORDERS_PER_RUN} orders per run
- No short selling
- No new buys after equity drops {guardrails.DAILY_LOSS_LIMIT_PCT:.0%} in a day
- No orders while the market is closed

Finish with a 3 to 5 sentence summary of what you did and why."""


def _tool(name, description, properties):
    return {
        "name": name,
        "description": description,
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": properties,
            "required": list(properties),
            "additionalProperties": False,
        },
    }


SYMBOL = {"type": "string", "description": "Ticker symbol, e.g. AAPL"}
TOOLS = [
    _tool("get_account", "Equity, yesterday's equity, cash, buying power, and whether the market is open.", {}),
    _tool("get_positions", "Current holdings by symbol: qty, market value, unrealized P/L.", {}),
    _tool("get_price_history", "Daily bars (open, high, low, close, volume) for the last N trading days, max 60.",
          {"symbol": SYMBOL, "days": {"type": "integer"}}),
    _tool("get_news", "The 5 most recent news headlines and summaries for a symbol.", {"symbol": SYMBOL}),
    _tool("propose_order", "Propose a market order. Code checks it against the limits before anything is sent.", {
        "symbol": SYMBOL,
        "side": {"type": "string", "enum": ["buy", "sell"]},
        "qty": {"type": "integer", "description": "Whole number of shares"},
        "reason": {"type": "string", "description": "One sentence on why"},
    }),
]


def log(event, path=LOG_PATH):
    path.parent.mkdir(exist_ok=True)
    event = {"time": datetime.now(timezone.utc).isoformat(timespec="seconds"), **event}
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(event) + "\n")


class Session:
    """Runs the model's tool calls against the broker and keeps count of orders."""

    def __init__(self, broker, dry_run=False, log_path=LOG_PATH):
        self.broker, self.dry_run, self.log_path = broker, dry_run, log_path
        self.orders = []

    def run_tool(self, name, args):
        if name == "get_account":
            return {**self.broker.account(), "market_open": self.broker.market_open()}
        if name == "get_positions":
            return self.broker.positions()
        if name == "get_price_history":
            return self.broker.bars(args["symbol"].upper(), max(1, min(args["days"], 60)))
        if name == "get_news":
            return self.broker.news(args["symbol"].upper())
        if name == "propose_order":
            return self.propose_order(args)
        raise ValueError(f"unknown tool {name}")

    def propose_order(self, args):
        order = {"symbol": args["symbol"].upper(), "side": args["side"], "qty": args["qty"]}
        price = self.broker.latest_price(order["symbol"]) if order["symbol"] in guardrails.WATCHLIST else 0.0
        blocked = guardrails.check_order(order, self.broker.account(), self.broker.positions(),
                                         price, len(self.orders), open_orders=self.broker.open_orders(),
                                         market_open=self.broker.market_open())
        if blocked:
            result = {"status": "blocked", "why": blocked}
        elif self.dry_run:
            result = {"status": "dry_run", "note": "passed the limits but was not sent"}
        else:
            result = {"status": "submitted", **self.broker.submit_order(**order)}
        if not blocked:
            self.orders.append(order)
        log({"type": "order", "source": "agent", **order, "price": price, "reason": args["reason"], **result}, self.log_path)
        print(f"  {order['side']} {order['qty']} {order['symbol']} @ ~${price:,.2f}: {result['status']}"
              + (f" ({blocked})" if blocked else ""))
        return result


def run(session, client):
    today = datetime.now().strftime("%A, %B %d, %Y")
    messages = [{"role": "user", "content": f"Today is {today}. Run your check."}]
    for _ in range(MAX_TURNS):
        response = client.beta.messages.create(
            model=MODEL,
            max_tokens=16000,
            system=SYSTEM,
            tools=TOOLS,
            messages=messages,
            output_config={"effort": "medium"},
            # If the model declines, the API retries the same request on a fallback model.
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
        messages.append({"role": "assistant", "content": response.content})
        if response.stop_reason == "refusal":
            return "The model declined this run."
        if response.stop_reason != "tool_use":
            return "\n".join(b.text for b in response.content if b.type == "text")

        results = []
        for block in response.content:
            if block.type != "tool_use":
                continue
            try:
                out = json.dumps(session.run_tool(block.name, block.input))
                results.append({"type": "tool_result", "tool_use_id": block.id, "content": out})
            except Exception as e:  # broker/HTTP errors go back to the model instead of crashing the run
                results.append({"type": "tool_result", "tool_use_id": block.id,
                                "content": f"Error: {e}", "is_error": True})
        messages.append({"role": "user", "content": results})
    return f"Stopped after {MAX_TURNS} turns without finishing."


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="check orders against the limits but don't send them")
    args = parser.parse_args()

    load_dotenv()
    import anthropic
    from broker import AlpacaPaper

    try:
        broker = AlpacaPaper()
        before = broker.account()["equity"]
    except (RuntimeError, OSError) as e:  # missing/wrong keys or no connection: say so, no traceback
        sys.exit(f"Can't reach Alpaca: {e}")
    session = Session(broker, dry_run=args.dry_run)
    print(f"Equity: ${before:,.2f}" + ("  (dry run)" if args.dry_run else ""))
    summary = run(session, anthropic.Anthropic())
    print("\n" + summary)
    log({"type": "summary", "equity": before, "orders": len(session.orders),
         "dry_run": args.dry_run, "summary": summary})


if __name__ == "__main__":
    main()
