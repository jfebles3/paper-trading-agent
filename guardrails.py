"""Hard limits checked in code before any order reaches the broker.

The model never sees or edits these values at runtime. It only gets told when
an order was blocked and why.
"""

WATCHLIST = {"AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "SPY", "QQQ"}
MAX_POSITION_PCT = 0.10      # one symbol can be at most 10% of equity
MAX_ORDERS_PER_RUN = 3
DAILY_LOSS_LIMIT_PCT = 0.02  # no new buys once equity is down 2% from yesterday's close


def check_order(order, account, positions, price, orders_this_run):
    """Return None if the order is allowed, otherwise the reason it was blocked."""
    symbol, side, qty = order["symbol"], order["side"], order["qty"]

    if symbol not in WATCHLIST:
        return f"{symbol} is not on the watchlist"
    if side not in ("buy", "sell"):
        return f"side must be buy or sell, got {side!r}"
    if not isinstance(qty, int) or qty < 1:
        return "qty must be a whole number of at least 1"
    if orders_this_run >= MAX_ORDERS_PER_RUN:
        return f"already placed {MAX_ORDERS_PER_RUN} orders this run"

    held = positions.get(symbol, {}).get("qty", 0)
    if side == "sell":
        if qty > held:
            return f"can't sell {qty} {symbol}: only {held:g} held (no short selling)"
        return None  # selling shares you own only lowers risk

    if account["equity"] < account["last_equity"] * (1 - DAILY_LOSS_LIMIT_PCT):
        return f"daily loss limit hit (down more than {DAILY_LOSS_LIMIT_PCT:.0%}): no new buys today"
    cost = qty * price
    if cost > account["buying_power"]:
        return f"not enough buying power for ${cost:,.2f}"
    new_value = positions.get(symbol, {}).get("market_value", 0) + cost
    cap = account["equity"] * MAX_POSITION_PCT
    if new_value > cap:
        return (f"{symbol} position would be ${new_value:,.0f}, "
                f"over the {MAX_POSITION_PCT:.0%} cap of ${cap:,.0f}")
    return None
