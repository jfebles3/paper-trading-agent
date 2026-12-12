"""Paper trading terminal: chart, order ticket, positions, a trade journal and an AI coach.

Run: streamlit run terminal.py
Every order goes through the same guardrails as the agent's.
"""
import json
import os
import sqlite3
import execution
import providers
import research_ui

import altair as alt
import pandas as pd
import streamlit as st

import agent
import coach
import guardrails
from config import load as load_config, load_dotenv, save_env
from indicators import CHART_BARS, PATTERNS, add_all, levels, likely_range, pattern_record, range_record, signal

st.set_page_config(page_title="Paper Trading Terminal", layout="wide")
load_dotenv()

ALPACA_STEPS = """1. Sign up free at [alpaca.markets](https://app.alpaca.markets/signup). A paper (fake money) account
   needs no bank details and no deposit.
2. Log in. At the top left, make sure the account switcher says **Paper**, not Live.
3. On the home page, find **API Keys** and click **Generate New Keys**.
4. Copy the **Key** and the **Secret** into the boxes below. The secret is only shown once, so if you lose it,
   generate new keys."""

CLAUDE_STEPS = """Choose **Use any chat** on a chart for copy and paste. For automated calls, set AI_BASE_URL and AI_MODEL in .env.\n\nFor the Claude Code option use a **Claude Pro or Max** plan
(claude.ai) and the free **Claude Code** program:
1. Install Claude Code: follow the Windows steps at [claude.com/claude-code](https://claude.com/claude-code).
2. Open the Start menu, type **PowerShell**, open it and run `claude auth login`. Log in with your Claude account
   in the browser page that opens.
3. Come back here and press **Check again**."""

INDICATOR_HELP = """- **Candles**: each one is a day (or 5 / 15 minutes). Green closed higher than it opened, red lower.
- **SMA 50 / SMA 200**: average close over the last 50 / 200 candles. Price above them suggests an uptrend, below a downtrend.
- **EMA 9 / EMA 21**: averages that weigh recent candles more, so they turn sooner. Day traders watch the 9 crossing the 21.
- **Bollinger Bands**: the 20-candle average plus and minus 2 standard deviations. Price at a band is stretched;
  bands squeezing together often come before a big move.
- **VWAP** (intraday): the average price paid today, weighted by volume. Price above it: buyers in control today.
- **Support / resistance** (dashed lines): prices where the chart turned around at least twice. Support (green) is below
  the price, where buyers stepped in before; resistance (red) is above, where sellers did. Price often pauses there,
  and a clean break through one can start a bigger move. "3x" means price turned there 3 times.
- **RSI**: how fast price moved lately, 0 to 100. Above 70 it ran up fast, below 30 it dropped fast.
- **MACD**: the gap between the 12 and 26 candle EMAs (blue) and its 9-candle average (orange). Blue crossing above
  orange: momentum turning up. The bars show the gap between them.
- **Candle patterns** (triangles): classic shapes like a *hammer* (long lower wick after a drop: buyers pushed back)
  or *engulfing* (one candle's body swallows the last one's). Each shows how often it worked on this chart.
- **Likely range** (shaded cone on the right): where price stayed about 2 times in 3 over the next 10 candles, based
  on how much it has been moving. It shows how far price might go, not which way.
- **AI suggestion**: the coach reads all of this and suggests buy, sell or wait, drawn as entry (blue), stop (red)
  and target (green). Code checks it first, and it only fills in the ticket: you decide and press Place order.
- **Signal score**: adds one point per indicator that leans up and takes one away per indicator that leans down,
  from -5 to +5. It summarizes the chart; it doesn't predict it.
- **Your call first**: before the AI's suggestion, you pick buy, sell or wait and say why. The AI then says where it
  agrees or differs, and the Journal tab tracks your calls and the AI's against what the price did next.
- **Volume** is from the IEX exchange only (free data feed), so it's a fraction of total market volume.
- Intraday times are New York time. The market is open 9:30am to 4:00pm on weekdays."""

UP, DOWN, BLUE, MUTED = "#27c485", "#f0616d", "#578bfa", "#5b616e"  # same palette as .streamlit/config.toml
LINE_COLORS = {"SMA 50": "#f4b000", "SMA 200": BLUE, "EMA 9": "#4cc9f0", "EMA 21": "#b18cfe",
               "BB upper": "#a8acb3", "BB lower": "#a8acb3", "VWAP": "#e8e9eb"}
OVERLAYS = {"Moving averages": ["SMA 50", "SMA 200"], "EMA 9/21": ["EMA 9", "EMA 21"],
            "Bollinger Bands": ["BB upper", "BB lower"], "VWAP": ["VWAP"], "Support/resistance": [],
            "Candle patterns": [], "Likely range": []}
