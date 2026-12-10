"""Chart indicators computed from a pandas Series of daily closing prices."""


def sma(close, days):
    """Simple moving average: the mean close over the last `days` days."""
    return close.rolling(days).mean()


def rsi(close, days=14):
    """Relative Strength Index (Wilder's smoothing), 0 to 100.
    Above 70: price has run up fast. Below 30: it has dropped fast."""
    change = close.diff()
    gain = change.clip(lower=0).ewm(alpha=1 / days, adjust=False, min_periods=days).mean()
    loss = (-change.clip(upper=0)).ewm(alpha=1 / days, adjust=False, min_periods=days).mean()
    return 100 - 100 / (1 + gain / loss)
