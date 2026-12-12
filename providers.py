"""Optional network clients. No broker credentials or automatic retries."""
import json
import os
import urllib.parse
import urllib.request


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def request(url, body=None, key="", timeout=30):
    headers = {"Accept": "application/json"}
    payload = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        payload = json.dumps(body, allow_nan=False).encode()
    if key:
        headers["Authorization"] = "Bearer " + key
    try:
        req = urllib.request.Request(url, data=payload, headers=headers)
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=timeout) as r:
            return json.loads(r.read(2_000_000))
    except Exception:
        # Provider URLs and error bodies can contain keys.
        raise RuntimeError("Request failed. Check the provider, network, API key and plan limits.") from None


def settings():
    base = os.getenv("AI_BASE_URL", "").strip().rstrip("/")
    model = os.getenv("AI_MODEL", "").strip()
    try:
        url = urllib.parse.urlsplit(base)
        local = url.hostname in {"localhost", "127.0.0.1", "::1"}
        if (not model or not url.hostname or url.username is not None or url.query or url.fragment
                or "\\" in base or any(c.isspace() for c in base)
                or not (url.scheme == "https" or local and url.scheme == "http")):
            raise ValueError
    except ValueError:
        raise RuntimeError("Set AI_MODEL and a trusted HTTPS AI_BASE_URL, or use localhost.") from None
    return base, model


def completion(messages, tools=None, timeout=120):
    base, model = settings()
    payload = {"model": model, "messages": messages}
    if tools:
        payload["tools"] = [{"type": "function", "function": {
            "name": t["name"], "description": t["description"], "parameters": t["input_schema"]}}
            for t in tools]
    data = request(base + "/chat/completions", payload, os.getenv("AI_API_KEY", ""), timeout)
    try:
        choice = data["choices"][0]
        msg = choice["message"]
        if msg["role"] != "assistant" or choice.get("finish_reason") in ("length", "content_filter"):
            raise ValueError
        return msg
    except (ValueError, IndexError, KeyError, TypeError):
        raise RuntimeError("Incomplete response from the chat endpoint.") from None


def company(symbol):
    key = os.getenv("FMP_API_KEY")
    if not key:
        raise RuntimeError("Add FMP_API_KEY to your local .env file and restart for company research.")
    query = urllib.parse.urlencode({"symbol": symbol, "apikey": key})
    data = request("https://financialmodelingprep.com/stable/profile?" + query)
    if not (isinstance(data, list) and data and isinstance(data[0], dict) and data[0].get("symbol") == symbol):
        raise RuntimeError("Company profile unavailable for this symbol or plan.")
    return {k: data[0].get(k) for k in ("companyName", "sector", "industry", "marketCap", "currency")}
