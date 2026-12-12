"""Rebuild the offline evidence. No API keys or order access."""
import argparse
import hashlib
import json
from dataclasses import asdict, replace
from pathlib import Path
import urllib.request

import pandas as pd

import intraday
from research import Plan, RULES, metrics, replay, validate

UNIVERSE = ("AAPL", "AMZN", "GOOGL", "META", "MSFT", "NVDA", "QQQ", "SPY")
SECTORS = ("XLB", "XLE", "XLF", "XLI", "XLK", "XLP", "XLU", "XLV", "XLY", "SPY")
ROOT = Path(__file__).parent
DATA = ROOT / "logs" / "history"
DAILY = "interval=1d&period1=1262304000&period2=1796083200&events=div%2Csplits"
FIVE = "interval=5m&period1=1791936000&period2=1797033600&includePrePost=false"


def fetch(folder):
    folder.mkdir(parents=True, exist_ok=True)
    for symbol in sorted(set(UNIVERSE + SECTORS)):
        for suffix, params in [("history", DAILY), ("bars", FIVE)]:
            if symbol not in UNIVERSE and suffix == "bars":
                continue
            dest = folder / f"{symbol}-{suffix}.json"
            if dest.exists():
                continue
            url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?{params}"
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=30) as response:
                payload = response.read()
            json.loads(payload)["chart"]["result"][0]
            dest.write_bytes(payload)


def source(folder, suffix, universe=UNIVERSE):
    frames = []
    for symbol in universe:
        doc = json.loads((folder / f"{symbol}-{suffix}.json").read_bytes())["chart"]["result"][0]
        if doc["meta"]["symbol"] != symbol:
            raise ValueError("Unexpected instrument")
        stamps = pd.to_datetime(doc["timestamp"], utc=True, unit="s").tz_convert("America/New_York").tz_localize(None)
        df = pd.DataFrame(doc["indicators"]["quote"][0])
        df["symbol"] = symbol
        df["date"] = stamps
        if suffix == "history":
            df["date"] = stamps.normalize()
            splits = doc.get("events", {}).get("splits", {}).values()
            df["lot"] = 1.
            for event in splits:
                ex = pd.Timestamp(event["date"], unit="s", tz="UTC").tz_convert("America/New_York")
                df.loc[df.date < ex.tz_localize(None).normalize(), "lot"] *= event["numerator"] / event["denominator"]
            events = doc.get("events", {}).get("dividends", {}).values()
            dividends = {pd.Timestamp(e["date"], unit="s", tz="UTC").tz_convert("America/New_York").date():
                         e["amount"] for e in events}
            df["dividend"] = [dividends.get(d, 0.) for d in stamps.date]
            df = df[df.date >= "2012-05-18"]
        frames.append(df)
    return pd.concat(frames, ignore_index=True)


def build(folder, output):
    data = validate(source(folder, "history"))
    sectors = validate(source(folder, "history", SECTORS))
    micro = intraday.prepare(source(folder, "bars"))
    plan = Plan()
    out = {"plan": asdict(plan), "universe": UNIVERSE, "daily": [], "intraday": [], "stress": [], "years": [],
           "dates": {}, "hash": {}, "curves": {}, "correlations": {}}
    out["sector_universe"] = SECTORS
    out["sectors"] = []
    for rule in RULES:
        stats, series, trades = replay(sectors, rule, "2022-01-01", plan)
        out["sectors"].append({"rule": rule, **stats})
        trades.to_csv(folder / f"Sectors-{rule}.csv", index=False)
    out["sectors"].append({"rule": "Sector basket", **metrics(series.basket, plan.starting_cash)})
    for name, frame in [("sectors", sectors), ("daily", data), ("intraday", micro)]:
        payload = frame.to_csv(index=False, lineterminator="\n").encode()
        out["hash"][name] = hashlib.sha256(payload).hexdigest()
        out["dates"][name] = [str(frame.date.min().date()), str(frame.date.max().date()), frame.date.nunique()]
        (folder / f"{name}.csv").write_bytes(payload)
    for label, start, end in [("Early", "2014-01-01", "2021-12-31"), ("Later", "2022-01-01", None)]:
        curves = {}
        returns = {}
        for rule in RULES:
            stats, daily, trades = replay(data, rule, start, plan, end)
            trades.to_csv(folder / f"{label}-{rule}.csv", index=False)
            # Diagnostic only. This weight is known only after replay.
            weight = stats["exposure_pct"] / 100
            mixed = weight * daily.spy + (1-weight) * plan.starting_cash
            stats["spy_cash_pct"] = metrics(mixed, plan.starting_cash)["return_pct"]
            out["daily"].append({"period": label, "rule": rule, **stats})
            curves[rule] = daily.equity
            returns[rule] = daily["return"]
            if label == "Later":
                ex = replay(data[data.symbol != "NVDA"], rule, start, plan, end)[0]
                out["stress"].append({"rule": rule, "test": "Without NVDA", **ex})
                for test, variation in [("5% cap", replace(plan, cap=.05)), ("Cost 20 bp", replace(plan, bps=20)),
                                        ("One more day", replace(plan, delay=2)),
                                        ("Shorter", replace(plan, fast=45, slow=180, breakout=50, exit_days=18)),
                                        ("Longer", replace(plan, fast=55, slow=220, breakout=60, exit_days=22))]:
                    scenario = replay(data, rule, start, variation, end)[0]
                    out["stress"].append({"rule": rule, "test": test, **scenario})
        out["correlations"][label] = pd.DataFrame(returns).corr().round(4).to_dict()
        for col, title in [("spy", "SPY hold"), ("basket", "Equal initial basket")]:
            equity = daily[col]
            curves[title] = equity
            out["daily"].append({"period": label, "rule": title, **metrics(equity, plan.starting_cash)})
        curve = pd.DataFrame(curves)
        curve.to_csv(folder / f"{label}-equity.csv")
        yearly = curve.groupby(curve.index.year).last()
        for i, (year, row) in enumerate(yearly.iterrows()):
            out["years"].append({"year": str(year), **((row / (yearly.iloc[i-1] if i else plan.starting_cash)-1)*100).to_dict()})
        monthly = curve.groupby(curve.index.strftime("%Y-%m")).last().round(2)
        out["curves"][label] = monthly.to_dict(orient="index")
    for minutes in [5, 15]:
        for test, variant in [("Base", plan), ("Cost 20 bp", replace(plan, bps=20)),
                              ("Extra bar", replace(plan, delay=2))]:
            stats, day, trades = intraday.morning(micro, minutes, variant)
            out["intraday"].append({"bars": minutes, "test": test, **stats})
            if test == "Base":
                trades.to_csv(folder / f"morning-{minutes}.csv", index=False)
                out["curves"][str(minutes)] = day[["equity", "spy"]].rename(
                    index=lambda dt: str(dt.date())).round(2).to_dict(orient="index")
    output.write_text(json.dumps(out, indent=2, allow_nan=False), encoding="utf8")
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, default=DATA)
    parser.add_argument("--output", type=Path, default=ROOT / "logs" / "results.json")
    parser.add_argument("--fetch", action="store_true", help="Download missing public files, subject to availability")
    args = parser.parse_args()
    if args.fetch:
        fetch(args.folder)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    report = build(args.folder, args.output)
    for section in ("sectors", "daily", "intraday", "stress"):
        print(pd.DataFrame(report[section]).round(3).to_string(index=False))
