# Paper Trading Terminal

Learn to trade stocks with **fake money**. You get real market charts, plain-English explanations of every line on them, and an AI coach that compares its read of the chart with yours. Nothing here can touch real money.

It opens in its own window on your Windows PC, like any other app.

## Start here (Windows, no coding needed)

It takes about 15 minutes the first time.

1. **Download it.** At the top of this page, click the green **Code** button, then **Download ZIP**. Open the ZIP and drag the `paper-trading-agent-main` folder to your **Documents** folder.
2. **Install Python** (free) from [python.org/downloads](https://www.python.org/downloads/). On the installer's first screen, tick **Add python.exe to PATH**, then click **Install Now**.
3. **Start the terminal.** In the folder, double-click **`start.bat`**. If Windows says "Windows protected your PC", click **More info**, then **Run anyway**. The first start installs what it needs (a minute or two), then the terminal opens in its own window and a **Paper Trading Terminal** shortcut appears on your desktop.
4. **Connect a paper account.** The terminal walks you through it: make a free account at [Alpaca](https://app.alpaca.markets/signup) (no bank details or deposit for paper trading), generate API keys, and paste them in. You get $100,000 of fake money.
5. **Optional: turn on the AI coach.** It needs a Claude Pro or Max plan and the free Claude Code program. The terminal shows the steps under **Setup** in the sidebar. Everything else works without it.

After that, just double-click the desktop shortcut. Close the window to stop it.

### Your first session

1. Pick a stock on the **Trade** tab and read the score box above the chart. Open **What do these lines mean?** under the chart.
2. Make **your call**: buy, sell or wait, and write why in one line.
3. Press **Compare with the AI**. It tells you where your reasoning holds up and draws its own plan on the chart.
4. If you want to try it, **Fill the order ticket**, check the numbers, and place a small trade with a stop-loss.
5. Look at the **Journal** tab over the next days to see how your calls turned out.

## What's inside

The **trading terminal** is where you place paper trades yourself: daily, 15-minute and 5-minute charts with moving averages, RSI, support/resistance levels and a signal score that explains itself, the most-used indicators (EMA 9/21, MACD, Bollinger Bands, VWAP), candlestick patterns and a likely-range cone that each show their own hit rate on the chart, a beginner view that keeps the chart to a few of these (Advanced view shows all), **your call first**: you pick buy, sell or wait and say why, then an AI suggestion reads every indicator, says where it agrees with you, draws its plan (entry, stop, target) on the chart and can fill in the order ticket for you to approve, with your calls tracked against the AI's in the journal, a chart that updates every minute while the market is open, an order ticket with stop-loss and take-profit, your positions against SPY, and a journal of every order. Your orders go through the same limits as the agent's.

The terminal has an **AI coach** for beginners. It can explain the chart, check your trade plan before you send it, and review a trade from your journal afterwards. It never places orders. It runs [Claude Code](https://claude.com/claude-code) (`claude -p`) on your Claude Pro or Max subscription, so it needs no API key and costs nothing extra. The numbers it talks about (moving averages, RSI, risk per trade) are computed in code, and the coach explains them.

### The autonomous agent

An AI agent that manages a small stock portfolio on an Alpaca **paper** account (fake money). Claude looks at prices, news and the current portfolio and proposes trades. Plain Python code checks every proposed trade against hard limits before anything gets sent.

The model decides *what it wants to do*. The code decides *what it's allowed to do*.

### How the agent works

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
| `start.bat`, `app.py` | Double-click launcher: installs on first run, opens the terminal in its own window |
| `terminal.py` | The trading terminal (Streamlit), including the first-run setup screen |
| `coach.py` | The AI coach and trade suggestions: builds the questions from computed facts, asks Claude Code, and checks every suggestion in code |
| `config.toml` | The limits: watchlist, position cap, orders per run, daily loss limit. Edit this, not the code |
| `guardrails.py` | Checks each order against the limits. Pure functions, no network |
| `broker.py` | Tiny Alpaca client (standard library only), hard-coded to the paper URL |
| `indicators.py` | Moving averages, RSI, MACD, Bollinger Bands, VWAP, ATR, support/resistance, candle patterns, the likely range and the signal score. Tests check none of them uses future prices |
| `test_agent.py`, `test_terminal.py`, `test_coach.py` | Offline tests for the limits, the agent loop and the terminal, using a fake broker and a fake model |

### Guardrails

Defaults below; change them in `config.toml`.

| Rule | Limit |
|---|---|
| Symbols | Watchlist only: AAPL, MSFT, NVDA, AMZN, GOOGL, META, SPY, QQQ |
| Position size | Any one symbol at most 10% of equity |
| Orders per run | 3 (agent only) |
| Market hours | No market orders while the market is closed (a limit order can wait for the open) |
| Open orders | Orders that haven't filled yet count toward the position cap and the shares you can sell |
| Short selling | Not allowed. Sells must be shares you already own |
| Stop-loss / take-profit | Buys only. Stop must be below the entry price, take-profit above |
| Daily loss | No new buys once equity is down 2% from yesterday's close (sells still allowed) |
| Account | Paper only. The trading URL is a constant, so there's no setting that switches to real money |

Blocked orders aren't errors. The reason goes back to the model so it can adjust, and the attempt is still logged.

## For developers

The terminal is a Streamlit app (`terminal.py`); `start.bat` runs `app.py`, which shows it in a desktop window with [pywebview](https://pywebview.flowrl.com) (Microsoft Edge WebView2) instead of a browser. The repo also has an autonomous agent (`agent.py`) that uses the paid Claude API.

### Manual setup

Needs Python 3.11 or newer.

1. Make a free [Alpaca](https://alpaca.markets) account and create **paper trading** API keys.
2. For the coach: install [Claude Code](https://claude.com/claude-code) and run `claude auth login` once with your Claude subscription. Pick the model in `config.toml` (`haiku` is fastest and uses the least of your plan).
3. For the agent only: sign in to the Claude API with `ant auth login`, or set `ANTHROPIC_API_KEY`. The agent uses the paid API, not your subscription.
4. Install and configure:

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env   # then paste your Alpaca paper keys into .env
```

### Run

```powershell
python app.py               # the trading terminal in its own window
streamlit run terminal.py   # the same terminal in your browser
python agent.py --dry-run   # checks orders against the limits but doesn't send them
python agent.py             # sends allowed orders to the paper account
python -m unittest -v       # offline tests, no keys needed
```

Each agent run costs a few cents of Claude API usage. The terminal and its coach cost nothing extra; each coach answer counts toward your Claude plan's usage limits. Every order (yours or the agent's, allowed or blocked) and each agent run's summary are appended to `logs/decisions.jsonl`, which the terminal's Journal tab shows.

## How this was built

I built this with Claude Code, an AI coding agent. I picked the idea and the safety rules. The agent wrote most of the code, and I reviewed it and ran the tests.

The design is the same one I use at work for an AI-assisted check on pull requests: put the rules in plain code that's easy to test, and only let the AI make decisions inside those rules. The tests caught a real bug during the build: the broker's order status was overwriting the agent's own "submitted" status in the log.

## Disclaimer

For learning only. It trades fake money, and nothing it outputs is investment advice.
