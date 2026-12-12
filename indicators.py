"""Chart indicators computed from price bars (pandas). Pure functions, no network."""
import numpy as np
import pandas as pd

CHART_BARS = 120  # bars shown on the chart; support/resistance is found within these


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


def levels(df, window=5, tolerance=0.015, count=2):
    """Support and resistance: prices where the chart turned around at least twice.

    A swing high/low is the highest high/lowest low within `window` bars on each side. Swings within
    `tolerance` (1.5%) of each other are one level. Returns up to `count` levels below the last close
    (support) and above it (resistance), nearest first, as dicts with kind, price and touches."""
    span = 2 * window + 1
    swings = pd.concat([df["high"][df["high"] == df["high"].rolling(span, center=True).max()],
                        df["low"][df["low"] == df["low"].rolling(span, center=True).min()]]).sort_values()
    groups = []
    for price in swings:
        if groups and price <= groups[-1][0] * (1 + tolerance):
            groups[-1].append(price)
        else:
            groups.append([price])
    close = df["close"].iloc[-1]
    found = [{"price": round(sum(g) / len(g), 2), "touches": len(g)} for g in groups if len(g) >= 2]
    support = sorted((lv for lv in found if lv["price"] < close), key=lambda lv: -lv["price"])[:count]
    resistance = sorted((lv for lv in found if lv["price"] >= close), key=lambda lv: lv["price"])[:count]
    return [{"kind": "support", **lv} for lv in support] + [{"kind": "resistance", **lv} for lv in resistance]


def signal(df, bar="day"):
    """Signal score from -5 to +5: one point per indicator, each with a plain-English reason.

    A summary of what the indicators say right now, not a prediction. Needs the columns from
    terminal.load_bars (close, open, volume, SMA 50, SMA 200, RSI). Returns (score, label, reasons)."""
    last, reasons = df.iloc[-1], []

    def add(points, text):
        reasons.append((points, text))

    close, sma50, sma200, strength = last["close"], last["SMA 50"], last["SMA 200"], last["RSI"]
    if sma50 == sma50:  # False only for NaN: not enough history yet
        add(1 if close > sma50 else -1, f"Price is {'above' if close > sma50 else 'below'} its 50-{bar} average: "
            f"the short-term trend is {'up' if close > sma50 else 'down'}.")
    if sma200 == sma200 and sma50 == sma50:
        up = sma50 > sma200
        add(1 if up else -1, f"The 50-{bar} average is {'above' if up else 'below'} the 200-{bar}: "
            f"the long-term trend is {'up' if up else 'down'}.")
    if strength == strength:
        if strength > 70:
            add(0, f"RSI is {strength:.0f}, above 70: it ran up fast, and chasing it is risky.")
        elif strength < 30:
            add(0, f"RSI is {strength:.0f}, below 30: it dropped fast and may bounce, or keep falling.")
        else:
            add(1 if strength >= 50 else -1, f"RSI is {strength:.0f}: buyers are "
                f"{'stronger than' if strength >= 50 else 'weaker than'} sellers lately.")
    if len(df) > 20:
        change = close / df["close"].iloc[-21] - 1
        add(1 if change > 0 else -1, f"Price is {change:+.1%} over the last 20 {bar}s.")
    avg_volume = df["volume"].tail(50).mean()
    if avg_volume and last["volume"] > 1.5 * avg_volume:
        up_bar = close >= last["open"]
        add(1 if up_bar else -1, f"Volume is {last['volume'] / avg_volume:.1f}x normal on "
            f"{'an up' if up_bar else 'a down'} {bar}: big players may be {'buying' if up_bar else 'selling'}.")
    elif avg_volume:
        add(0, f"Volume is {last['volume'] / avg_volume:.1f}x normal: no extra point (it counts above 1.5x).")
    score = sum(points for points, _ in reasons)
    label = "Bullish" if score >= 3 else "Bearish" if score <= -3 else "Neutral"
    return score, label, reasons


# --- popular indicators ---------------------------------------------------------
# Each value at a bar uses only that bar and earlier ones, so history never changes ("repaints")
# when new bars arrive. test_agent.py checks this.

def ema(close, days):
    """Exponential moving average: like the SMA but recent closes count more, so it turns sooner."""
    return close.ewm(span=days, adjust=False, min_periods=days).mean()


def macd(close, fast=12, slow=26, smooth=9):
    """MACD: EMA 12 minus EMA 26, its 9-bar signal line, and the gap between them (histogram).
    MACD above its signal line means momentum is turning up."""
    line = ema(close, fast) - ema(close, slow)
    signal_line = line.ewm(span=smooth, adjust=False, min_periods=smooth).mean()
    return line, signal_line, line - signal_line


def bollinger(close, days=20, width=2):
    """Bollinger Bands: the 20-bar average plus and minus 2 standard deviations. Returns (upper, lower)."""
    mid, spread = sma(close, days), close.rolling(days).std(ddof=0)
    return mid + width * spread, mid - width * spread


def vwap(df):
    """Volume-weighted average price, restarting each day. For intraday bars."""
    day = df["date"].dt.date
    typical = (df["high"] + df["low"] + df["close"]) / 3
    return (typical * df["volume"]).groupby(day).cumsum() / df["volume"].groupby(day).cumsum()


