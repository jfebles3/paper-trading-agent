"""Offline long-only daily replay. This module has no broker or model access."""
from dataclasses import dataclass
import math
import re

import numpy as np
import pandas as pd

import guardrails


@dataclass(frozen=True)
class Plan:
    fast: int = 50
    slow: int = 200
    breakout: int = 55
    exit_days: int = 20
    bps: float = 5
    delay: int = 1
    starting_cash: float = 5_000
    cap: float = guardrails.MAX_POSITION_PCT
    max_orders: int = guardrails.MAX_ORDERS_PER_RUN
    loss_limit: float = guardrails.DAILY_LOSS_LIMIT_PCT

    def __post_init__(self):
        if not all(type(n) is int and n >= 1 for n in
                   (self.delay, self.fast, self.slow, self.breakout, self.exit_days, self.max_orders)):
            raise ValueError("periods, delay and order count must be positive integers")
        if not (self.fast < self.slow and 0 <= self.bps <= 500 and 0 < self.cap <= 1
                and 0 < self.loss_limit <= 1 and guardrails.positive(self.starting_cash)):
            raise ValueError("invalid research settings")


RULES = ("Crossover", "Relative strength", "Breakout")


def validate(data):
    """Fail closed on broken panels. Price anomalies require investigation, never silent winsorizing."""
    needed = {"date", "symbol", "open", "high", "low", "close", "volume"}
    if not needed.issubset(data) or data.empty:
        raise ValueError("Expected date, symbol, open, high, low, close, volume and optional dividend")
    d = data.copy()
    if "lot" not in d:
        d["lot"] = 1.
    if "dividend" not in d:
        d["dividend"] = 0.
    if d.symbol.isna().any() or any(not re.fullmatch("[A-Z][A-Z0-9.-]{0,14}", str(s)) for s in d.symbol.unique()):
        raise ValueError("Invalid symbol")
    d["date"] = pd.to_datetime(d.date, format="%Y-%m-%d", errors="raise")
    if d.date.dt.tz is not None or (d.date.dt.normalize() != d.date).any():
        raise ValueError("Expected a daily session date without a time or timezone")
    if d.date.isna().any() or d.duplicated(["date", "symbol"]).any() or (d.date.dt.day_of_week >= 5).any():
        raise ValueError("Missing, duplicate or weekend session")
    if "SPY" not in set(d.symbol) or not 2 <= d.symbol.nunique() <= 50:
        raise ValueError("Supply SPY and 1 to 49 other stocks or ETFs")
    d = d.sort_values(["date", "symbol"]).reset_index(drop=True)
    dates = d.date.drop_duplicates()
    if len(d) != len(dates) * d.symbol.nunique() or dates.diff().dt.days.gt(6).any():
        raise ValueError("Mismatched or gapped sessions. Supply a complete common calendar.")
    for col in ("open", "high", "low", "close", "volume", "dividend", "lot"):
        d[col] = pd.to_numeric(d[col], errors="raise").astype(float)
        if not np.isfinite(d[col]).all() or (d[col] < 0).any():
            raise ValueError(f"Invalid {col}")
    invalid = ((d.lot <= 0) | (d.low <= 0) | (d.volume <= 0) | (d.high < d[["open", "close"]].max(axis=1))
               | (d.low > d[["open", "close"]].min(axis=1)))
    prev = d.groupby("symbol").close.shift()
    invalid |= (d.high > prev * 1.6) | (d.low < prev * .4) | (d.high > d.low * 2)
    if invalid.any():
        row = d[invalid].iloc[0]
        raise ValueError(f"Check OHLC, volume or possible split/spike for {row.symbol} on {row.date.date()}")
    return d


def signals(close, plan, rule):
    """Return event masks at the close. SPY supplies the benchmark only."""
    c = close.drop(columns="SPY")
    if rule == "Breakout":
        buy = c > c.rolling(plan.breakout).max().shift(1)
        sell = c < c.rolling(plan.exit_days).min().shift(1)
    elif rule in ("Crossover", "Relative strength"):
        spread = c.rolling(plan.fast).mean() - c.rolling(plan.slow).mean()
        buy = (spread > 0) & (spread.shift() <= 0)
        sell = (spread < 0) & (spread.shift() >= 0)
        if rule == "Relative strength":
            buy &= c.pct_change(20).gt(close.SPY.pct_change(20), axis=0)
    else:
        raise ValueError("Unknown rule")
    return buy, sell


def metrics(equity, initial):
    e = np.r_[initial, np.asarray(equity, dtype=float)]
    r = np.diff(e) / e[:-1]
    volatility = r.std(ddof=1) if len(r) > 1 else 0
    return {"return_pct": 100 * (e[-1] / e[0] - 1),
            "annual_pct": 100 * ((e[-1] / e[0]) ** (252 / len(r)) - 1),
            "drawdown_pct": 100 * (e / np.maximum.accumulate(e) - 1).min(),
            "sharpe": math.sqrt(252) * r.mean() / volatility if volatility > 1e-12 else None}


def drawdown_stress(returns, block=10, paths=1000, seed=42):
    """Circular block resampling of daily portfolio returns over a 252-session horizon."""
    r = np.asarray(returns)
    if len(r) < 252:
        return None, None
    rng = np.random.default_rng(seed)
    starts = rng.integers(0, len(r), (paths, math.ceil(252 / block), 1))
    idx = ((starts + np.arange(block)) % len(r)).reshape(paths, -1)[:, :252]
    paths_eq = np.cumprod(1 + r[idx], axis=1)
    peak = np.maximum(1, np.maximum.accumulate(paths_eq, axis=1))
    worst = 100 * (paths_eq / peak - 1).min(axis=1)
    cutoff = float(np.quantile(worst, .05))
    return cutoff, float(worst[worst <= cutoff].mean())


