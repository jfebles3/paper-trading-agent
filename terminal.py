"""Paper trading terminal: chart, order ticket, positions, a trade journal and an AI coach.

Run: streamlit run terminal.py
Every order goes through the same guardrails as the agent's.
"""
import json

import altair as alt
import pandas as pd
import streamlit as st

import agent
import coach
import guardrails
from config import load as load_config, load_dotenv
from indicators import rsi, sma

st.set_page_config(page_title="Paper Trading Terminal", layout="wide")
load_dotenv()

SETUP = """**Setup**
1. Make a free account at [alpaca.markets](https://alpaca.markets) and create **paper trading** API keys.
2. In this folder, copy `.env.example` to `.env` and paste the two keys into it.
3. Restart the terminal."""

INDICATOR_HELP = ("**SMA 50 / SMA 200**: average close over the last 50 / 200 trading days. Price above them suggests "
                  "an uptrend, below suggests a downtrend. **RSI**: how fast price moved lately, 0 to 100. Above 70 "
                  "it ran up fast, below 30 it dropped fast. Volume is from the IEX exchange only (free data feed), "
                  "so it's a fraction of total market volume.")


@st.cache_resource
def get_broker():
    from broker import AlpacaPaper
    return AlpacaPaper()


@st.cache_data(ttl=300, show_spinner=False)
def load_bars(symbol, days=300):
    df = pd.DataFrame(get_broker().bars(symbol, days))
    if df.empty:
        return df
    df["date"] = pd.to_datetime(df["date"])
    df["SMA 50"], df["SMA 200"] = sma(df["close"], 50), sma(df["close"], 200)
    df["RSI"] = rsi(df["close"])
    return df


@st.cache_data(ttl=300, show_spinner=False)
def load_history():
    return get_broker().portfolio_history("3M")


def price_charts(df):
    """Candles with moving averages, RSI and volume, as separate charts so each one fills the column."""
    base = alt.Chart(df).encode(x=alt.X("date:T", title=None))
    up_down = alt.condition("datum.open <= datum.close", alt.value("#26a69a"), alt.value("#ef5350"))
    wick = base.mark_rule().encode(y=alt.Y("low:Q", scale=alt.Scale(zero=False), title="Price ($)"),
                                   y2="high:Q", color=up_down)
    body = base.mark_bar(size=4).encode(y="open:Q", y2="close:Q", color=up_down)
    averages = base.transform_fold(["SMA 50", "SMA 200"], as_=["line", "value"]).mark_line().encode(
        y="value:Q", color=alt.Color("line:N", title=None, scale=alt.Scale(range=["#f5a623", "#4a90e2"]),
                                     legend=alt.Legend(orient="top-left")))
    candles = (wick + body + averages).resolve_scale(color="independent").properties(height=320)
    rsi_chart = alt.layer(
        base.mark_line(color="#9b59b6").encode(y=alt.Y("RSI:Q", title="RSI", scale=alt.Scale(domain=[0, 100]))),
        alt.Chart(pd.DataFrame({"y": [30, 70]})).mark_rule(strokeDash=[4, 4], color="gray").encode(y=alt.Y("y:Q", title=None)),
    ).properties(height=110)
    volume = base.mark_bar(size=4, color="#95a5a6").encode(y=alt.Y("volume:Q", title="Volume", axis=alt.Axis(format="~s", tickCount=2))).properties(height=80)
    return candles, rsi_chart, volume


def coach_panel(key, label, make_prompt):
    """A button that asks the coach. The answer stays on screen until key changes (a new symbol, order or trade)."""
    answers = st.session_state.setdefault("coach", {})
    if st.button(label, key=f"coach-{label}", help="Runs Claude Code on your Claude plan. Takes a few seconds."):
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
            st.markdown(answers[key])


def read_journal():
    if not agent.LOG_PATH.exists():
        return []
    lines = agent.LOG_PATH.read_text(encoding="utf-8").splitlines()
    return [e for e in map(json.loads, filter(None, lines)) if e.get("type") == "order"]


# --- account ---------------------------------------------------------------
try:
    broker = get_broker()
    account, positions = broker.account(), broker.positions()
    open_orders, market_open = broker.open_orders(), broker.market_open()
except (RuntimeError, OSError) as e:  # missing/wrong keys or no connection
    st.error(f"Can't reach Alpaca: {e}")
    st.markdown(SETUP)
    st.stop()