DEFAULT_OVERLAYS = {True: ["EMA 9/21", "VWAP", "Candle patterns", "Likely range"],  # intraday
                    False: ["Moving averages", "Support/resistance", "Candle patterns", "Likely range"]}
BEGINNER_OVERLAYS = {True: ["EMA 9/21", "VWAP", "Likely range"],  # intraday
                     False: ["Moving averages", "Support/resistance", "Likely range"]}
MAX_GAP = {True: 0.01, False: 0.03}  # furthest a suggested entry may be from the price: intraday, daily
AHEAD = 10  # candles the likely range looks ahead

TIMEFRAMES = {"Daily": ("1Day", "day", "daily"), "15 min": ("15Min", "bar", "15-minute"),
              "5 min": ("5Min", "bar", "5-minute")}  # label: (Alpaca timeframe, unit for text, chart name)


@st.cache_resource
def get_broker():
    from broker import AlpacaPaper
    return AlpacaPaper()


@st.cache_data(ttl=60, show_spinner=False)
def load_bars(symbol, count=300, timeframe="1Day"):
    df = pd.DataFrame(get_broker().bars(symbol, count, timeframe))
    if df.empty:
        return df
    if timeframe == "1Day":
        df["date"] = pd.to_datetime(df["date"])
    else:  # Alpaca sends UTC; show New York time, when the market's hours are
        df["date"] = pd.to_datetime(df["date"], utc=True).dt.tz_convert("America/New_York").dt.tz_localize(None)
    return add_all(df, intraday=timeframe != "1Day")


@st.cache_data(ttl=300, show_spinner=False)
def load_history():
    return get_broker().portfolio_history("3M")


