"""Deterministic paper broker for offline drills and unit tests.

No network. Prices are supplied by the caller, so fills are reproducible.
Mirrors the subset of lifecycle behavior we must verify against the real
connector: submit -> ack -> partial -> filled, and submit -> cancel.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from ..ledger import Order


@dataclass
class _Book:
    orders: dict[str, Order] = field(default_factory=dict)
    positions: dict[str, int] = field(default_factory=dict)
    cash: float = 0.0
    fills: list[dict] = field(default_factory=list)


class PaperBroker:
    def __init__(self, cash: float = 100_000.0):
        self._b = _Book(cash=cash)
        self._next_id = 0

    def submit(self, order: Order, *, ack_price: float | None = None) -> dict:
        if order.client_order_id in self._b.orders:
            raise RuntimeError(f"duplicate client_order_id {order.client_order_id}")
        mine = order.fresh_copy()
        self._next_id += 1
        mine.broker_order_id = f"PB{self._next_id:04d}"
        self._b.orders[mine.client_order_id] = mine
        mine.transition("SUBMITTED", why="paper_ack")
        return self.status(mine.client_order_id)

    def fill(self, client_order_id: str, qty: int, price: float, *, final: bool = False) -> dict:
        order = self._b.orders[client_order_id]
        new_filled = order.filled_qty + qty
        if new_filled > order.qty:
            raise ValueError("overfill")
        signed = qty if order.side.upper() == "BUY" else -qty
        self._b.positions[order.symbol] = self._b.positions.get(order.symbol, 0) + signed
        self._b.cash -= signed * price
        self._b.fills.append({"cid": client_order_id, "qty": qty, "price": price})
        avg = (order.avg_fill_price * order.filled_qty + price * qty) / new_filled
        status = "FILLED" if final or new_filled == order.qty else "PARTIAL"
        order.transition(status, filled_qty=new_filled, avg_fill_price=avg, why="paper_fill")
        return self.status(client_order_id)

    def cancel(self, client_order_id: str) -> dict:
        order = self._b.orders[client_order_id]
        order.transition("CANCELED", why="paper_cancel")
        return self.status(client_order_id)

    def status(self, client_order_id: str) -> dict:
        o = self._b.orders[client_order_id]
        return {
            "client_order_id": o.client_order_id,
            "broker_order_id": o.broker_order_id,
            "symbol": o.symbol,
            "side": o.side,
            "qty": o.qty,
            "filled_qty": o.filled_qty,
            "avg_fill_price": round(o.avg_fill_price, 4),
            "status": o.status,
        }

    def positions(self) -> dict[str, int]:
        return {s: q for s, q in self._b.positions.items() if q != 0}

    def cash(self) -> float:
        return round(self._b.cash, 2)

    def open_orders(self) -> dict[str, dict]:
        return {
            cid: {"status": o.status, "filled_qty": o.filled_qty, "qty": o.qty}
            for cid, o in self._b.orders.items() if o.is_open
        }
