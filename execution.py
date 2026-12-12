"""Shared paper-order boundary. A committed intent precedes every POST.

The SQLite ledger is authoritative for new submissions. The human-readable
JSONL journal is still written for compatibility and includes simulations.
"""
import json
import sqlite3
import uuid
from contextlib import closing, contextmanager
from datetime import datetime, timezone

import guardrails
from broker import NotFound, Rejected

FINAL = {"filled", "canceled", "rejected", "expired", "replaced", "not_found"}
NOT_SENT_AFTER = 120  # seconds; a request still in flight could appear at Alpaca shortly after a timeout
UNCERTAIN = "Check the broker and sync the journal before another submission. Do not resend."


def stamp():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def log(event, path):
    path.parent.mkdir(exist_ok=True, parents=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"time": stamp(), **event}, allow_nan=False) + "\n")


@contextmanager
def ledger(path):
    path.parent.mkdir(exist_ok=True, parents=True)
    with closing(sqlite3.connect(path.with_suffix(".sqlite3"), timeout=3)) as db:
        db.execute("CREATE TABLE IF NOT EXISTS orders (id TEXT PRIMARY KEY, data TEXT NOT NULL)")
        with db:
            db.execute("BEGIN IMMEDIATE")
            yield db


def rows(db):
    return [json.loads(r[0]) for r in db.execute("SELECT data FROM orders ORDER BY rowid")]


def save(db, event):
    db.execute("INSERT OR REPLACE INTO orders VALUES (?,?)",
               (event["client_order_id"], json.dumps(event, allow_nan=False)))


def journal(path, kind):
    items, skipped = [], 0
    if path.exists():
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                item = json.loads(line)
                if not isinstance(item, dict):
                    raise ValueError()
                if item.get("type") == kind:
                    items.append(item)
            except ValueError:
                skipped += 1
    if kind == "order" and path.with_suffix(".sqlite3").exists():
        with ledger(path) as db:
            records = rows(db)
        ids = {e["client_order_id"] for e in records}
        items = [e for e in items if e.get("client_order_id") not in ids] + records
        items.sort(key=lambda e: e.get("time", ""))
    return items, skipped


def sync(broker, path):
    """Refresh outstanding orders by stable ID. A failed GET never clears a lock."""
    with ledger(path) as db:
        pending = [e for e in rows(db) if e.get("broker_status") not in FINAL]
    errors = []
    for event in pending:
        cid = event["client_order_id"]
        try:
            state = broker.lookup(cid)
            if not state.get("broker_status") or not state.get("order_id"):
                raise ValueError("incomplete broker response")
            with ledger(path) as db:
                current = json.loads(db.execute("SELECT data FROM orders WHERE id=?", (cid,)).fetchone()[0])
                if current == event:
                    save(db, {**event, **state, "status": "submitted", "why": "", "synced_at": stamp()})
        except NotFound:
            age = (datetime.now(timezone.utc) - datetime.fromisoformat(event["time"])).total_seconds()
            if event.get("status") != "unknown" or age < NOT_SENT_AFTER:
                errors.append(f"{cid}: not at Alpaca yet. Sync again in a couple of minutes.")
                continue
            # Alpaca never received it, so it can't fill: clear the lock instead of blocking every future order.
            with ledger(path) as db:
                current = json.loads(db.execute("SELECT data FROM orders WHERE id=?", (cid,)).fetchone()[0])
                if current == event:
                    save(db, {**event, "status": "not_sent", "broker_status": "not_found", "synced_at": stamp(),
                              "why": "Alpaca has no order with this ID, so it was never placed."})
        except (OSError, RuntimeError, ValueError, KeyError) as err:
            errors.append(f"{cid}: {err}")
    return errors


def place(broker, order, reason, source, path, *, count=0, dry_orders=None):
    """Repeat limits immediately before submitting. Never retry a POST here."""
    symbol = order["symbol"]
    event = {"time": stamp(), "type": "order", "order_type": order.get("type", "market"),
             "source": source, "reason": reason, **{k: v for k, v in order.items() if k != "type"}}
    simulated = dry_orders is not None
    with ledger(path) as db:
        # Serialize the preflight across app windows and the CLI. A competing
        # writer sees the durable unknown record until the POST is resolved.
        unresolved = [e for e in rows(db) if e["status"] == "unknown"]
        if unresolved and not simulated:
            return _record(path, event, {"status": "blocked", "why": UNCERTAIN})
        opened = broker.open_orders()
        held = broker.positions()
        account = broker.account()
        market_open = broker.market_open()
        price = (broker.latest_price(symbol, require_recent=market_open and order["side"] == "buy")
                 if symbol in guardrails.WATCHLIST else 0.0)
        event["price"] = price
        if simulated:
            opened = opened + dry_orders
            reserved = sum(o["qty"] * o["limit_price"] for o in dry_orders if o["side"] == "buy")
            account = {**account, "buying_power": account["buying_power"] - reserved}
        blocked = guardrails.check_order(order, account, held, price, count,
                                         open_orders=opened, market_open=market_open)
        if blocked or not reason.strip():
            return _record(path, event, {"status": "blocked", "why": blocked or "A reason is required"})
        if simulated:
            dry_orders.append({"symbol": symbol, "side": order["side"], "qty": order["qty"],
                               "limit_price": order.get("limit_price") or price})
            return _record(path, event, {"status": "dry_run", "note": "Reserved in this simulation only"})
        cid = "paper-" + uuid.uuid4().hex
        event["client_order_id"] = cid
        save(db, {**event, "status": "unknown", "why": UNCERTAIN})

    try:
        body = {k: v for k, v in order.items() if k != "type"}
        receipt = broker.submit_order(**body, order_type=event["order_type"], client_order_id=cid)
        if not receipt.get("order_id") or not receipt.get("broker_status"):
            raise ValueError("incomplete receipt")
        result = {"status": "submitted", **receipt}
    except Rejected as exc:
        result = {"status": "rejected", "broker_status": "rejected", "why": str(exc)}
    except Exception as exc:
        result = {"status": "unknown", "why": f"{type(exc).__name__}. {UNCERTAIN}"}
    with ledger(path) as db:
        # A simultaneous reconciliation may already have found the order.
        previous = json.loads(db.execute("SELECT data FROM orders WHERE id=?", (cid,)).fetchone()[0])
        if previous["status"] == "unknown":
            save(db, {**event, **result})
        else:
            result = {k: v for k, v in previous.items() if k not in event}
    return _record(path, event, {**result, "client_order_id": cid})


def _record(path, event, result):
    try:
        log({**event, **result}, path)
    except OSError:
        if "client_order_id" not in event:
            raise
        result["warning"] = "Order saved in SQLite. JSONL copy failed."
    return result