equity = account["equity"]
with st.sidebar:
    st.metric("Equity", f"${equity:,.2f}", f"{equity - account['last_equity']:+,.2f} today")
    st.metric("Cash", f"${account['cash']:,.2f}")
    st.metric("Buying power", f"${account['buying_power']:,.2f}")
    st.write(f"Market is **{'open' if market_open else 'closed'}**.")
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
        bars = load_bars(symbol)
        if bars.empty:
            st.warning(f"No price history for {symbol}.")
        else:
            for chart in price_charts(bars.tail(120)):
                st.altair_chart(chart, width="stretch")
            last = bars.iloc[-1]
            st.caption(f"Last close ${last['close']:,.2f} · SMA 50 ${last['SMA 50']:,.2f} · "
                       f"SMA 200 ${last['SMA 200']:,.2f} · RSI {last['RSI']:.0f}")
            coach_panel(f"chart:{symbol}:{last['date']:%Y-%m-%d}", "Explain this chart",
                        lambda: coach.explain_chart_prompt(symbol, coach.chart_facts(bars)))
        with st.expander("What do these lines mean?"):
            st.markdown(INDICATOR_HELP)

    with ticket_col:
        st.subheader("Order ticket")
        st.write(f"{symbol} last trade: **${price:,.2f}**")
        side = st.radio("Side", ["buy", "sell"], horizontal=True)
        qty = st.number_input("Shares", min_value=1, value=1, step=1)
        order_type = st.radio("Order type", ["market", "limit"], horizontal=True,
                              help="Market fills now at the current price. Limit fills only at your price or better.")
        limit_price = stop_loss = take_profit = None
        if order_type == "limit":
            limit_price = st.number_input("Limit price ($)", min_value=0.01, value=round(price, 2), format="%.2f")
        if side == "buy":
            if st.checkbox("Add a stop-loss", help="Sells automatically if the price falls to this level."):
                stop_loss = st.number_input("Stop price ($)", min_value=0.01, value=round(price * 0.95, 2), format="%.2f")
            if st.checkbox("Add a take-profit", help="Sells automatically if the price rises to this level."):
                take_profit = st.number_input("Take-profit price ($)", min_value=0.01,
                                              value=round(price * 1.10, 2), format="%.2f")
        if st.session_state.pop("clear_reason", False):  # empty the box after a sent order, before it's drawn
            st.session_state.reason = ""
        reason = st.text_area("Why this trade?", key="reason", max_chars=coach.MAX_TEXT_CHARS,
                              placeholder="Your plan: why now, and when you'll get out.")

        entry = limit_price or price
        value = qty * entry
        st.write(f"Estimated {'cost' if side == 'buy' else 'proceeds'}: **${value:,.2f}** ({value / equity:.1%} of equity)")
        if stop_loss and stop_loss < entry:
            risk = (entry - stop_loss) * qty
            st.write(f"If the stop hits you lose about **${risk:,.2f}** ({risk / equity:.2%} of equity).")
        if take_profit and take_profit > entry:
            st.write(f"If the take-profit hits you gain about **${(take_profit - entry) * qty:,.2f}**.")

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
                                                     "No price history." if bars.empty else coach.chart_facts(bars)))

        if st.button("Place order", type="primary", disabled=bool(blocked) or not reason.strip()):
            # "type" in the log means the event type; the order's own type goes in order_type.
            event = {"source": "manual", **order, "type": "order", "order_type": order_type,
                     "price": price, "reason": reason.strip()}
            try:
                result = broker.submit_order(symbol, side, int(qty), order_type, limit_price, stop_loss, take_profit)
            except (RuntimeError, OSError) as e:
                agent.log({**event, "status": "rejected", "why": str(e)}, agent.LOG_PATH)
                st.error(f"Order rejected: {e}")
            else:
                agent.log({**event, "status": "submitted", **result}, agent.LOG_PATH)
                st.session_state.flash = f"Sent: {side} {qty} {symbol} ({order_type}). Status: {result['broker_status']}."
                st.session_state.clear_reason = True
                st.rerun()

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
    entries = read_journal()
    if not entries:
        st.info("No trades yet. Every order you or the agent send (or that gets blocked) shows up here.")
    else:
        df = pd.DataFrame(entries[::-1])
        df["source"] = df.get("source", pd.Series(dtype=str)).fillna("agent")  # older agent entries have no source
        columns = [c for c in ("time", "source", "side", "qty", "symbol", "order_type", "price", "status", "reason", "why")
                   if c in df]
        st.dataframe(df[columns], hide_index=True, width="stretch")

        st.subheader("Review a trade with the coach")
        trades = {f"{e.get('time', '')[:16].replace('T', ' ')} · {e.get('side')} {e.get('qty')} {e.get('symbol')} "
                  f"· {e.get('status')}": e for e in entries[::-1]}
        picked = trades[st.selectbox("Trade", list(trades))]
        coach_panel(f"review:{picked.get('time')}:{picked.get('symbol')}", "Review this trade",
                    lambda: coach.review_trade_prompt(picked, coach.since_facts(load_bars(picked["symbol"]), picked)))
