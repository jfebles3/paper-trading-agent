# Paper Trading Terminal  /  Audit and decision guide

12 December 2026  ·  Based on jfebles3/paper-trading-agent main 8db5080

**Keep the app paper-only.** The simplest daily crossover merits forward observation. It depended heavily on one stock and fell 18.2% from a high. The morning rules both lost money. These are simulations of written rules. No AI provider has demonstrated an edge here.

## What a $5,000 account changes

A $500 entry cap can make even one share too expensive. Skip those orders. The 2% daily cutoff blocks new buys at a $100 loss from a $5,000 previous close. It does not close positions or cancel outstanding orders. I added a review warning at a 10% decline from a high. At a $5,000 high that means $4,500. The terminal looks at three months of account history and current equity. The lab considers the entire selected test. This warning is a proposed research threshold. Cash transfers can trigger it.

Coach sizing uses the smaller of the available symbol cap and 1% of equity divided by entry-to-stop distance. That is $50 of planned loss at $5,000. A stop can fill below its trigger. Manual and autonomous orders can lack stops. The lab uses separate rule-based exits.

## Daily results

Each window begins with cash. The later window runs from January 2022 through November 30, 2026. Net change is cumulative after modeled trading costs. The worst drop compares each closing balance with its previous high.

| Rule | End balance | Net change | Worst drop | Sharpe | Closed trades | Average invested |
|---|---:|---:|---:|---:|---:|---:|
| 50/200 crossover | $8,849 | +76.99% | –18.24% | 0.91 | 16 | 44% |
| Crossover plus relative strength | $8,538 | +70.76% | –18.22% | 0.86 | 14 | 41% |
| 55/20 breakout | $6,476 | +29.51% | –7.63% | 0.79 | 85 | 23% |
| Hold SPY | $7,893 | +57.85% | –23.27% | 0.65 | — | — |
| Buy the same seven holdings once | $9,398 | +87.96% | –27.47% | 0.71 | — | — |

- **Concentration.** One NVDA round trip contributed about $1,960 of the crossover’s $3,849 net gain. Rerunning without NVDA returned 39.33%. Applying the same crossover to nine sector ETFs returned 19.51% versus 51.53% for the sector basket. Different cash exposure matters. A rough SPY and cash mix using the crossover's observed average exposure returned 25.61%. That weight is known only after the test.
- **Timing.** The crossover gained 31.7% in 2023 and 43.5% in 2024, then lost 2.9% in 2025 and 3.1% through November 2026. It had five open positions at the end. Starting flat in 2022 avoided much of that year's selloff.
- **Stress tests.** Quadrupling costs reduced 76.99% to 76.23%. Waiting an extra session gave 79.88%. A 5% cap gave 34.69% with a 10.48% worst drop. In 1,000 simulated years assembled from 10-session blocks of returns, the worst 5% of crossover drawdowns averaged 24.05%. This resamples the same market history and cannot capture every future risk.
- **Earlier sample.** From 2014 through 2021, crossover returned 345.26%, relative strength 311.30%, breakout 57.40% and SPY 178.41%. The seven-holding basket gained 1,418.38%. Choosing today's successful stocks in hindsight severely biases that comparison.

## Morning results

42 mornings from October 14 through December 11, 2026. Each rule waits for a completed candle above the 9:30–10:00 a.m. New York range high. It buys at the next bar's open and exits at 11 a.m. Each symbol gets one attempt. Up to three entries and their exits are modeled. This is a separate experiment from the CLI order cap.

| Candle | Completed trades | Base net | Higher costs | Extra bar delay | Worst morning-end drop |
|---|---:|---:|---:|---:|---:|
| 5 minutes | 44 | –0.013% | –0.928% | –0.125% | –0.374% |
| 15 minutes | 32 | –0.282% | –0.915% | –0.301% | –0.452% |

Holding cash returned zero. Buying SPY at 9:30 and selling at 11 each morning lost 7.12% with much higher exposure and turnover. Of 39 zero-volume bars, none coincided with a base fill. Two delayed five-minute trades had flagged entry or exit bars. Treat all intraday results as preliminary. Morning-end balances omit losses that recovered before 11.

## What changed after the Reels review

