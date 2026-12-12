"""Small Alpaca client using only the standard library.

Paper trading only: the trading URL is a constant, not a setting, so there is
no flag or environment variable that points this at a real-money account.
"""
import json
import os
import math
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from urllib.error import HTTPError

PAPER_URL = "https://paper-api.alpaca.markets"
DATA_URL = "https://data.alpaca.markets"
KEYS = ("ALPACA_API_KEY_ID", "ALPACA_API_SECRET_KEY")


class Rejected(RuntimeError):
    """A definitive, non-transient client error from the paper service."""


class NotFound(RuntimeError):
    """The paper service has no such record (HTTP 404)."""


def order_state(o):
    return {"order_id": o["id"], "broker_status": o["status"],
            "filled_qty": float(o.get("filled_qty") or 0),
            "filled_price": float(o["filled_avg_price"]) if o.get("filled_avg_price") else None,
            "filled_at": o.get("filled_at")}


class AlpacaPaper:
    def __init__(self):
        missing = [k for k in KEYS if not os.environ.get(k)]
        if missing:
            raise RuntimeError(f"Missing {' and '.join(missing)}. Copy .env.example to .env "
                               "and paste your Alpaca paper trading keys into it.")
        self.headers = {
            "APCA-API-KEY-ID": os.environ[KEYS[0]],
            "APCA-API-SECRET-KEY": os.environ[KEYS[1]],
            "Content-Type": "application/json",
        }

    def _call(self, method, url, params=None, body=None):
        if params:
            url += "?" + urllib.parse.urlencode(params)
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers=self.headers)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read()
                return json.loads(raw) if raw else None  # DELETE returns an empty body
        except HTTPError as e:
            try:
                detail = json.load(e).get("message", "")
            except ValueError:
                detail = ""
            hint = ""
            if e.code == 401 or "forbidden" in detail.lower():
                hint = " Check that .env has your Alpaca PAPER trading keys."
            error = Rejected if e.code in (400, 401, 403, 422) else NotFound if e.code == 404 else RuntimeError
            raise error(f"Alpaca returned {e.code}: {detail or e.reason}.{hint}") from None

    def account(self):
        a = self._call("GET", f"{PAPER_URL}/v2/account")
        return {k: float(a[k]) for k in ("equity", "last_equity", "cash", "buying_power")}

    def market_open(self):
        return self._call("GET", f"{PAPER_URL}/v2/clock")["is_open"]

    def positions(self):
        return {
            p["symbol"]: {
                "qty": float(p["qty"]),
                "avg_entry_price": float(p["avg_entry_price"]),
                "current_price": float(p["current_price"]),
                "market_value": float(p["market_value"]),
                "unrealized_pl": float(p["unrealized_pl"]),
                "unrealized_plpc": float(p["unrealized_plpc"]),
            }
            for p in self._call("GET", f"{PAPER_URL}/v2/positions")
        }

    def open_orders(self):
        """Orders sent but not filled yet. qty is what's left to fill."""
        return [{
            "id": o["id"], "symbol": o["symbol"], "side": o["side"], "type": o["type"],
            "qty": float(o["qty"]) - float(o.get("filled_qty") or 0),
            "limit_price": float(o["limit_price"]) if o.get("limit_price") else None,
            "stop_price": float(o["stop_price"]) if o.get("stop_price") else None,
            "status": o["status"], "submitted_at": o["submitted_at"],
        } for o in self._call("GET", f"{PAPER_URL}/v2/orders", {"status": "open", "limit": 500})]

    def cancel_order(self, order_id):
        self._call("DELETE", f"{PAPER_URL}/v2/orders/{urllib.parse.quote(order_id)}")

    def portfolio_history(self, period="3M"):
        """Daily account equity, oldest first."""
        h = self._call("GET", f"{PAPER_URL}/v2/account/portfolio/history", {"period": period, "timeframe": "1D"})
        return [{"date": datetime.fromtimestamp(t, timezone.utc).date().isoformat(), "equity": e}
                for t, e in zip(h["timestamp"], h["equity"]) if e]

    BARS_PER_DAY = {"1Day": 1, "15Min": 26, "5Min": 78}  # in regular trading hours

    def bars(self, symbol, count, timeframe="1Day"):
        """The last `count` bars, oldest first. Daily bars have a date; intraday bars a UTC timestamp."""
        # Ask for twice as many calendar days as trading days to cover weekends and holidays.
        days = count // self.BARS_PER_DAY[timeframe] * 2 + 5
        resp = self._call("GET", f"{DATA_URL}/v2/stocks/{symbol}/bars", {
            "timeframe": timeframe, "start": (date.today() - timedelta(days=days)).isoformat(),
            "limit": count, "sort": "desc", "feed": "iex", "adjustment": "split",
        })
        bars = resp.get("bars") or []
        return [{"date": b["t"][:10] if timeframe == "1Day" else b["t"], "open": b["o"], "high": b["h"],
                 "low": b["l"], "close": b["c"], "volume": b["v"]} for b in reversed(bars)]

    def latest_price(self, symbol, *, require_recent=False):
        resp = self._call("GET", f"{DATA_URL}/v2/stocks/{symbol}/trades/latest", {"feed": "iex"})
        if require_recent:
            timestamp = datetime.fromisoformat(resp["trade"]["t"].replace("Z", "+00:00"))
            if timestamp.tzinfo is None or not -5 <= (datetime.now(timezone.utc) - timestamp).total_seconds() <= 120:
                raise ValueError("No recent trade in the last two minutes. Wait for a fresh price.")
        price = float(resp["trade"]["p"])
        if not math.isfinite(price) or price <= 0:
            raise ValueError("invalid trade price")
        return price

    def news(self, symbol, limit=5):
        resp = self._call("GET", f"{DATA_URL}/v1beta1/news", {"symbols": symbol, "limit": limit})
        return [{"time": n["created_at"], "source": n["source"], "headline": n["headline"],
                 "summary": n.get("summary", "")} for n in resp.get("news", [])]

    def lookup(self, client_order_id):
        return order_state(self._call("GET", f"{PAPER_URL}/v2/orders:by_client_order_id",
                                      {"client_order_id": client_order_id}))

    def submit_order(self, symbol, side, qty, order_type="market", limit_price=None, stop_loss=None, take_profit=None, *,
                     client_order_id):
        """Stop-loss and take-profit make it a bracket order (both) or a one-triggers-other order (one)."""
        body = {"client_order_id": client_order_id, "symbol": symbol, "qty": str(qty), "side": side, "type": order_type, "time_in_force": "day"}
        if order_type == "limit":
            body["limit_price"] = f"{limit_price:.2f}"  # Alpaca rejects sub-penny prices
        if stop_loss or take_profit:
            body["order_class"] = "bracket" if stop_loss and take_profit else "oto"
            if stop_loss:
                body["stop_loss"] = {"stop_price": f"{stop_loss:.2f}"}
            if take_profit:
                body["take_profit"] = {"limit_price": f"{take_profit:.2f}"}
        o = self._call("POST", f"{PAPER_URL}/v2/orders", body=body)
        return order_state(o)
