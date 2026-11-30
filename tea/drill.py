"""Approved paper lifecycle drill driver (see docs/04-paper-lifecycle-test.md).

The driver never talks to the broker. It produces MCP argument payloads, records
the broker's answers, and reconciles. The human approval record and
`trading_enabled` remain external gates.

Drill orders are tagged `lifecycle_drill`; they are not strategy entries, so the
per-symbol entry counter is intentionally empty. The total order count is still
hard-capped and persisted.
"""
from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .broker.paper_gateway import build_submit_request
from .config import Config, ROOT, redact_account_id
from .execution import OrderPipeline
from .guard import AccountGuard
from .ledger import AuditLog, IdempotencyStore, Order, OrderBook, reconcile, utc_now
from .models import ET, OrderIntent, PortfolioState, Position

DRILL_DIR = ROOT / "logs" / "drill"
MAX_DRILL_ORDERS = 5
DRILL_QTY = 1
DRILL_SYMBOL = "SPY"
DRILL_STRATEGY = "lifecycle_drill"
DRILL_START = 10 * 60
DRILL_END = 15 * 60
TERMINAL = {"FILLED", "CANCELED", "REJECTED", "EXPIRED"}
_STATUSES = {"SUBMITTED", "PARTIAL", "FILLED", "CANCELED", "REJECTED", "EXPIRED"}


class DrillError(RuntimeError):
    pass


def session_path(drill_id: str) -> Path:
    return DRILL_DIR / drill_id / "session.json"


