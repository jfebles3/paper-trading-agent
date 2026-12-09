# Paper Trading Agent

An AI agent that manages a small stock portfolio on an Alpaca **paper** account (fake money). Claude looks at prices, news and the current portfolio and proposes trades. Plain Python code checks every proposed trade against hard limits before anything gets sent.

The model decides *what it wants to do*. The code decides *what it's allowed to do*.

## How it works

```
Claude (claude-opus-5-5)
   │  calls tools: get_account, get_positions, get_price_history, get_news
   │
   ▼  propose_order(symbol, side, qty, reason)
guardrails.py ── blocked? ──► reason goes back to Claude, nothing sent
   │
   ▼  allowed
Alpaca paper API ──► order logged to logs/decisions.jsonl
```

| File | What it does |
|---|---|
| `agent.py` | The tool-calling loop, tool definitions, logging, CLI |
| `guardrails.py` | The hard limits. Pure functions, no network |
| `broker.py` | Tiny Alpaca client (standard library only), hard-coded to the paper URL |
| `test_agent.py` | Offline tests for the limits and the agent loop, using a fake broker and a fake model |

## Guardrails

| Rule | Limit |
|---|---|
| Symbols | Watchlist only: AAPL, MSFT, NVDA, AMZN, GOOGL, META, SPY, QQQ |
| Position size | Any one symbol at most 10% of equity |
| Orders per run | 3 |
| Short selling | Not allowed. Sells must be shares you already own |
| Daily loss | No new buys once equity is down 2% from yesterday's close (sells still allowed) |
| Account | Paper only. The trading URL is a constant, so there's no setting that switches to real money |

Blocked orders aren't errors. The reason goes back to the model so it can adjust, and the attempt is still logged.

## Setup

1. Make a free [Alpaca](https://alpaca.markets) account and create **paper trading** API keys.
2. Sign in to the Claude API with `ant auth login`, or set `ANTHROPIC_API_KEY`.
3. Install and configure:

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env   # then paste your Alpaca paper keys into .env
```

## Run

```powershell
python agent.py --dry-run   # checks orders against the limits but doesn't send them
python agent.py             # sends allowed orders to the paper account
python -m unittest -v       # offline tests, no keys needed
```

Each run costs a few cents of Claude API usage. Every proposed order (allowed or blocked) and the end-of-run summary are appended to `logs/decisions.jsonl`.

## How this was built

I built this with Claude Code, an AI coding agent. I picked the idea and the safety rules. The agent wrote most of the code, and I reviewed it and ran the tests.

The design is the same one I use at work for an AI-assisted check on pull requests: put the rules in plain code that's easy to test, and only let the AI make decisions inside those rules. The tests caught a real bug during the build: the broker's order status was overwriting the agent's own "submitted" status in the log.

## Disclaimer

For learning only. It trades fake money, and nothing it outputs is investment advice.
