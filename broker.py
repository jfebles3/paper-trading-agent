"""Small Alpaca client using only the standard library.

Paper trading only: the trading URL is a constant, not a setting, so there is
no flag or environment variable that points this at a real-money account.
"""
import json
import os
import urllib.parse
import urllib.request
from datetime import date, timedelta

PAPER_URL = "https://paper-api.alpaca.markets"
DATA_URL = "https://data.alpaca.markets"


class AlpacaPaper:
    def __init__(self):
        self.headers = {
            "APCA-API-KEY-ID": os.environ["ALPACA_API_KEY_ID"],
            "APCA-API-SECRET-KEY": os.environ["ALPACA_API_SECRET_KEY"],
            "Content-Type": "application/json",
        }

    def _call(self, method, url, params=None, body=None):
        if params:
            url += "?" + urllib.parse.urlencode(params)
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers=self.headers)
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.load(resp)

    def account(self):
        a = self._call("GET", f"{PAPER_URL}/v2/account")
        return {k: float(a[k]) for k in ("equity", "last_equity", "cash", "buying_power")}

    def market_open(self):
        return self._call("GET", f"{PAPER_URL}/v2/clock")["is_open"]

    def positions(self):
        return {
            p["symbol"]: {
                "qty": float(p["qty"]),
                "market_value": float(p["market_value"]),
                "unrealized_pl": float(p["unrealized_pl"]),
            }
            for p in self._call("GET", f"{PAPER_URL}/v2/positions")
        }

    def bars(self, symbol, days):
        # Ask for twice as many calendar days as trading days to cover weekends and holidays.
        start = (date.today() - timedelta(days=days * 2 + 5)).isoformat()
        resp = self._call("GET", f"{DATA_URL}/v2/stocks/{symbol}/bars", {
            "timeframe": "1Day", "start": start, "limit": days, "sort": "desc", "feed": "iex",
        })
        bars = resp.get("bars") or []
        return [{"date": b["t"][:10], "open": b["o"], "high": b["h"], "low": b["l"],
                 "close": b["c"], "volume": b["v"]} for b in reversed(bars)]

    def latest_price(self, symbol):
        resp = self._call("GET", f"{DATA_URL}/v2/stocks/{symbol}/trades/latest", {"feed": "iex"})
        return float(resp["trade"]["p"])

    def news(self, symbol, limit=5):
        resp = self._call("GET", f"{DATA_URL}/v1beta1/news", {"symbols": symbol, "limit": limit})
        return [{"time": n["created_at"], "source": n["source"], "headline": n["headline"],
                 "summary": n.get("summary", "")} for n in resp.get("news", [])]

    def submit_order(self, symbol, side, qty):
        o = self._call("POST", f"{PAPER_URL}/v2/orders", body={
            "symbol": symbol, "qty": str(qty), "side": side,
            "type": "market", "time_in_force": "day",
        })
        return {"order_id": o["id"], "broker_status": o["status"]}
