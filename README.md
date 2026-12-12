# Paper Trading Terminal

Learn to trade stocks with **fake money**. You get real market charts, plain-English explanations of every line on them, and an AI coach that compares its read of the chart with yours. Nothing here can touch real money.

It opens in its own window on your Windows PC, like any other app.

## Start here (Windows, no coding needed)

It takes about 15 minutes the first time.

1. **Download it.** At the top of this page, click the green **Code** button, then **Download ZIP**. Open the ZIP and drag the `paper-trading-agent-main` folder to your **Documents** folder.
2. **Install Python** (free) from [python.org/downloads](https://www.python.org/downloads/). On the installer's first screen, tick **Add python.exe to PATH**, then click **Install Now**.
3. **Start the terminal.** In the folder, double-click **`start.bat`**. If Windows says "Windows protected your PC", click **More info**, then **Run anyway**. The first start installs what it needs (a minute or two), then the terminal opens in its own window and a **Paper Trading Terminal** shortcut appears on your desktop.
4. **Connect a paper account.** The terminal walks you through it: make a free account at [Alpaca](https://app.alpaca.markets/signup) (no bank details or deposit for paper trading), generate API keys, and paste them in. You get $100,000 of fake money. Your keys stay on your PC.
5. **Optional: turn on the AI coach.** It needs a Claude Pro or Max plan and the free Claude Code program. The terminal shows the steps under **Setup** in the sidebar. Everything else works without it.

After that, just double-click the desktop shortcut. Close the window to stop it.

Don't want to connect an account yet? Click **Open strategy lab** in the sidebar of the welcome screen to see how simple strategies would have done with $5,000 in the past.

### Your first session

1. Pick a stock on the **Trade** tab and read the score box above the chart. Open **What do these lines mean?** under the chart.
2. Make **your call**: buy, sell or wait, and write why in one line.
3. Press **Compare with the AI**. The AI makes its own call without seeing yours, then **Critique my reasoning** checks whether what you wrote is true on the chart.
4. If you want to try it, **Fill the order ticket**, check the numbers, and place a small trade with a stop-loss. Nothing is sent until you press **Place order**.
5. Look at the **Journal** tab over the next days. Press **Sync paper fills** to see what actually filled.

If an order ever shows as "unknown" (for example your internet dropped while sending), don't send it again. Wait two minutes and press **Sync paper fills**: the terminal asks Alpaca what happened and unblocks trading on its own.

## Other AI options (advanced)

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
