# Paper Trading Terminal

Learn to trade stocks with **fake money**. You get real market charts, plain-English explanations of every line on them, and an AI coach that compares its read of the chart with yours. Nothing here can touch real money.

It opens in its own window on your Windows PC, like any other app.

## Get started on Windows

1. Extract the project into a folder. Install Python 3.11 or later from [python.org](https://www.python.org/downloads/) with Python on PATH.
2. Double-click **start.bat**. The first launch needs internet access to install packages.
3. Select **Open strategy lab** in the sidebar. Compare daily, 5-minute and 15-minute simulations without any keys. Read [the audit](AUDIT.md) before interpreting returns. You can also run a new local CSV.
4. To practice with a broker, connect **Alpaca paper** keys on the welcome screen. Keep the terminal local. It stores keys in the untracked .env file and activity under logs. The lab starts at $5,000. Broker orders use the account's actual paper equity. Set the desired practice balance at Alpaca separately.
5. In **Trade**, choose a symbol and timeframe, then record a call and a reason. Review the strongest case against your idea. Check the position size and potential loss, including a gap beyond any stop. Filling the ticket leaves it for your review. Only **Place order** submits a manual trade.
6. Under **Journal**, select **Sync paper fills** to check what actually filled. A submission is only a request. After an uncertain response, check the client ID at Alpaca and sync before doing anything else. If the request stays unresolved, contact the broker. Keep the local ledger and avoid resending.

## Choose how to get a second opinion

- **Any chat**. In Trade, expand **Use any chat**, copy the prompt to a provider you trust and paste the JSON reply. This shares chart facts and shares held. The program validates prices and sizing separately.
- **Claude Code**. Without AI_BASE_URL the coach invokes the installed Claude CLI. Authenticate once with `claude auth login`. Choose the model and hourly call cap in config.toml.
- **Hosted or local chat**. Edit .env alongside start.bat, using .env.example for field names. Set AI_BASE_URL to a trusted HTTPS API base including the version path, AI_MODEL to a supported model and AI_API_KEY if needed. A local [Ollama server](https://docs.ollama.com/api/openai-compatibility) can use `http://localhost:11434/v1`. The coach needs JSON replies. The optional agent requires Chat Completions function calling. Provider features vary.
- **Financial Modeling Prep**. Set FMP_API_KEY for the optional **Look up company** button under a chart. It sends the symbol to FMP and requests a current profile. Check your [plan and licensing](https://site.financialmodelingprep.com/pricing-plans). Skip this for price-based testing.

Restart after editing keys. Automated coaching sends selected chart, trade or journal details to the configured service. The agent can also send portfolio data and news. Remote model calls can incur charges even during simulations. Never paste keys into a chat, share .env or expose the terminal to a network.

## Developer commands

Run from the project folder with its virtual environment active.

```powershell
python -m unittest -q
python -m streamlit run terminal.py --server.address 127.0.0.1
python agent.py --dry-run
python agent.py --provider compatible --dry-run
python audit_run.py --fetch
```

The command-line agent simulates by default. Only the explicit `--submit-paper` option allows it to submit paper orders. The Anthropic option uses its own API credentials and supports ANTHROPIC_MODEL. Neither command runs a fixed lab strategy. Models choose whether to use the tools. There is no live endpoint switch.

The audit command requests missing public snapshots into logs/history and builds logs/results.json plus CSV ledgers. Historical intraday availability expires. Use the retained local snapshots for the exact study. The lab displays the archived evidence.json and keeps your uploaded simulations separate.

## Limits

Edit config.toml and restart to change limits. The defaults are eight watchlist symbols, whole shares, long only, 10% of equity per symbol at order checks, a daily 2% buy cutoff, and three orders per agent run. Manual orders are checked individually. Resting orders can still fill later. Quotes, gaps, existing positions and protection that expires can change actual exposure.

## How this was built

I built this with Claude Code, an AI coding agent. I picked the idea and the safety rules. The agent wrote most of the code, and I reviewed it and ran the tests.

The design is the same one I use at work for an AI-assisted check on pull requests: put the rules in plain code that's easy to test, and only let the AI make decisions inside those rules. The tests caught a real bug during the build: the broker's order status was overwriting the agent's own "submitted" status in the log.

## Disclaimer

For learning only. It trades fake money, and nothing it outputs is investment advice.
