"""Deterministic pre-trade risk engine.

Pure function of (config, intent, portfolio state). No clocks beyond the state
it is given, no randomness, no network. Every rejection carries a stable code
so it can be counted, tested and audited.
"""
from __future__ import annotations

from .config import Config
from .models import OrderIntent, PortfolioState, RiskDecision


class RiskEngine:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.r = cfg.risk
        self.symbol_meta = {s.upper(): m for s, m in cfg.instruments["symbols"].items()}

    # ---------- halts ----------
    def halts(self, state: PortfolioState) -> list[str]:
        codes: list[str] = []
        losses = self.r["losses"]
        if state.day_loss_pct >= float(losses["max_daily_loss_pct"]):
            codes.append("HALT_DAILY_LOSS")
        if state.drawdown_pct >= float(losses["max_drawdown_pct"]):
            codes.append("HALT_DRAWDOWN")
        if state.consecutive_losses >= int(losses["consecutive_loss_halt"]):
            codes.append("HALT_CONSECUTIVE_LOSSES")
        if state.quote_age_s > float(losses["halt_on_data_stale_seconds"]):
            codes.append("HALT_STALE_DATA")
        if state.equity < float(self.r["capital"]["min_equity_usd"]):
            codes.append("HALT_LOW_EQUITY")
        return codes

    # ---------- sizing ceiling ----------
    def max_qty_for(self, symbol: str, price: float, state: PortfolioState) -> int:
        if price <= 0 or state.equity <= 0:
            return 0
        exp = self.r["exposure"]
        meta = self.symbol_meta.get(symbol.upper(), {})
        caps = [
            float(self.r["orders"]["max_order_notional_usd"]),
            float(meta.get("max_notional_usd", self.r["orders"]["max_order_notional_usd"])),
            float(exp["max_position_pct"]) / 100.0 * state.equity,
            float(exp["max_symbol_concentration_pct"]) / 100.0 * state.equity
            - max(0.0, state.positions.get(symbol.upper(), None).market_value
                  if symbol.upper() in state.positions else 0.0),
        ]
        # remaining gross budget
        gross_budget = float(exp["max_gross_exposure_pct"]) / 100.0 * state.equity - state.gross_exposure
        caps.append(max(0.0, gross_budget))
        return max(0, int(min(caps) // price))

    # ---------- main check ----------
    def pre_trade(self, intent: OrderIntent, state: PortfolioState) -> RiskDecision:
        intent = intent.normalized()
        codes: list[str] = []

        if intent.side == "SELL":
            codes.extend(self.exit_allowed(state).codes)
            position = state.positions.get(intent.symbol)
            if position is None or intent.qty > position.qty:
                codes.append("NO_SHORT_SELL")
            if position is None or position.qty == 0:
                codes.append("NO_POSITION_TO_SELL")
            return RiskDecision(ok=not codes, codes=sorted(set(codes)))

        halt_codes = self.halts(state)
        codes.extend(halt_codes)

        orders = self.r["orders"]
        exp = self.r["exposure"]

        if state.orders_today >= int(orders["max_orders_per_day"]):
            codes.append("MAX_ORDERS_PER_DAY")

        notional = intent.notional
        if notional < float(orders["min_order_notional_usd"]):
            codes.append("BELOW_MIN_NOTIONAL")
        if notional > float(orders["max_order_notional_usd"]):
            codes.append("ABOVE_MAX_ORDER_NOTIONAL")

        meta = self.symbol_meta.get(intent.symbol, {})
        if notional > float(meta.get("max_notional_usd", 0)):
            codes.append("ABOVE_SYMBOL_NOTIONAL")

        pos = state.positions.get(intent.symbol)
        current_qty = pos.qty if pos else 0
        current_value = pos.market_value if pos else 0.0

        if intent.side == "BUY":
            if state.entries_today_by_symbol.get(intent.symbol, 0) >= int(
                    self.r["session"]["max_entries_per_symbol_per_day"]):
                codes.append("MAX_ENTRIES_PER_SYMBOL")
            new_value = current_value + notional
            if new_value > float(exp["max_position_pct"]) / 100.0 * state.equity + 1e-9:
                codes.append("MAX_POSITION_PCT")
            if new_value > float(exp["max_symbol_concentration_pct"]) / 100.0 * state.equity + 1e-9:
                codes.append("MAX_SYMBOL_CONCENTRATION")
            if current_qty == 0 and len(state.positions) >= int(exp["max_open_positions"]):
                codes.append("MAX_OPEN_POSITIONS")
            if state.gross_exposure + notional > float(exp["max_gross_exposure_pct"]) / 100.0 * state.equity + 1e-9:
                codes.append("MAX_GROSS_EXPOSURE")
            if state.net_exposure + notional > float(exp["max_net_exposure_pct"]) / 100.0 * state.equity + 1e-9:
                codes.append("MAX_NET_EXPOSURE")
            if notional > state.cash + 1e-9:
                codes.append("INSUFFICIENT_CASH")
        else:  # SELL: long-only build, so only reduce existing longs
            if intent.qty > current_qty:
                codes.append("NO_SHORT_SELL")
            if intent.qty > current_qty and current_qty == 0:
                codes.append("NO_POSITION_TO_SELL")

        return RiskDecision(
            ok=not codes,
            codes=sorted(set(codes)),
            max_qty=self.max_qty_for(intent.symbol, intent.limit_price, state),
            detail={
                "notional": round(notional, 2),
                "gross_exposure": round(state.gross_exposure, 2),
                "net_exposure": round(state.net_exposure, 2),
                "day_loss_pct": round(state.day_loss_pct, 3),
                "drawdown_pct": round(state.drawdown_pct, 3),
            },
        )

    # ---------- exits ----------
    def exit_allowed(self, state: PortfolioState) -> RiskDecision:
        """Risk-reducing exits stay allowed during halts; only data loss blocks them."""
        codes = [c for c in self.halts(state) if c == "HALT_STALE_DATA"]
        return RiskDecision(ok=not codes, codes=codes)
