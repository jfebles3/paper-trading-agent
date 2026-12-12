"""A separate morning-only research experiment, never sends orders."""
import numpy as np
import pandas as pd

from research import Plan, metrics, validate


def prepare(raw):
    """New York bar starts. Keep 09:30 through 11:00 inclusive on a five-minute grid."""
    d = raw.copy()
    if not {"date", "symbol", "volume", "open", "high", "low", "close"}.issubset(d):
        raise ValueError("Need NY date/time, symbol, volume and OHLC")
    d["date"] = pd.to_datetime(d.date)
    if d.date.isna().any() or d.symbol.isna().any():
        raise ValueError("Missing time or symbol")
    if d.date.dt.tz is not None:
        raise ValueError("Expected New York wall times without an offset")
    d["minute"] = d.date.dt.hour * 60 + d.date.dt.minute - 570
    d = d[d.minute.between(0, 90)].copy()
    if d.empty or (d.minute % 5 != 0).any() or (d.date.dt.second != 0).any():
        raise ValueError("Expected five-minute bar starts from 09:30 to 11:00 ET")
    d["date"] = d.date.dt.normalize()
    if d.duplicated(["date", "symbol", "minute"]).any():
        raise ValueError("Duplicate five-minute input")
    for key in ("open", "close", "low", "high", "volume"):
        d[key] = pd.to_numeric(d[key], errors="raise")
    # The rule does not use volume. Keep quoted zero-volume bars visible in diagnostics.
    if d.volume.lt(0).any() or not np.isfinite(d.volume).all():
        raise ValueError("Invalid volume")
    test = d.assign(volume=1., symbol=d.symbol)
    if len(d) != d.date.nunique() * d.symbol.nunique() * 19:
        raise ValueError("Incomplete morning. Check for missing bars across all symbols.")
    for _, group in test.groupby("minute"):
        validate(group)
    return d.sort_values(["date", "minute", "symbol"])


def morning(data, minutes=5, plan=Plan()):
    """First completed close above the opening half-hour high. One attempt per symbol."""
    if minutes not in (5, 15):
        raise ValueError("Select 5 or 15 minutes")
    cash = plan.starting_cash
    fee = plan.bps / 10000
    ledger, daily = [], []
    benchmark = cash
    for date, group in data.groupby("date"):
        opens = group.pivot(index="minute", columns="symbol", values="open")
        close = group.pivot(index="minute", columns="symbol", values="close")
        high = group.pivot(index="minute", columns="symbol", values="high")
        volume = group.pivot(index="minute", columns="symbol", values="volume")
        cutoff = high.loc[:25].max()
        candidates = []
        for symbol in sorted(set(opens.columns) - {"SPY"}):
            for t in range(30 + minutes, 90, minutes):
                if close.loc[t-5, symbol] > cutoff[symbol]:
                    fill = t + (plan.delay-1)*minutes
                    if fill < 90:
                        candidates.append((fill, symbol, t))
                    break
        initial = cash
        book = {}
        used = 0
        for fill, symbol, t in sorted(candidates):
            price = opens.loc[fill, symbol]
            equity = cash + sum(n * opens.loc[fill, name] for name, n in book.items())
            budget = min(cash, min(initial, equity) * plan.cap)
            qty = int(plan.cap * initial / (close.loc[t-5, symbol] * 1.01 * (1 + fee)))
            status = "filled"
            if used >= plan.max_orders:
                status = "entry cap"
            elif equity <= initial * (1 - plan.loss_limit):
                status = "loss limit"
            elif qty < 1 or qty * price * (1 + fee) > budget:
                status = "no capacity"
            if status != "filled":
                qty = 0
            else:
                cash -= qty * price * (1 + fee)
                book[symbol] = qty
                used += 1
            exit_price = opens.loc[90, symbol]
            ledger.append({"session": str(date.date()), "symbol": symbol,
                           "bar_start": str((date + pd.Timedelta(minutes=570+t-minutes)).time()),
                           "entry_time": str((date + pd.Timedelta(minutes=570+fill)).time()),
                           "exit_time": "11:00:00", "qty": qty, "status": status,
                           "entry": price, "exit": exit_price,
                           "zero_volume_flag": bool(volume.loc[[fill, 90], symbol].eq(0).any()),
                           "pnl": qty * (exit_price*(1-fee) - price*(1+fee)) if qty else None})
        cash += sum(n * opens.loc[90, s] * (1 - fee) for s, n in book.items())
        bqty = int(benchmark / (opens.loc[0, "SPY"] * (1 + fee)))
        benchmark += bqty * (opens.loc[90, "SPY"]*(1-fee) - opens.loc[0, "SPY"]*(1+fee))
        daily.append((date, cash, benchmark, used, group.volume.eq(0).sum()))
    curve = pd.DataFrame(daily, columns=["date", "equity", "spy", "entries", "zero_volume"]).set_index("date")
    trades = pd.DataFrame(ledger)
    report = metrics(curve.equity, plan.starting_cash)
    report.pop("annual_pct")
    report.pop("sharpe")  # very short histories: avoid annualizing
    report.update(completed=int(curve.entries.sum()), zero_bars=int(curve.zero_volume.sum()),
                  flagged=sum(row["qty"] > 0 and row["zero_volume_flag"] for row in ledger),
                  spy_pct=100 * (benchmark / plan.starting_cash - 1))
    return report, curve, trades
