"""Desktop-mediated paper execution gateway.

The Desktop connector injects OAuth into the agent session, not into child
Python processes. This module therefore never touches the network: it turns an
OrderPipeline-approved intent into explicit MCP `sim_trade_input_order`
arguments, and the agent feeds the broker's answer back into the drill driver.

No token, and no full account number, is printed or persisted here.
"""
from __future__ import annotations

from dataclasses import dataclass

from ..config import Config, redact_account_id
from ..guard import AccountGuard, InstrumentGuard

US_MARKET_ID = 100
_LIMIT = 1
_INTRADAY_ONLY = 1
_ORDER_SIDE = {"BUY": 1, "SELL": 2}


class GatewayError(RuntimeError):
    pass


@dataclass(frozen=True)
class SubmitRequest:
    client_order_id: str
    account: str
    account_id: str
    market: int
    arguments: dict

    def mcp_arguments(self) -> dict:
        return {"acc_id": self.account_id, **self.arguments}

    def public(self) -> dict:
        return {
            "client_order_id": self.client_order_id,
            "account": self.account,
            "account_redacted": redact_account_id(self.account_id),
            "market": self.market,
            **self.arguments,
        }


def build_submit_request(cfg: Config, decision) -> SubmitRequest:
    """Validate an approved decision and build the connector payload.

    Re-checks the paper/LIMIT/allowlist invariants even though OrderPipeline
    already did, because this payload is the last step before a broker call.
    """
    if not getattr(decision, "approved", False) or decision.intent is None:
        raise GatewayError("decision is not approved")
    cid = getattr(decision, "client_order_id", None)
    if not cid:
        raise GatewayError("approved decision has no client_order_id")

    intent = decision.intent.normalized()
    if not cfg.trading_enabled:
        raise GatewayError("TRADING_DISABLED")
    if intent.order_type != "LIMIT":
        raise GatewayError(f"ORDER_TYPE_DENIED {intent.order_type}")
    if intent.side not in _ORDER_SIDE:
        raise GatewayError(f"BAD_SIDE {intent.side}")
    if int(intent.qty) <= 0 or float(intent.limit_price) <= 0:
        raise GatewayError("BAD_QTY_OR_PRICE")

    acct = AccountGuard(cfg).assert_tradable(intent.account)
    meta = cfg.accounts["accounts"][intent.account]
    if acct.env != "paper" or meta.get("simulated") is not True:
        raise GatewayError("PAPER_ONLY")
    InstrumentGuard(cfg).assert_allowed(intent.symbol)

    market = int(meta.get("market_id", 0))
    if market != US_MARKET_ID:
        raise GatewayError(f"UNSUPPORTED_MARKET {market}")
    if len(cid.encode()) > 100:
        raise GatewayError("client_order_id exceeds connector text limit")

    arguments = {
        "market": market,
        "symbol": f"US.{intent.symbol}",
        "order_type": _LIMIT,
        "order_side": _ORDER_SIDE[intent.side],
        "qty": str(int(intent.qty)),
        "price": f"{float(intent.limit_price):.2f}",
        "order_trade_time_type": _INTRADAY_ONLY,
        "text": cid,
    }
    return SubmitRequest(client_order_id=cid, account=intent.account,
                         account_id=acct.account_id, market=market, arguments=arguments)


def build_cancel_arguments(account_id: str, market: int, broker_order_id: str) -> dict:
    if not broker_order_id:
        raise GatewayError("missing broker_order_id")
    return {"acc_id": account_id, "market": int(market), "order_id": str(broker_order_id)}
