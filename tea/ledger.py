"""Append-only audit log, deterministic client order IDs, duplicate guard,
and an order state machine with reconciliation helpers.

Design goals:
- deterministic: same intent -> same client_order_id (idempotent retries)
- durable: idempotency keys survive process restart
- auditable: every state change is one JSONL line with a reason code
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
AUDIT_DIR = ROOT / "logs" / "audit"


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def make_client_order_id(*, account: str, symbol: str, side: str, qty: int,
                         limit_price: float, strategy: str, bar_ts: str) -> str:
    """Stable ID for one logical intent. Same inputs -> same ID, always."""
    payload = "|".join([
        account, symbol.upper(), side.upper(), str(int(qty)),
        f"{float(limit_price):.4f}", strategy, bar_ts,
    ])
    return "coid_" + hashlib.sha256(payload.encode()).hexdigest()[:24]


class AuditLog:
    """One JSONL file per UTC day. Thread-safe append with fsync on write."""

    def __init__(self, directory: Path | str = AUDIT_DIR, clock=utc_now):
        self.dir = Path(directory)
        self.dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._clock = clock
        self._seq = 0

    def write(self, event: str, **fields) -> dict:
        with self._lock:
            self._seq += 1
            rec = {"seq": self._seq, "ts": self._clock(), "event": event}
            rec.update(fields)
            path = self.dir / f"{rec['ts'][:10]}.jsonl"
            with path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, sort_keys=True, default=str) + "\n")
                fh.flush()
                os.fsync(fh.fileno())
            return rec


class DuplicateOrderError(RuntimeError):
    pass


class IdempotencyStore:
    """Persists reserved client_order_ids. Reserve is atomic and durable."""

    def __init__(self, path: Path | str, clock=time.time):
        self.path = Path(path)
        self._clock = clock
        self._lock = threading.RLock()

    def _read(self) -> dict:
        if not self.path.exists():
            return {}
        with self.path.open("r", encoding="utf-8") as fh:
            return json.load(fh)

    def _write_atomic(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(self.path.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(data, fh, sort_keys=True, indent=1)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def reserve(self, client_order_id: str, meta: dict) -> dict:
        """Return the existing record if already reserved, else create it."""
        with self._lock:
            data = self._read()
            existing = data.get(client_order_id)
            if existing:
                return existing
            rec = {"created_ts": self._clock(), "meta": meta, "status": "RESERVED"}
            data[client_order_id] = rec
            self._write_atomic(data)
            return rec

    def mark(self, client_order_id: str, status: str) -> None:
        with self._lock:
            data = self._read()
            if client_order_id not in data:
                raise KeyError(f"unknown client_order_id {client_order_id}")
            data[client_order_id]["status"] = status
            data[client_order_id]["updated_ts"] = self._clock()
            self._write_atomic(data)

    def get(self, client_order_id: str) -> dict | None:
        with self._lock:
            return self._read().get(client_order_id)


class TransitionError(RuntimeError):
    pass


# Order lifecycle. Broker states map onto these.
ALLOWED = {
    "NEW": {"SUBMITTED", "REJECTED", "CANCELED"},
    "SUBMITTED": {"PARTIAL", "FILLED", "CANCELED", "REJECTED", "EXPIRED"},
    "PARTIAL": {"PARTIAL", "FILLED", "CANCELED", "EXPIRED"},
    "FILLED": set(),
    "CANCELED": set(),
    "REJECTED": set(),
    "EXPIRED": set(),
}
TERMINAL = {"FILLED", "CANCELED", "REJECTED", "EXPIRED"}


@dataclass(kw_only=True)
class Order:
    client_order_id: str
    symbol: str
    side: str
    qty: int
    filled_qty: int = 0
    limit_price: float = 0.0
    avg_fill_price: float = 0.0
    status: str = "NEW"
    broker_order_id: str | None = None
    history: list = field(default_factory=list)

    def fresh_copy(self) -> "Order":
        """A clean copy for a simulator/broker to own, so state cannot be aliased."""
        return Order(client_order_id=self.client_order_id, symbol=self.symbol,
                     side=self.side, qty=self.qty, limit_price=self.limit_price)

    def transition(self, new_status: str, *, filled_qty: int | None = None,
                   avg_fill_price: float | None = None, why: str = "") -> None:
        if new_status not in ALLOWED.get(self.status, set()):
            raise TransitionError(f"{self.symbol}: {self.status} -> {new_status} not allowed")
        if filled_qty is not None:
            if filled_qty < self.filled_qty or filled_qty > self.qty:
                raise TransitionError(f"{self.symbol}: bad filled_qty {filled_qty}")
            self.filled_qty = filled_qty
        if avg_fill_price is not None:
            self.avg_fill_price = float(avg_fill_price)
        self.history.append((utc_now(), self.status, new_status, why))
        self.status = new_status

    @property
    def remaining(self) -> int:
        return self.qty - self.filled_qty

    @property
    def is_open(self) -> bool:
        return self.status not in TERMINAL


class OrderBook:
    """In-memory mirror of our own orders, keyed by deterministic ID."""

    def __init__(self):
        self._orders: dict[str, Order] = {}

    def add(self, order: Order) -> Order:
        if order.client_order_id in self._orders:
            raise DuplicateOrderError(order.client_order_id)
        self._orders[order.client_order_id] = order
        return order

    def get(self, client_order_id: str) -> Order | None:
        return self._orders.get(client_order_id)

    def open_orders(self) -> list[Order]:
        return [o for o in self._orders.values() if o.is_open]

    def open_notional(self) -> float:
        return sum(o.remaining * o.limit_price for o in self.open_orders())

    def all(self) -> list[Order]:
        return list(self._orders.values())


def reconcile(ours: OrderBook, broker_positions: dict[str, int],
              broker_open_orders: dict[str, dict]) -> list[str]:
    """Return human-readable discrepancies. Empty list means clean.

    broker_positions: {symbol: net_qty}
    broker_open_orders: {client_order_id: {"status":..., "filled_qty":..., "qty":...}}
    """
    problems: list[str] = []

    expected: dict[str, int] = {}
    for o in ours.all():
        if o.side.upper() == "BUY":
            expected[o.symbol] = expected.get(o.symbol, 0) + o.filled_qty
        else:
            expected[o.symbol] = expected.get(o.symbol, 0) - o.filled_qty

    for sym in sorted(set(expected) | set(broker_positions)):
        exp, act = expected.get(sym, 0), int(broker_positions.get(sym, 0))
        if exp != act:
            problems.append(f"POSITION_MISMATCH {sym}: expected {exp} got {act}")

    for o in ours.open_orders():
        b = broker_open_orders.get(o.client_order_id)
        if b is None:
            problems.append(f"OPEN_ORDER_MISSING_AT_BROKER {o.client_order_id}")
            continue
        if int(b.get("filled_qty", 0)) != o.filled_qty:
            problems.append(
                f"FILL_MISMATCH {o.client_order_id}: ours {o.filled_qty} broker {b.get('filled_qty')}"
            )

    for cid in sorted(set(broker_open_orders) - {o.client_order_id for o in ours.open_orders()}):
        problems.append(f"UNTRACKED_BROKER_ORDER {cid}")
    return problems