@dataclass
class DrillSession:
    path: Path
    data: dict

    # ---------- lifecycle ----------
    @classmethod
    def create(cls, *, drill_id: str, account: str, cash: float,
               positions: dict | None = None, path: Path | None = None) -> "DrillSession":
        cfg = Config.load()
        acct = AccountGuard(cfg).assert_tradable(account)
        p = path or session_path(drill_id)
        data = {
            "version": 1,
            "drill_id": drill_id,
            "account": account,
            "account_redacted": redact_account_id(acct.account_id),
            "market": int(cfg.accounts["accounts"][account].get("market_id", 0)),
            "created_utc": utc_now(),
            "cash": float(cash),
            "start_cash": float(cash),
            "last_price": 0.0,
            "orders": [],
            "positions": {k.upper(): {"qty": int(v), "avg_price": 0.0}
                          for k, v in (positions or {}).items() if int(v)},
        }
        s = cls(p, data)
        s.save()
        return s

    @classmethod
    def load(cls, drill_id: str, path: Path | None = None) -> "DrillSession":
        p = path or session_path(drill_id)
        if not p.exists():
            raise DrillError(f"drill session not found: {p}")
        with p.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        return cls(p, data)

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(self.path.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(self.data, fh, indent=1, sort_keys=True)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    # ---------- helpers ----------
    def _audit(self) -> AuditLog:
        return AuditLog(self.path.parent / "audit")

    def _idem(self) -> IdempotencyStore:
        return IdempotencyStore(self.path.parent / "idem.json")

    def _book(self) -> OrderBook:
        book = OrderBook()
        for rec in self.data["orders"]:
            o = Order(client_order_id=rec["client_order_id"], symbol=rec["symbol"],
                      side=rec["side"], qty=int(rec["qty"]),
                      limit_price=float(rec["limit_price"]))
            o.status = rec["status"]
            o.filled_qty = int(rec["filled_qty"])
            o.avg_fill_price = float(rec["avg_fill_price"])
            o.broker_order_id = rec.get("broker_order_id")
            o.history = [tuple(h) for h in rec.get("history", [])]
            book.add(o)
        return book

    def _record(self, cid: str) -> dict:
        for rec in self.data["orders"]:
            if rec["client_order_id"] == cid:
                return rec
        raise DrillError(f"unknown client_order_id {cid}")

    def _positions(self) -> dict[str, Position]:
        last = float(self.data.get("last_price") or 0.0)
        out = {}
        for sym, p in self.data["positions"].items():
            if int(p["qty"]) == 0:
                continue
            out[sym] = Position(sym, int(p["qty"]), float(p.get("avg_price", 0.0)), last)
        return out

    def _equity(self) -> float:
        return float(self.data["cash"]) + sum(p.market_value for p in self._positions().values())

    def _state(self, quote_age_s: float) -> PortfolioState:
        equity = self._equity()
        return PortfolioState(
            equity=equity, cash=float(self.data["cash"]), positions=self._positions(),
            day_start_equity=float(self.data["start_cash"]), peak_equity=max(equity, float(self.data["start_cash"])),
            orders_today=len(self.data["orders"]), quote_age_s=quote_age_s,
        )

    def _pipeline(self, cfg: Config, book: OrderBook | None = None) -> OrderPipeline:
        return OrderPipeline(cfg, idempotency=self._idem(), audit=self._audit(),
                             book=book or self._book())

    # ---------- drill steps ----------
    def propose(self, cfg: Config, *, case: str, side: str, qty: int, limit_price: float,
                last_price: float, quote_age_s: float = 5.0,
                now_et: datetime | None = None, bar_ts: str | None = None) -> dict:
        if len(self.data["orders"]) >= MAX_DRILL_ORDERS:
            raise DrillError(f"drill order cap {MAX_DRILL_ORDERS} reached")
        if int(qty) != DRILL_QTY:
            raise DrillError(f"drill qty must be {DRILL_QTY}")
        now = now_et or datetime.now(ET)
        minutes = now.hour * 60 + now.minute
        if not DRILL_START <= minutes <= DRILL_END:
            raise DrillError("outside the drill window 10:00-15:00 ET")

        self.data["last_price"] = float(last_price)
        intent = OrderIntent(
            account=self.data["account"], symbol=DRILL_SYMBOL, side=side.upper(),
            qty=int(qty), limit_price=float(limit_price), order_type="LIMIT",
            strategy=DRILL_STRATEGY, bar_ts=bar_ts or now.strftime("%Y-%m-%dT%H:%M"),
            reason=case,
        )
        pipe = self._pipeline(cfg)
        decision = pipe.propose(intent, self._state(quote_age_s))
        if not decision.approved:
            self.save()
            return {"approved": False, "case": case, "codes": decision.codes,
                    "account": self.data["account"]}

        request = build_submit_request(cfg, decision)
        cid = request.client_order_id
        pipe.idem.reserve(cid, {
            "symbol": intent.symbol, "side": intent.side, "qty": intent.qty,
            "limit_price": intent.limit_price, "strategy": intent.strategy,
            "bar_ts": intent.bar_ts, "case": case,
        })
        order = Order(client_order_id=cid, symbol=intent.symbol, side=intent.side,
                      qty=intent.qty, limit_price=intent.limit_price)
        pipe.book.add(order)
        pipe.audit.write("ORDER_PREPARED", client_order_id=cid, case=case,
                         symbol=intent.symbol, side=intent.side, qty=intent.qty,
                         limit_price=intent.limit_price)
        self.data["orders"].append({
            "client_order_id": cid, "case": case, "symbol": intent.symbol,
            "side": intent.side, "qty": int(intent.qty), "bar_ts": intent.bar_ts,
            "limit_price": float(intent.limit_price), "status": "NEW",
            "filled_qty": 0, "avg_fill_price": 0.0, "broker_order_id": None,
            "history": [],
        })
        self.save()
        return {
            "approved": True, "case": case, "client_order_id": cid,
            "account": request.account, "account_redacted": redact_account_id(request.account_id),
            "mcp_tool": "sim_trade_input_order", "mcp_arguments": request.public(),
        }

    def ack(self, *, client_order_id: str, broker_order_id: str | None,
            status: str, filled_qty: int = 0, avg_fill_price: float = 0.0,
            cfg: Config | None = None) -> dict:
        status = status.upper()
        if status not in _STATUSES:
            raise DrillError(f"unknown status {status}")
        rec = self._record(client_order_id)
        if rec["status"] in TERMINAL:
            raise DrillError(f"{client_order_id} already terminal ({rec['status']})")

        book = self._book()
        order = book.get(client_order_id)
        assert order is not None
        if broker_order_id:
            order.broker_order_id = str(broker_order_id)
        pipe = self._pipeline(cfg or Config.load(), book=book)

        if status == "SUBMITTED":
            if order.status == "NEW":
                order.transition("SUBMITTED", why="broker_ack")
            pipe.idem.mark(client_order_id, "SUBMITTED")
            pipe.audit.write("ORDER_SUBMITTED", client_order_id=client_order_id,
                             broker_order_id=order.broker_order_id)
        elif status in ("PARTIAL", "FILLED"):
            filled = int(filled_qty)
            if filled <= order.filled_qty or filled > order.qty:
                raise DrillError(f"bad filled_qty {filled} for order qty {order.qty}")
            if avg_fill_price <= 0:
                raise DrillError("avg_fill_price required for a fill")
            if order.status == "NEW":
                order.transition("SUBMITTED", why="broker_fill_ack")
            self._apply_fill(order, filled - order.filled_qty, avg_fill_price)
            order.transition(status, filled_qty=filled, avg_fill_price=avg_fill_price,
                             why="broker_fill")
            pipe.idem.mark(client_order_id, status)
            pipe.audit.write("ORDER_STATE", client_order_id=client_order_id,
                             status=status, filled_qty=filled,
                             avg_fill_price=avg_fill_price)
        else:
            order.transition(status, why="broker_state")
            pipe.idem.mark(client_order_id, status)
            pipe.audit.write("ORDER_STATE", client_order_id=client_order_id, status=status)

        rec.update({"status": order.status, "filled_qty": order.filled_qty,
                    "avg_fill_price": order.avg_fill_price,
                    "broker_order_id": order.broker_order_id,
                    "history": [list(h) for h in order.history]})
        self.save()
        return {"client_order_id": client_order_id, "status": order.status,
                "filled_qty": order.filled_qty, "avg_fill_price": order.avg_fill_price,
                "broker_order_id": order.broker_order_id}

    def _apply_fill(self, order: Order, delta: int, price: float) -> None:
        if delta <= 0:
            return
        sym = order.symbol
        pos = self.data["positions"].setdefault(sym, {"qty": 0, "avg_price": 0.0})
        if order.side == "BUY":
            self.data["cash"] = float(self.data["cash"]) - delta * price
            new_qty = int(pos["qty"]) + delta
            pos["avg_price"] = ((int(pos["qty"]) * float(pos["avg_price"])) + delta * price) / new_qty
            pos["qty"] = new_qty
        else:
            if delta > int(pos["qty"]):
                raise DrillError(f"sell {delta} exceeds position {pos['qty']}")
            self.data["cash"] = float(self.data["cash"]) + delta * price
            pos["qty"] = int(pos["qty"]) - delta
            if int(pos["qty"]) == 0:
                pos["avg_price"] = 0.0

    def cancel_ack(self, *, client_order_id: str, broker_order_id: str | None = None,
                   cfg: Config | None = None) -> dict:
        rec = self._record(client_order_id)
        if rec["status"] in TERMINAL:
            return {"client_order_id": client_order_id, "status": rec["status"]}
        book = self._book()
        order = book.get(client_order_id)
        assert order is not None
        if broker_order_id:
            order.broker_order_id = str(broker_order_id)
        order.transition("CANCELED", why="broker_cancel")
        pipe = self._pipeline(cfg or Config.load(), book=book)
        pipe.idem.mark(client_order_id, "CANCELED")
        pipe.audit.write("ORDER_STATE", client_order_id=client_order_id, status="CANCELED",
                         broker_order_id=order.broker_order_id)
        rec.update({"status": order.status, "broker_order_id": order.broker_order_id,
                    "history": [list(h) for h in order.history]})
        self.save()
        return {"client_order_id": client_order_id, "status": order.status,
                "filled_qty": order.filled_qty, "broker_order_id": order.broker_order_id}

    def reconcile(self, *, positions: dict[str, int], open_orders: dict[str, dict]) -> list[str]:
        problems = reconcile(self._book(), positions, open_orders)
        self._audit().write("RECONCILED", drill_id=self.data["drill_id"],
                            problems=problems, positions=positions,
                            open_orders=open_orders)
        return problems

    def refusal_check(self, case: str, cfg: Config) -> dict:
        """L9/L10: prove the guard refuses without any broker call."""
        if case == "L9":
            intent = OrderIntent("live_do_not_touch", DRILL_SYMBOL, "BUY", 1, 1.0,
                                 strategy=DRILL_STRATEGY, reason=case)
        elif case == "L10":
            cfg = Config(risk={**cfg.risk, "trading_enabled": False},
                         instruments=cfg.instruments, accounts=cfg.accounts, runtime=cfg.runtime)
            intent = OrderIntent(self.data["account"], DRILL_SYMBOL, "BUY", 1, 1.0,
                                 strategy=DRILL_STRATEGY, reason=case)
        else:
            raise DrillError("refusal_check supports L9 and L10")
        decision = self._pipeline(cfg).propose(intent, self._state(1.0))
        self._audit().write("DRILL_REFUSAL", case=case, codes=decision.codes)
        return {"case": case, "approved": decision.approved, "codes": decision.codes}

    def summary(self) -> dict:
        return {
            "drill_id": self.data["drill_id"], "account": self.data["account"],
            "account_redacted": self.data["account_redacted"],
            "orders": len(self.data["orders"]), "cash": round(float(self.data["cash"]), 2),
            "equity": round(self._equity(), 2),
            "positions": {k: v["qty"] for k, v in self.data["positions"].items() if v["qty"]},
            "records": [{k: r[k] for k in ("case", "client_order_id", "side", "status",
                                           "filled_qty", "avg_fill_price", "broker_order_id")}
                        for r in self.data["orders"]],
        }