def price_charts(df, found_levels, lines, intraday=False, patterns=False, cone=None, plan=None):
    """Candles with the picked overlays, then RSI, MACD and volume, as separate charts so each fills the column.
    The x axis is one slot per candle, so nights and weekends don't leave gaps. cone (from likely_range) adds
    empty slots after the last candle; plan (an AI suggestion) draws its entry, stop and target."""
    df = df.assign(when=df["date"].dt.strftime("%b %d %H:%M" if intraday else "%b %d"))
    ticks = list(df["when"].iloc[::max(1, len(df) // 6)])
    slots = list(df["when"])
    if cone is not None:
        cone = cone.assign(when=[df["when"].iloc[-1]] + [f"+{n}" for n in cone["step"].iloc[1:]])
        slots += list(cone["when"].iloc[1:])
    x = alt.X("when:O", title=None, sort=None, scale=alt.Scale(domain=slots),
              axis=alt.Axis(values=ticks + slots[-1:] if cone is not None else ticks, labelAngle=0))
    base = alt.Chart(df).encode(x=x)
    up_down = alt.condition("datum.open <= datum.close", alt.value(UP), alt.value(DOWN))
    wick = base.mark_rule().encode(y=alt.Y("low:Q", scale=alt.Scale(zero=False), title="Price ($)"),
                                   y2="high:Q", color=up_down)
    body = base.mark_bar(size=4).encode(y="open:Q", y2="close:Q", color=up_down)
    layers = [wick, body]
    if lines:
        layers.append(base.transform_fold(lines, as_=["line", "value"]).mark_line().encode(
            y="value:Q", color=alt.Color("line:N", title=None, legend=alt.Legend(orient="top-left"), scale=alt.Scale(
                domain=lines, range=[LINE_COLORS[name] for name in lines]))))
    if found_levels:
        layers.append(alt.Chart(pd.DataFrame(found_levels)).mark_rule(strokeDash=[6, 4]).encode(
            y="price:Q", tooltip=["kind:N", "price:Q", "touches:Q"], color=alt.Color(
                "kind:N", legend=None, scale=alt.Scale(domain=["support", "resistance"], range=[UP, DOWN]))))
    if patterns:
        marks = df[df["Pattern"] != ""].assign(
            y=lambda d: [low * 0.99 if PATTERNS[p] > 0 else high * 1.01
                         for p, low, high in zip(d["Pattern"], d["low"], d["high"])],
            up=lambda d: [PATTERNS[p] > 0 for p in d["Pattern"]])
        for up, shape, color in ((True, "triangle-up", UP), (False, "triangle-down", DOWN)):
            layers.append(alt.Chart(marks[marks["up"] == up]).mark_point(shape=shape, filled=True, size=60, color=color)
                          .encode(x=x, y="y:Q", tooltip=["when:N", "Pattern:N"]))
    if cone is not None:
        layers.append(alt.Chart(cone).mark_area(opacity=0.25, color=BLUE).encode(
            x=x, y="low:Q", y2="high:Q", tooltip=[alt.Tooltip("low:Q", format="$.2f"), alt.Tooltip("high:Q", format="$.2f")]))
    if plan and plan["action"] != "wait":
        rows = [("Entry", plan["entry"])] + ([("Stop", plan["stop"]), ("Target", plan["target"])]
                                             if plan["action"] == "buy" else [])
        if plan["action"] == "buy":  # shaded risk and reward zones, like a position tool
            layers.append(alt.Chart(pd.DataFrame([
                {"y": plan["stop"], "y2": plan["entry"], "zone": "risk"},
                {"y": plan["entry"], "y2": plan["target"], "zone": "reward"}])).mark_rect(opacity=0.12).encode(
                y="y:Q", y2="y2:Q", color=alt.Color("zone:N", legend=None, scale=alt.Scale(
                    domain=["risk", "reward"], range=[DOWN, UP]))))
        layers.append(alt.Chart(pd.DataFrame(rows, columns=["AI plan", "price"])).mark_rule(strokeWidth=2).encode(
            y="price:Q", tooltip=["AI plan:N", alt.Tooltip("price:Q", format="$.2f")],
            color=alt.Color("AI plan:N", legend=alt.Legend(orient="top-right"), scale=alt.Scale(
                domain=["Entry", "Stop", "Target"], range=[BLUE, DOWN, UP]))))
        layers.append(alt.Chart(pd.DataFrame([{"when": df["when"].iloc[-1], "price": plan["entry"]}])).mark_point(
            shape="triangle-up" if plan["action"] == "buy" else "triangle-down", filled=True, size=220,
            color=BLUE if plan["action"] == "buy" else "#f4b000").encode(x=x, y="price:Q"))
    candles = alt.layer(*layers).resolve_scale(color="independent").properties(height=340)
    rsi_chart = alt.layer(
        base.mark_line(color="#b18cfe").encode(y=alt.Y("RSI:Q", title="RSI", scale=alt.Scale(domain=[0, 100]))),
        alt.Chart(pd.DataFrame({"y": [30, 70]})).mark_rule(strokeDash=[4, 4], color=MUTED).encode(y=alt.Y("y:Q", title=None)),
    ).properties(height=100)
    macd_chart = alt.layer(
        base.mark_bar(size=3).encode(y=alt.Y("MACD hist:Q", title="MACD"), color=alt.condition(
            "datum['MACD hist'] >= 0", alt.value(UP + "88"), alt.value(DOWN + "88"))),
        base.mark_line(color=BLUE).encode(y="MACD:Q"),
        base.mark_line(color="#f4b000").encode(y="MACD signal:Q"),
    ).properties(height=100)
    volume = base.mark_bar(size=4, color=MUTED).encode(y=alt.Y("volume:Q", title="Volume", axis=alt.Axis(format="~s", tickCount=2))).properties(height=80)
    return candles, rsi_chart, macd_chart, volume


def your_call(key, symbol, bars, bar, chart_name, timeframe, price, held, max_gap):
    """You pick buy, sell or wait and say why, then the AI suggests and compares. Returns the AI's idea, if any."""
    ideas = st.session_state.setdefault("ideas", {})
    st.markdown("**Your call first** · The coach receives the chart and holdings only.")
    left, right = st.columns([2, 3])
    mine = left.radio("Your call", ["buy", "sell", "wait"], index=None, horizontal=True, key=f"mine:{key}",
                      label_visibility="collapsed")
    why = right.text_input("Why?", key=f"why:{key}", max_chars=coach.MAX_TEXT_CHARS, label_visibility="collapsed",
                           placeholder="Why? e.g. price bounced off support and RSI is rising")
    with st.expander("Use any chat · copy and paste"):
        st.caption("This prompt shares the symbol, chart and shares held. Only copy it to a provider you trust.")
        if mine and why.strip():
            request = coach.suggest_prompt(symbol, coach.chart_facts(bars, bar), chart_name, held, max_gap)
            st.code(coach.SYSTEM + "\n" + request + "\nReturn only JSON matching " + coach.SUGGEST_SCHEMA,
                    language=None)
        pasted = st.text_input("Paste the JSON reply", key=f"reply:{key}:{bars['date'].iloc[-1]}", max_chars=12000)
        manual = st.button("Check pasted idea", disabled=not (mine and why.strip() and pasted))
    if st.button("Compare with the AI", type="primary", disabled=not (mine and why.strip()),
                 help="The coach reads every indicator here, suggests buy, sell or wait with an entry, stop and "
                      "target drawn on the chart, and an independent explanation. Your call is kept out of this prompt.") or manual:
        settings = load_config()["coach"]
        prompt = coach.suggest_prompt(symbol, coach.chart_facts(bars, bar), chart_name, held, max_gap)
        with st.spinner("The coach is reading the chart..."):
            try:
                if manual:
                    idea = coach.validated(coach.decode(pasted), price, held, max_gap)
                    provider = "pasted"
                else:
                    idea = coach.suggest(prompt, price, held, max_gap, settings["model"], settings["calls_per_hour"])
                    provider = os.getenv("AI_MODEL") if os.getenv("AI_BASE_URL") else "Claude Code / " + settings["model"]
            except coach.OffTopic as e:
                agent.log({"type": "coach_refusal", "button": "Compare with the AI", "prompt": prompt}, agent.LOG_PATH)
                st.warning(str(e))
            except coach.CoachError as e:
                st.error(f"Coach unavailable: {e}")
            else:
                ideas[key] = {**idea, "mine": mine, "at": bars["date"].iloc[-1], "why": why.strip()}
                agent.log({"type": "call", "symbol": symbol, "timeframe": timeframe, "price": price, "mine": mine,
                           "my_reason": why.strip(), "provider": provider, "blind": not manual, "bar_time": str(bars["date"].iloc[-1]), "ai": idea["action"], "confidence": idea["confidence"],
                           **{k: idea[k] for k in ("entry", "stop", "target")}}, agent.LOG_PATH)
    idea = ideas.get(key)
    if idea:
        color = {"buy": "green", "sell": "orange"}
        line = (f"You: **:{color.get(idea['mine'], 'gray')}[{idea['mine'].upper()}]** · AI: "
                f"**:{color.get(idea['action'], 'gray')}[{idea['action'].upper()}]** ({idea['confidence']} confidence)")
        if idea["action"] == "buy":
            risk, reward = idea["entry"] - idea["stop"], idea["target"] - idea["entry"]
            line += (f"  \nEntry ${idea['entry']:,.2f} · stop ${idea['stop']:,.2f} · target ${idea['target']:,.2f}"
                     f" · risks ${risk:,.2f} a share to make ${reward:,.2f} (1 : {reward / risk:.1f})")
        elif idea["action"] == "sell":
            line += f"  \nSell at ${idea['entry']:,.2f}"
        st.markdown(line)
        ago = int((bars["date"] > idea["at"]).sum())
        if ago:
            st.caption(f"Made {ago} {bar}{'s' if ago > 1 else ''} ago; the chart has moved since.")
        st.text(idea["answer"])
        st.caption(f"Your original reason · {idea['why']}")
        coach_panel(f"critique:{key}:{idea['at']}", "Critique my reasoning",
                    lambda: coach.critique_prompt(symbol, coach.chart_facts(bars, bar), chart_name,
                                                  idea["mine"], idea["why"], idea))
        if idea["action"] != "wait" and st.button("Fill the order ticket", help="Copies this plan into the ticket. "
                                                  "Nothing is sent until you write your reason and press Place order."):
            try:
                if ago or coach.check_suggestion(idea, price, held, max_gap):
                    raise coach.CoachError("The plan is stale. Compare again with the latest chart.")
                st.session_state.setdefault("fills", {})[symbol] = coach.ticket_fill(
                    idea, equity, held, guardrails.MAX_POSITION_PCT)
            except coach.CoachError as err:
                st.warning(str(err))
            else:
                st.rerun()
        st.caption("An idea from an AI reading indicators, checked in code for sensible prices. Not advice and "
                   "not a forecast: decide for yourself.")
    return idea


def chart_panel(symbol, timeframe, bar, chart_name, advanced):
    """The read box, the chart and the explanations. Runs as a fragment, so it can refresh on its own."""
    bars = load_bars(symbol, 300, timeframe)
    if bars.empty:
        st.warning(f"No price history for {symbol}.")
        return
    intraday = timeframe != "1Day"
    last, price = bars.iloc[-1], broker.latest_price(symbol)
    held = positions.get(symbol, {}).get("qty", 0)
    with st.container(border=True):
        score, label, reasons = signal(bars, bar)
        color = {"Bullish": "green", "Bearish": "red"}.get(label, "gray")
        st.markdown(f"**Signal: :{color}[{label}]** ({score:+d} on a scale of -5 to +5). "
                    "A summary of the indicators, not a prediction.")
        with st.expander("Why this score?"):
            st.markdown("\n".join(f"- **{p:+d}** {text}" for p, text in reasons))
        idea = your_call(f"{symbol}:{timeframe}", symbol, bars, bar, chart_name, timeframe, price, held,
                         MAX_GAP[intraday])
    options = [o for o in OVERLAYS if intraday or o != "VWAP"] if advanced else BEGINNER_OVERLAYS[intraday]
    picked = st.multiselect("Show on chart", options,
                            default=DEFAULT_OVERLAYS[intraday] if advanced else BEGINNER_OVERLAYS[intraday])
    shown = bars.tail(CHART_BARS)
    found = levels(shown) if "Support/resistance" in picked else []
    cone = likely_range(bars, AHEAD) if "Likely range" in picked else None
    candles, rsi_chart, macd_chart, volume = price_charts(
        shown, found, [line for o in picked for line in OVERLAYS[o]], intraday, "Candle patterns" in picked, cone, idea)
    for chart in (candles, rsi_chart, macd_chart, volume) if advanced else (candles, rsi_chart, volume):
        st.altair_chart(chart, width="stretch")
    if market_open:
        st.caption(f"Updates every minute while the market is open. Last candle: {last['date']:{'%b %d %H:%M' if intraday else '%b %d'}}.")
    if "Support/resistance" in picked:
        for kind, color in (("support", "green"), ("resistance", "red")):
            prices = ", ".join(f"${lv['price']:,.2f} ({lv['touches']}x)" for lv in found if lv["kind"] == kind)
            st.markdown(f":{color}[**{kind.title()}**] (dashed {color} lines): {prices or 'none found nearby'}")
    if cone is not None:
        inside, checked = range_record(bars, AHEAD)
        st.markdown(f":blue[**Likely range**] (shaded cone) in {AHEAD} {bar}s: ${cone['low'].iloc[-1]:,.2f} to "
                    f"${cone['high'].iloc[-1]:,.2f}. It shows how far, not which way."
                    + (f" On this chart, price ended inside it {inside:.0%} of the time ({checked} checks; "
                       "about 67% is right)." if checked else ""))
    if "Candle patterns" in picked:
        record = pattern_record(bars)
        st.markdown("**Candle patterns** (triangles), how often each moved the expected way within 5 "
                    f"{bar}s on this chart: " + ("; ".join(
                        f"{name} {hit:.0%} of {n} times (any {bar}: {base:.0%})"
                        for name, (n, hit, base) in record.items()) or "none found"))
    coach_panel(f"chart:{symbol}:{timeframe}:{last['date']}", "Explain this chart",
                lambda: coach.explain_chart_prompt(symbol, coach.chart_facts(bars, bar), chart_name))
    with st.expander("What do these lines mean?"):
        st.markdown(INDICATOR_HELP)


@st.cache_data(ttl=600, show_spinner="Checking coach configuration...")
def coach_status():
    return coach.status()


def coach_checklist():
    ready, message = coach_status()
    st.text(f"AI coach · {message}")
    if not ready:
        st.markdown(CLAUDE_STEPS)
    if st.button("Check again", key="check-claude"):
        coach_status.clear()
        st.rerun()


def setup_page(error):
    """Shown until the terminal can reach Alpaca: connect a paper account by pasting its keys."""
    st.title("Welcome to your paper trading terminal")
    st.caption("Try the $5,000 strategy lab from the sidebar without connecting an account.")
    st.sidebar.button("Open strategy lab", on_click=show_lab)
    st.markdown("You'll practice trading with **fake money** on a free Alpaca paper account. "
                "Connect one to start: it takes about five minutes.")
    with st.container(border=True):
        st.subheader("1. Connect your Alpaca paper account")
        st.markdown(ALPACA_STEPS)
        with st.form("keys"):
            key_id = st.text_input("Key").strip()
            secret = st.text_input("Secret", type="password").strip()
            if st.form_submit_button("Connect", type="primary"):
                if not (key_id and secret):
                    st.error("Paste both the key and the secret.")
                else:
                    from broker import AlpacaPaper, KEYS
                    previous = {k: os.environ[k] for k in KEYS if k in os.environ}
                    os.environ.update(dict(zip(KEYS, (key_id, secret))))
                    try:
                        AlpacaPaper().account()
                    except (RuntimeError, OSError) as e:
                        for k in KEYS:
                            os.environ.pop(k, None)
                        os.environ.update(previous)
                        st.error(f"Alpaca didn't accept these keys. Check you copied paper keys, not live ones. ({e})")
                    else:
                        save_env(dict(zip(KEYS, (key_id, secret))))  # remembered for next time, in .env on this PC
                        get_broker.clear()
                        st.rerun()
        st.caption("The keys are saved only on this computer, in the .env file in this folder.")
    with st.container(border=True):
        st.subheader("2. The AI coach (optional)")
        coach_checklist()
    with st.expander("Details of the connection problem"):
        st.code(error, language=None)


def coach_panel(key, label, make_prompt):
    """A button that asks the coach. The answer stays on screen until key changes (a new symbol, order or trade)."""
    answers = st.session_state.setdefault("coach", {})
    if st.button(label, key=f"coach-{label}", help="Sends your question and relevant data to the configured coach. Usage charges may apply."):
        settings, prompt = load_config()["coach"], make_prompt()
        with st.spinner("The coach is thinking..."):
            try:
                answers[key] = coach.ask(prompt, settings["model"], settings["calls_per_hour"])
            except coach.OffTopic as e:
                agent.log({"type": "coach_refusal", "button": label, "prompt": prompt}, agent.LOG_PATH)
                st.warning(str(e))
            except coach.CoachError as e:
                st.error(f"Coach unavailable: {e}")
    if key in answers:
        with st.container(border=True):
            st.text(answers[key])


def read_log(kind):
    """Log entries of one type: "order" (the journal) or "call" (your calls vs the AI's)."""
    records, skipped = execution.journal(agent.LOG_PATH, kind)
    if skipped:
        st.warning(f"Skipped {skipped} unreadable journal line(s). The original file is unchanged.")
    return records


def show_lab():
    st.session_state.lab = not st.session_state.get("lab", False)


if st.session_state.get("lab"):
    st.button("Back to terminal", on_click=show_lab)
    research_ui.render()
    st.stop()


# --- account ---------------------------------------------------------------
try:
    broker = get_broker()
    account, positions = broker.account(), broker.positions()
    open_orders, market_open = broker.open_orders(), broker.market_open()
except (RuntimeError, OSError) as e:  # missing/wrong keys or no connection
    setup_page(str(e))
    st.stop()

equity = account["equity"]
if not guardrails.positive(equity):
    st.error("Account equity is unavailable or nonpositive. Check the account directly at Alpaca.")
    st.button("Open strategy lab", on_click=show_lab)
    st.stop()
with st.sidebar:
    st.metric("Equity", f"${equity:,.2f}", f"{equity - account['last_equity']:+,.2f} today")
    st.caption(f"Single-symbol cap ${equity * guardrails.MAX_POSITION_PCT:,.2f} at your broker balance.")
    st.button("Open strategy lab", on_click=show_lab)
    st.metric("Cash", f"${account['cash']:,.2f}")
    st.metric("Buying power", f"${account['buying_power']:,.2f}")
    st.write(f"Market is **{'open' if market_open else 'closed'}**.")
    with st.expander("Setup"):
        coach_checklist()
    advanced = st.toggle("Advanced view", help="Shows every indicator (MACD, Bollinger Bands, candle patterns...). "
                         "The beginner view keeps the chart to a few.")
    st.caption("Alpaca paper account: fake money. Nothing here is investment advice.")

if "flash" in st.session_state:
    st.success(st.session_state.pop("flash"))

trade_tab, positions_tab, journal_tab = st.tabs(["Trade", "Positions & orders", "Journal"])

# --- trade -----------------------------------------------------------------
with trade_tab:
    symbol = st.selectbox("Symbol", sorted(guardrails.WATCHLIST))
    price = broker.latest_price(symbol)
    chart_col, ticket_col = st.columns([3, 2], gap="large")

    with chart_col:
        timeframe, bar, chart_name = TIMEFRAMES[st.radio(
            "Chart", list(TIMEFRAMES), horizontal=True,
            help="Daily candles suit swing trading (days to weeks). 5 and 15 minute candles suit day trading.")]
        # While the market is open only this part reruns each minute, so the ticket keeps what you typed.
        st.fragment(chart_panel, run_every=60 if market_open else None)(symbol, timeframe, bar, chart_name, advanced)
        with st.expander("Company research · optional"):
            st.caption("One current Financial Modeling Prep profile per click. Coverage depends on your plan. "
                       "These facts stay separate from orders and historical tests.")
            if st.button("Look up company"):
                try:
                    st.json(providers.company(symbol))
                except RuntimeError as err:
                    st.info(str(err))
    bars = load_bars(symbol, 300, timeframe)

    with ticket_col:
        st.subheader("Order ticket")
        st.write(f"{symbol} last trade: **${price:,.2f}**")
        # Values copied from an AI suggestion; widgets have no keys, so new defaults redraw them.
        fill = st.session_state.get("fills", {}).get(symbol, {})
        if fill:
            st.info("Filled from an AI suggestion. Check the price, quantity and risk, "
                    "then write in your own words why you agree.")
        side = st.radio("Side", ["buy", "sell"], index=["buy", "sell"].index(fill.get("side", "buy")), horizontal=True)
        qty = st.number_input("Shares", min_value=1, value=fill.get("qty", 1), step=1)
        order_type = st.radio("Order type", ["market", "limit"], index=1 if fill else 0, horizontal=True,
                              help="Market orders may fill at a different price. Limits may never fill.")
        limit_price = stop_loss = take_profit = None
        if order_type == "limit":
            limit_price = st.number_input("Limit price ($)", min_value=0.01, value=fill.get("limit", round(price, 2)),
                                          format="%.2f")
        if side == "buy":
            if st.checkbox("Add a stop-loss", value="stop" in fill,
                           help="Triggers a sell. The fill can be lower after a gap."):
                stop_loss = st.number_input("Stop price ($)", min_value=0.01,
                                            value=fill.get("stop", round(price * 0.95, 2)), format="%.2f")
            if st.checkbox("Add a take-profit", value="target" in fill,
                           help="Sells automatically if the price rises to this level."):
                take_profit = st.number_input("Take-profit price ($)", min_value=0.01,
                                              value=fill.get("target", round(price * 1.10, 2)), format="%.2f")
        if st.session_state.pop("clear_reason", False):  # empty the box after a sent order, before it's drawn
            st.session_state.reason = ""
        reason = st.text_area("Why this trade?", key="reason", max_chars=coach.MAX_TEXT_CHARS,
                              placeholder="Your plan: why now, and when you'll get out.")

        entry = limit_price or price
        value = qty * entry
        st.write(f"Estimated {'cost' if side == 'buy' else 'proceeds'}: **${value:,.2f}** ({value / equity:.1%} of equity)")
        if stop_loss and stop_loss < entry:
            risk = (entry - stop_loss) * qty
            st.write(f"At the exact stop price, the estimated loss is **${risk:,.2f}** ({risk / equity:.2%} of equity).")
        if take_profit and take_profit > entry:
            st.write(f"If the take-profit hits you gain about **${(take_profit - entry) * qty:,.2f}**.")

        if stop_loss or take_profit:
            st.caption("Day orders can expire at the close. Check remaining protection after fills. A gap can increase losses.")

        order = {"symbol": symbol, "side": side, "qty": int(qty), "type": order_type,
                 "limit_price": limit_price, "stop_loss": stop_loss, "take_profit": take_profit}
        # Manual orders have no per-run limit, so orders_this_run is 0.
        blocked = guardrails.check_order(order, account, positions, price, 0,
                                         open_orders=open_orders, market_open=market_open)
        if blocked:
            st.error(f"Blocked: {blocked}")
        elif not reason.strip():
            st.info("Write why you're making this trade to place it.")

        coach_panel(f"check:{json.dumps(order)}:{reason.strip()}", "Ask the coach about this trade",
                    lambda: coach.check_trade_prompt(coach.order_facts(order, price, equity), reason.strip(),
                                                     "No price history." if bars.empty else coach.chart_facts(bars, bar)))

        if st.button("Place order", type="primary", disabled=bool(blocked) or not reason.strip()):
            try:
                result = execution.place(broker, order, reason.strip(), "manual", agent.LOG_PATH)
            except (RuntimeError, OSError, ValueError, sqlite3.Error) as err:
                st.error(f"Order processing stopped. Check the journal and broker before retrying. {err}")
            else:
                if result["status"] == "submitted":
                    st.session_state.flash = f"Sent: {side} {qty} {symbol} ({order_type}). Status: {result['broker_status']}."
                    st.session_state.clear_reason = True
                    st.session_state.get("fills", {}).pop(symbol, None)
                    st.rerun()
                else:
                    st.error(result["why"])

# --- positions & orders ------------------------------------------------------
with positions_tab:
    st.subheader("Positions")
    if positions:
        st.dataframe(pd.DataFrame([{
            "Symbol": s, "Shares": p["qty"], "Avg cost": p["avg_entry_price"], "Price": p["current_price"],
            "Value": p["market_value"], "P/L": p["unrealized_pl"], "P/L %": p["unrealized_plpc"] * 100,
        } for s, p in positions.items()]), hide_index=True, column_config={
            c: st.column_config.NumberColumn(format="$%.2f") for c in ("Avg cost", "Price", "Value", "P/L")
        } | {"P/L %": st.column_config.NumberColumn(format="%.2f%%")})
    else:
        st.info("No positions yet.")

    st.subheader("Open orders")
    if not open_orders:
        st.caption("None.")
    for o in open_orders:
        price_info = o["limit_price"] or o["stop_price"]
        cols = st.columns([4, 1])
        cols[0].write(f"{o['side']} {o['qty']:g} {o['symbol']} · {o['type']}"
                      + (f" @ ${price_info:,.2f}" if price_info else "") + f" · {o['status']}")
        if cols[1].button("Cancel", key=o["id"]):
            try:
                broker.cancel_order(o["id"])
            except (RuntimeError, OSError) as e:
                st.error(f"Couldn't cancel: {e}")
            else:
                st.session_state.flash = f"Canceled {o['side']} {o['qty']:g} {o['symbol']}."
                st.rerun()

    st.subheader("You vs SPY (last 3 months)")
    history = load_history()
    peak = max([equity] + [record["equity"] for record in history])
    if peak > 0 and equity <= .9 * peak:
        st.warning(f"Review your paper account. Equity is {1-equity/peak:.1%} below the three-month high. "
                   "Deposits and withdrawals can affect this comparison.")
    spy = load_bars("SPY", 70)
    if len(history) < 2 or spy.empty:
        st.caption("Not enough account history yet.")
    else:
        mine = pd.DataFrame(history).assign(date=lambda d: pd.to_datetime(d["date"]))
        both = mine.merge(spy[["date", "close"]], on="date")
        if len(both) < 2:
            st.caption("Not enough account history yet.")
        else:
            both["You"] = (both["equity"] / both["equity"].iloc[0] - 1) * 100
            both["SPY"] = (both["close"] / both["close"].iloc[0] - 1) * 100
            st.line_chart(both.set_index("date")[["You", "SPY"]], y_label="% change")

# --- journal -----------------------------------------------------------------
with journal_tab:
    if st.button("Sync paper fills", help="Read broker states for outstanding tracked orders. Never resends orders."):
        try:
            problems = execution.sync(broker, agent.LOG_PATH)
        except sqlite3.Error as err:  # e.g. an order is being placed at the same moment
            problems = [f"journal busy ({err}). Try again in a moment."]
        if problems:
            st.warning("Unresolved requests. Verify these with Alpaca before retrying. " + " | ".join(problems))
        else:
            st.success("Checked all locally tracked, outstanding orders.")
    entries = read_log("order")
    if any(e.get("status") == "unknown" for e in entries):
        st.error(execution.UNCERTAIN)
    st.caption("Price is an estimate at decision time. Filled quantity and average fill price come from the broker. "
               "Use Sync paper fills for updates. Older entries without tracking IDs remain unverified.")
    if not entries:
        st.info("No trades yet. Every order you or the agent send (or that gets blocked) shows up here.")
    else:
        df = pd.DataFrame(entries[::-1])
        df["source"] = df.get("source", pd.Series(dtype=str)).fillna("agent")  # older agent entries have no source
        columns = [c for c in ("time", "source", "side", "qty", "symbol", "order_type", "price", "status", "broker_status", "filled_qty", "filled_price", "filled_at", "reason", "why", "client_order_id")
                   if c in df]
        st.dataframe(df[columns], hide_index=True, width="stretch")

        st.subheader("Review a trade with the coach")
        trades = {f"{n} · {e.get('time', '')[:19]} · {e.get('side')} {e.get('qty')} {e.get('symbol')} "
                  f"· {e.get('broker_status', e.get('status'))}": e for n, e in enumerate(entries[::-1], 1)}
        picked = dict(trades[st.selectbox("Trade", list(trades))])
        if picked.get("filled_price") and picked.get("filled_qty") and picked.get("filled_at"):
            picked.update(price=picked["filled_price"], qty=picked["filled_qty"], time=picked["filled_at"],
                          status=picked["broker_status"])
        else:
            st.caption("Reviewing the original decision only. No confirmed complete fill is available.")
            picked["status"] = "unverified decision only"
        coach_panel(f"review:{picked.get('time')}:{picked.get('symbol')}:{picked.get('status')}", "Review this trade",
                    lambda: coach.review_trade_prompt(picked, coach.since_facts(load_bars(picked["symbol"]), picked)))

    calls = read_log("call")
    st.subheader("Your calls vs the AI")
    if not calls:
        st.caption("None yet. On the Trade tab, make your call and press Compare with the AI.")
    else:
        now = {sym: broker.latest_price(sym) for sym in {c["symbol"] for c in calls}}
        rows = [{"Time": c["time"][:16].replace("T", " "), "Symbol": c["symbol"], "Chart": c["timeframe"],
                 "Model": c.get("provider", "legacy"), "You": c["mine"], "AI": c["ai"], "Price then": c["price"],
                 "Move since %": (now[c["symbol"]] / c["price"] - 1) * 100} for c in calls[::-1]]
        agree = sum(c["mine"] == c["ai"] for c in calls)
        st.caption(f"You agreed with the AI on {agree} of {len(calls)} calls. Movement since a call is descriptive. "
                   "Different holding periods cannot be compared as an accuracy score.")
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch", column_config={
            "Price then": st.column_config.NumberColumn(format="$%.2f"),
            "Move since %": st.column_config.NumberColumn(format="%+.2f%%")})