| Finding | Change and remaining limits |
|---|---|
| Backtest timing and bad prices | Completed daily closes generate signals for the next open. Ties use alphabetic order. Quantities use the last known close with 1% room for gaps. Reject unaffordable openings. Check dates, OHLC, volume, missing observations and large price jumps. No simulated stop and target on a single candle, so the test cannot validate bracket outcomes. |
| Correlated indicators | Test a simple trend rule separately from the extra 20-session SPY filter. Their daily returns correlated 0.994 in the later window. Treating these as independent confirmations would overstate the evidence. The chart's indicator score remains educational. |
| AI confirmation bias | The automatic comparison withholds your answer and asks for contrary evidence. Pasted replies are labeled separately. A call can fill a ticket after checks. You still review and place it. The independent CLI agent now defaults to dry-run. |
| False confidence about fills | The original local history contained one unverified submission. New requests record an ID before sending. Journal sync reads cumulative broker fills. A timeout blocks new submissions until resolved. Legacy entries, individual partial executions and attached exit legs still need independent reconciliation. |
| Limits and failure modes | Recheck account, pending orders, clock, holdings and price before submission. Reject nonfinite prices, invalid quantities, stale open-market buy quotes and rounded invalid stops. Simulated orders reserve share capacity and buying power. Market prices may move after checks. Different app copies and outside trades can still race. |
| Free data and AI choice | The lab works without keys. Optional current FMP profiles stay out of historical tests. Claude Code, hosted or local Chat Completions endpoints and manually pasted replies provide different paths. Only compatible tool-calling models can run the automatic loop. |

The course, hiring, weather and valuation clips supplied ideas for education or data timing. They supplied no verified equity returns. Short pairs remain outside the long-only limits. No creator's reported Sharpe or profit factor was used as a target.

## Methods and reproducibility

[Yahoo Finance history](https://finance.yahoo.com/quote/SPY/history/) supplied public chart observations for AAPL, AMZN, GOOGL, META, MSFT, NVDA, QQQ and benchmark SPY. The independent universe check uses XLB, XLE, XLF, XLI, XLK, XLP, XLU, XLV and XLY in the same period. Daily data starts May 18, 2012 to warm up the indicators. The files were checked for internal consistency. Prices and corporate actions have not been verified against an independent vendor.

The crossover buys on an upward 50/200-day moving-average cross and exits on a downward cross. Relative strength adds a requirement to outperform SPY over 20 sessions at entry. Breakout buys above the prior 55 closing prices and exits below the prior 20. Daily exits take priority over entries within three fills per session. Excess exits carry forward. Existing positions can grow beyond the entry cap. Daily buys pause on a 2% opening loss relative to the prior close.

Assume 0.05% per fill, stressed at 0.20%. Use split-adjusted signals and recover whole-share purchasing power from reported split ratios. Nonstandard corporate actions such as Google's 2014 distribution remain approximate. Dividends accrue on the ex-date. No cash interest, taxes, data or model charges. Value open positions at the last close. Opening prices approximate execution. No quote spreads beyond the cost allowance, order book, latency, partial fills or auction simulation. The live chart uses Alpaca IEX data, so signals can differ.

[evidence.json](evidence.json) contains settings, normalized data hashes, return curves, correlations, annual results and sensitivity checks. See [README](README.md) for the commands. The offline test suite passed 102 tests including Streamlit flows and mocked broker and model calls. A repeat run produced identical evidence. No paid endpoint, authenticated brokerage submission or live-money route was tested.

## How to judge progress

1. **Net return** tells you how much the account gained after costs. Compare with cash, SPY and holding the same assets over identical dates.
2. **Worst drawdown** tells you how much you would have watched disappear from a previous high. Review at 10%. A strong finish can hide a difficult decline.
3. **Sharpe** compares average daily return with the bumpiness of daily results, annualized here using 252 days and zero interest. Compare it alongside drawdown and time invested. **Win rate** only counts how often you won. The crossover won half of its completed trades.
4. **Forward evidence** means locking the rule before gathering new observations. Track skipped signals and fills as well as wins. Keep daily and morning journals separate. Compare AI and rules on identical opportunities and include API bills. Short samples or a few exceptional winners are inconclusive.

Start free. Consider paid historical quotes and point-in-time membership data only when better execution or survivorship estimates could change a decision. A paid model is useful only if it earns its cost in a controlled comparison. Before considering real money, independently verify data, reconcile every fill, exercise failure recovery and require stable forward results through multiple conditions within a preselected loss budget. [Alpaca documents simulation limits](https://docs.alpaca.markets/us/docs/paper-trading) including latency slippage and dividends. The current evidence does not support enabling live orders.
