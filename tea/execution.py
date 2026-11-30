"""Order pipeline: guard -> risk -> size -> duplicate reserve -> (paper) submit.

The pipeline returns a decision. Nothing is sent unless `execute()` is called
with a local PaperBroker. The real broker adapter has no working order path in
this build, so live submission is structurally impossible.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .broker.paper_broker import PaperBroker
from .config import Config
from .guard import GuardError, PreTradeGuard
from .ledger import (AuditLog, IdempotencyStore, Order, OrderBook,
                     make_client_order_id)
from .models import OrderIntent, PortfolioState
from .risk import RiskEngine


@dataclass
class ExecutionDecision:
    approved: bool
    intent: OrderIntent | None
    client_order_id: str | None = None
    codes: list[str] = field(default_factory=list)
    detail: dict = field(default_factory=dict)

    def explain(self) -> str:
        return "APPROVED" if self.approved else "REJECTED: " + ", ".join(self.codes)


class OrderPipeline:
    def __init__(self, cfg: Config, *, idempotency: IdempotencyStore,
                 audit: AuditLog, book: OrderBook | None = None):
        self.cfg = cfg
        self.guard = PreTradeGuard(cfg)
        self.risk = RiskEngine(cfg)
        self.idem = idempotency
        self.audit = audit
        self.book = book or OrderBook()

    def propose(self, intent: OrderIntent, state: PortfolioState) -> ExecutionDecision:
        intent = intent.normalized()
        try:
            self.guard.check(intent)
        except GuardError as exc:
            self.audit.write("ORDER_REJECTED", code=exc.code, symbol=intent.symbol,
                             account=intent.account, detail=exc.message)
            return ExecutionDecision(False, intent, codes=[exc.code])

        # size guard: refuse an entry whose stop is invalid
        decision = self.risk.pre_trade(intent, state)
        if not decision.ok:
            self.audit.write("ORDER_REJECTED", codes=decision.codes, symbol=intent.symbol,
                             account=intent.account, detail=decision.detail)
            return ExecutionDecision(False, intent, codes=decision.codes, detail=decision.detail)

        cid = make_client_order_id(
            account=intent.account, symbol=intent.symbol, side=intent.side,
            qty=intent.qty, limit_price=intent.limit_price,
            strategy=intent.strategy, bar_ts=intent.bar_ts,
        )
        existing = self.idem.get(cid)
        if existing is not None:
            self.audit.write("ORDER_DUPLICATE_BLOCKED", client_order_id=cid,
                             symbol=intent.symbol, prior_status=existing.get("status"))
            return ExecutionDecision(False, intent, client_order_id=cid,
                                     codes=["DUPLICATE_ORDER"])

        return ExecutionDecision(True, intent, client_order_id=cid, detail=decision.detail)

    def execute(self, decision: ExecutionDecision, broker: PaperBroker) -> dict:
        """Send an approved decision to the local paper simulator."""
        if not decision.approved or decision.intent is None:
            raise PermissionError("decision not approved")
        if not isinstance(broker, PaperBroker):
            raise PermissionError("only the local PaperBroker is permitted in this build")
        intent = decision.intent
        cid = decision.client_order_id or ""

        self.idem.reserve(cid, {
            "symbol": intent.symbol, "side": intent.side, "qty": intent.qty,
            "limit_price": intent.limit_price, "strategy": intent.strategy,
            "bar_ts": intent.bar_ts,
        })
        order = Order(client_order_id=cid, symbol=intent.symbol, side=intent.side,
                      qty=intent.qty, limit_price=intent.limit_price)
        self.book.add(order)
        status = broker.submit(order)
        order.transition("SUBMITTED", why="broker_ack")
        self.idem.mark(cid, status["status"])
        self.audit.write("ORDER_SUBMITTED", client_order_id=cid, symbol=intent.symbol,
                         qty=intent.qty, limit_price=intent.limit_price,
                         broker_order_id=status["broker_order_id"])
        return status

    def announce_fill(self, cid: str, broker: PaperBroker) -> dict:
        """Sync one order's broker state into our book + audit."""
        status = broker.status(cid)
        order = self.book.get(cid)
        if order is None:
            raise KeyError(cid)
        if (order.status != status["status"]
                or order.filled_qty != status["filled_qty"]
                or order.avg_fill_price != status["avg_fill_price"]):
            order.transition(status["status"], filled_qty=status["filled_qty"],
                             avg_fill_price=status["avg_fill_price"], why="broker_sync")
            self.idem.mark(cid, status["status"])
            self.audit.write("ORDER_STATE", client_order_id=cid,
                             status=status["status"], filled_qty=status["filled_qty"])
        return status