def replay(data, rule, start, plan=Plan(), end=None):
    """Start flat, use history only to warm up, and value open holdings at the final close."""
    def panel(col):
        return data.pivot(index="date", columns="symbol", values=col).sort_index()

    close = panel("close")
    opening = panel("open")
    div = panel("dividend")
    buy, sell = signals(close, plan, rule)
    symbols = list(buy.columns)
    entries, exits = buy.to_numpy(), sell.to_numpy()
    dates = close.index
    first = int(dates.searchsorted(pd.Timestamp(start)))
    last = int(dates.searchsorted(pd.Timestamp(end), side="right")) if end else len(dates)
    if first < max(plan.slow, plan.breakout, plan.exit_days, 20) + plan.delay or last <= first:
        raise ValueError("Supply enough completed sessions before the chosen start and at least one test day.")
    opens = opening[symbols].to_numpy()
    closes = close[symbols].to_numpy()
    payouts = div[symbols].to_numpy()
    lots = panel("lot")
    steps = lots[symbols].to_numpy()
    qty = np.zeros(len(symbols))
    basis = np.zeros(len(symbols))
    income = np.zeros(len(symbols))
    equity = cash = plan.starting_cash
    fee = plan.bps / 10000
    journal, curve, deferred = [], [], {}
    for i in range(first, last):
        j = i - plan.delay
        dividend = qty * payouts[i]
        income += dividend
        cash += dividend.sum()
        mark = cash + qty @ opens[i]
        allowed = mark > equity * (1 - plan.loss_limit)
        budget = plan.cap * min(equity, mark)
        # Exit first. Alphabetical tie-breaks never use today's later returns.
        orders = 0
        for k in np.flatnonzero(exits[j] & (qty > 0)):
            deferred.setdefault(k, j)
        for k in [*list(deferred), *np.flatnonzero(entries[j] & (qty == 0))]:
            price = float(opens[i, k])
            side = "sell" if qty[k] else "buy"
            trade = {"signal": str(dates[deferred.get(k, j)].date()), "session": str(dates[i].date()), "symbol": symbols[k],
                     "side": side, "open": price * steps[i, k], "qty": 0, "cost": 0., "pnl": None, "status": "filled"}
            journal.append(trade)
            if orders >= plan.max_orders:
                trade["status"] = "order cap"
                continue
            if side == "buy":
                if not allowed:
                    trade["status"] = "loss limit"
                    continue
                # Reserve 1% for gaps before the opening quote. Never resize at the open.
                lot = steps[i, k]  # number of adjusted units in one then-tradable share
                units = lot * int(plan.cap * equity / (lot * closes[i-1, k] * 1.01 * (1 + fee)))
                if units < lot or units * price * (1 + fee) > min(cash, budget):
                    trade["status"] = "no capacity"
                    continue
                qty[k] = units
                basis[k] = units * price * (1 + fee)
                cash -= basis[k]
            else:
                deferred.pop(k)
                units = qty[k]
                proceeds = units * price * (1 - fee)
                cash += proceeds
                trade["pnl"] = proceeds - basis[k] + income[k]
                qty[k] = basis[k] = income[k] = 0
            orders += 1
            trade.update(qty=round(units / steps[i, k], 6), open=price * steps[i, k], cost=price * units * fee)
        invested = qty @ closes[i]
        equity = cash + invested
        curve.append((equity, cash, invested / equity, int((qty > 0).sum())))
    daily = pd.DataFrame(curve, columns=["equity", "cash", "exposure", "positions"], index=dates[first:last])
    daily["return"] = daily.equity.pct_change().fillna(daily.equity.iloc[0] / plan.starting_cash - 1)
    daily["drawdown"] = daily.equity / daily.equity.cummax().clip(lower=plan.starting_cash) - 1
    daily["spy"] = hold(opening.SPY, close.SPY, div.SPY, first, last, plan.starting_cash, fee)
    daily["basket"] = sum(hold(opening[s], close[s], div[s], first, last, plan.starting_cash / len(symbols), fee, lots[s].iloc[first])
                          for s in symbols)
    trades = pd.DataFrame(journal, columns=["signal", "session", "symbol", "side", "open", "qty", "cost", "pnl", "status"])
    realized = trades.pnl.dropna().astype(float)
    losses = -realized[realized < 0].sum()
    cutoff, tail = drawdown_stress(daily["return"])
    summary = {**metrics(daily.equity, plan.starting_cash),
               "completed": len(realized), "open": int(daily.positions.iloc[-1]),
               "win_pct": 100 * (realized > 0).mean() if len(realized) else None,
               "profit_factor": realized[realized > 0].sum() / losses if losses else None,
               "cost": float(trades.cost.sum()), "blocked": int((trades.status != "filled").sum()),
               "exposure_pct": daily.exposure.mean() * 100,
               "stress_pct": cutoff, "tail_mean_pct": tail}
    return summary, daily, trades


def hold(opening, close, dividends, first, last, capital, fee, lot=1.):
    price = opening.iloc[first]
    units = lot * int(capital / (lot * price * (1 + fee)))
    payouts = dividends.iloc[first:last].copy()
    payouts.iloc[0] = 0.
    return capital + units * (close.iloc[first:last] + payouts.cumsum() - price * (1 + fee))