def atr(df, days=14):
    """Average True Range (Wilder): how much the price typically moves in one bar."""
    prev = df["close"].shift()
    true_range = pd.concat([df["high"] - df["low"], (df["high"] - prev).abs(), (df["low"] - prev).abs()], axis=1).max(axis=1)
    return true_range.ewm(alpha=1 / days, adjust=False, min_periods=days).mean()


# --- what the candles hint at next ------------------------------------------------

PATTERNS = {"Bullish engulfing": 1, "Hammer": 1, "Bearish engulfing": -1, "Shooting star": -1}  # name: direction


def candle_patterns(df):
    """Name of a classic candlestick pattern on each bar, or "".

    Bullish engulfing: an up candle whose body covers the previous down candle's body.
    Hammer: after a drop, a small body at the top with a lower wick at least twice the body.
    Bearish engulfing and shooting star are the mirror images."""
    o, h, l, c = df["open"], df["high"], df["low"], df["close"]
    po, pc = o.shift(), c.shift()
    body, top, bottom = (c - o).abs(), np.maximum(o, c), np.minimum(o, c)
    upper, lower = h - top, bottom - l
    fell, rose = pc < c.shift(5), pc > c.shift(5)  # the 5 bars before this one
    small = body <= (h - l) / 3
    conditions = [
        (pc < po) & (c > o) & (o <= pc) & (c >= po) & (body > (pc - po).abs()),
        fell & small & (lower >= 2 * body) & (upper <= lower / 3) & (h > l),
        (pc > po) & (c < o) & (o >= pc) & (c <= po) & (body > (pc - po).abs()),
        rose & small & (upper >= 2 * body) & (lower <= upper / 3) & (h > l),
    ]
    return pd.Series(np.select(conditions, list(PATTERNS), ""), index=df.index)


def pattern_record(df, horizon=5):
    """How each pattern did on this chart: {name: (times seen, share that moved the expected way over the
    next `horizon` bars, share of all bars that moved that way)}. The last share is the bar to beat."""
    future = df["close"].shift(-horizon) / df["close"] - 1
    known = future.notna()
    record = {}
    for name, direction in PATTERNS.items():
        seen = future[(df["Pattern"] == name) & known]
        if len(seen):
            record[name] = (len(seen), (seen * direction > 0).mean(), (future[known] * direction > 0).mean())
    return record


def likely_range(df, ahead=10, days=20):
    """Where price would stay about 2 times in 3 over the next `ahead` bars if it keeps moving as much as
    over the last `days` bars. Assumes no direction: it's a width, not a forecast. Returns rows of step
    (0 = the last bar), low and high."""
    sd = np.log(df["close"]).diff().tail(days).std()
    last, step = df["close"].iloc[-1], np.arange(ahead + 1)
    return pd.DataFrame({"step": step, "low": last * np.exp(-sd * np.sqrt(step)),
                         "high": last * np.exp(sd * np.sqrt(step))})


def range_record(df, ahead=10, days=20):
    """Share of past bars on this chart where price ended inside likely_range `ahead` bars later (about
    67% if it's well calibrated), and how many bars were checked."""
    sd = np.log(df["close"]).diff().rolling(days).std()
    move = np.log(df["close"].shift(-ahead) / df["close"])
    known = sd.notna() & move.notna()
    inside = move[known].abs() <= sd[known] * np.sqrt(ahead)
    return (inside.mean() if len(inside) else float("nan")), len(inside)


def add_all(df, intraday=False):
    """Add every chart column to bars with date, open, high, low, close, volume. Changes df in place."""
    close = df["close"]
    df["SMA 50"], df["SMA 200"] = sma(close, 50), sma(close, 200)
    df["EMA 9"], df["EMA 21"] = ema(close, 9), ema(close, 21)
    df["RSI"] = rsi(close)
    df["MACD"], df["MACD signal"], df["MACD hist"] = macd(close)
    df["BB upper"], df["BB lower"] = bollinger(close)
    df["ATR"] = atr(df)
    df["VWAP"] = vwap(df) if intraday else float("nan")
    df["Pattern"] = candle_patterns(df)
    return df

def daily_snapshot(bars, today=None):
    """Compact daily input for the model. Exclude today's potentially partial candle."""
    today = today or pd.Timestamp.now(tz="America/New_York").date().isoformat()
    frame = pd.DataFrame([b for b in bars if b["date"] < today])
    if len(frame) < 201:
        return {"ready": False, "sessions": len(frame), "reason": "need 201 completed sessions"}
    dates = pd.to_datetime(frame["date"])
    if not dates.is_monotonic_increasing or not dates.is_unique:
        raise ValueError("non-chronological daily history")
    if not np.isfinite(frame["close"]).all() or (frame["close"] <= 0).any():
        raise ValueError("invalid close")
    add_all(frame)
    prev, last = frame.iloc[-2], frame.iloc[-1]
    before = prev["SMA 50"] - prev["SMA 200"]
    now = last["SMA 50"] - last["SMA 200"]
    score, label, reasons = signal(frame)
    return {"ready": True, "as_of": last["date"], "sessions": len(frame),
            "cross": "up" if before <= 0 < now else "down" if before >= 0 > now else "none",
            "score": int(score), "label": label, "reasons": [r for _, r in reasons],
            **{k: round(float(last[k]), 4) if np.isfinite(last[k]) else None
               for k in ("close", "SMA 50", "SMA 200", "ATR", "RSI")}}
