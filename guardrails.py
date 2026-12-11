"""Hard limits checked in code before any order reaches the broker.

The model never sees or edits these values at runtime. It only gets told when
an order was blocked and why. The values come from config.toml.
"""
import config

_LIMITS = config.load()["limits"]
WATCHLIST = set(_LIMITS["watchlist"])
MAX_POSITION_PCT = _LIMITS["max_position_pct"]          # one symbol can be at most this share of equity
MAX_ORDERS_PER_RUN = _LIMITS["max_orders_per_run"]
DAILY_LOSS_LIMIT_PCT = _LIMITS["daily_loss_limit_pct"]  # no new buys once equity is down this much from yesterday's close


def check_order(order, account, positions, price, orders_this_run, *, open_orders, market_open):
    """Return None if the order is allowed, otherwise the reason it was blocked.

    open_orders: orders sent earlier that haven't filled yet. They count toward the
    position cap and the shares available to sell, so queued orders can't stack up.
    """
    symbol, side, qty = order["symbol"], order["side"], order["qty"]
    order_type = order.get("type", "market")
    limit_price, stop_loss, take_profit = order.get("limit_price"), order.get("stop_loss"), order.get("take_profit")

    if symbol not in WATCHLIST:
        return f"{symbol} is not on the watchlist"
    if side not in ("buy", "sell"):
        return f"side must be buy or sell, got {side!r}"
    if not isinstance(qty, int) or qty < 1:
        return "qty must be a whole number of at least 1"
    if orders_this_run >= MAX_ORDERS_PER_RUN:
        return f"already placed {MAX_ORDERS_PER_RUN} orders this run"
    if order_type not in ("market", "limit"):
        return f"type must be market or limit, got {order_type!r}"
    if order_type == "limit" and not (limit_price and limit_price > 0):
        return "a limit order needs a limit price above 0"
    if order_type == "market" and not market_open:
        return "the market is closed: a market order would fill at the next open at an unknown price (use a limit order)"

    mine = [o for o in open_orders if o["symbol"] == symbol]
    held = positions.get(symbol, {}).get("qty", 0)
    if side == "sell":
        if stop_loss or take_profit:
            return "stop-loss and take-profit can only be attached to a buy"
        pending_sell = sum(o["qty"] for o in mine if o["side"] == "sell")
        if qty > held - pending_sell:
            if pending_sell:
                return (f"can't sell {qty} {symbol}: {held:g} held, {pending_sell:g} already in open sell orders "
                        "(cancel those first)")
            return f"can't sell {qty} {symbol}: only {held:g} held (no short selling)"
        return None  # selling shares you own only lowers risk

    entry = limit_price if order_type == "limit" else price
    if stop_loss is not None and not stop_loss < entry:
        return f"stop-loss ${stop_loss:,.2f} must be below the entry price ${entry:,.2f}"
    if take_profit is not None and not take_profit > entry:
        return f"take-profit ${take_profit:,.2f} must be above the entry price ${entry:,.2f}"
    if account["equity"] < account["last_equity"] * (1 - DAILY_LOSS_LIMIT_PCT):
        return f"daily loss limit hit (down more than {DAILY_LOSS_LIMIT_PCT:.0%}): no new buys today"
    cost = qty * entry
    if cost > account["buying_power"]:
        return f"not enough buying power for ${cost:,.2f}"
    pending_buy = sum(o["qty"] * (o["limit_price"] or price) for o in mine if o["side"] == "buy")
    new_value = positions.get(symbol, {}).get("market_value", 0) + pending_buy + cost
    cap = account["equity"] * MAX_POSITION_PCT
    if new_value > cap:
        queued = f" (including ${pending_buy:,.0f} in open buy orders)" if pending_buy else ""
        return (f"{symbol} position would be ${new_value:,.0f}{queued}, "
                f"over the {MAX_POSITION_PCT:.0%} cap of ${cap:,.0f}")
    return None
