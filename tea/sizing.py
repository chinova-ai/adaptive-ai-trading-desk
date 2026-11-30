"""Risk-based position sizing.

qty = floor( risk_budget / per-share_risk ), then capped by notional limits.
Never returns a size when the stop is on the wrong side of entry.
"""
from __future__ import annotations

import math

from .config import Config
from .models import PortfolioState


def paper_fee_reserve(qty: int, price: float) -> float:
    fees = (max(.99, .0049 * qty) + max(1., .005 * qty) + .003 * qty
            + max(.01, .0000221 * qty * price) + max(.01, .000166 * qty))
    return math.ceil(fees * 2) / 2


def practice_position_size(policy: dict, state: PortfolioState, *, entry: float, stop: float,
                           fee_per_order: float = 0, symbol: str = "SPY",
                           open_stop_risk_usd: float = 0,
                           notional_cap_usd: float | None = None) -> int:
    risk = policy["risk"]
    reserve = max(risk["fee_reserve_per_order_usd"], fee_per_order) * 2
    per_trade = risk.get("per_trade_usd_by_symbol", {}).get(symbol, risk["per_trade_usd"])
    available_risk = min(per_trade, risk["portfolio_stop_risk_usd"] - open_stop_risk_usd)
    ceiling = min(risk["max_position_usd"], risk["max_gross_usd"] - state.gross_exposure,
                  state.cash - reserve)
    if notional_cap_usd is not None:
        ceiling = min(ceiling, float(notional_cap_usd))
    return max(0, min(int((available_risk - reserve) // (entry - stop)), int(ceiling // entry)))


def risk_budget_usd(cfg: Config, equity: float) -> float:
    pct = float(cfg.risk["capital"]["risk_per_trade_pct"]) / 100.0
    return equity * pct


def position_size(cfg: Config, state: PortfolioState, *, symbol: str,
                  entry: float, stop: float) -> tuple[int, dict]:
    """Return (qty, detail). qty==0 means do not trade; read detail['why']."""
    detail: dict = {"entry": entry, "stop": stop}
    if entry <= 0 or stop <= 0:
        return 0, {**detail, "why": "NON_POSITIVE_PRICE"}
    per_share_risk = entry - stop
    if per_share_risk <= 0:
        return 0, {**detail, "why": "STOP_ABOVE_ENTRY"}
    if per_share_risk / entry > 0.05:
        return 0, {**detail, "why": "STOP_TOO_WIDE_GT_5PCT"}

    budget = risk_budget_usd(cfg, state.equity)
    raw = math.floor(budget / per_share_risk)

    meta = cfg.instruments["symbols"].get(symbol.upper(), {})
    cap_notional = min(
        float(cfg.risk["orders"]["max_order_notional_usd"]),
        float(meta.get("max_notional_usd", cfg.risk["orders"]["max_order_notional_usd"])),
        float(cfg.risk["exposure"]["max_position_pct"]) / 100.0 * state.equity,
    )
    cap_qty = int(cap_notional // entry)

    qty = max(0, min(raw, cap_qty))
    notional = qty * entry
    if notional < float(cfg.risk["orders"]["min_order_notional_usd"]):
        return 0, {**detail, "why": "BELOW_MIN_NOTIONAL", "raw_qty": raw, "cap_qty": cap_qty}
    if state.cash < notional:
        affordable = int(state.cash // entry)
        if affordable * entry < float(cfg.risk["orders"]["min_order_notional_usd"]):
            return 0, {**detail, "why": "INSUFFICIENT_CASH"}
        qty = affordable
        notional = qty * entry

    return qty, {
        **detail,
        "risk_budget_usd": round(budget, 2),
        "risk_per_share": round(per_share_risk, 4),
        "risk_usd": round(qty * per_share_risk, 2),
        "notional": round(notional, 2),
        "raw_qty": raw,
        "cap_qty": cap_qty,
        "why": "OK",
    }
