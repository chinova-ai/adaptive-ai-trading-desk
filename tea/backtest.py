"""Bar-by-bar evaluator used to validate entry/exit rules offline.

Not a production backtester: single position, one symbol, fixed slippage,
conservative same-bar assumption (stop is checked before target). Its job is to
prove that rules are executable and to compare strategies on the same tape.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Sequence

from .config import Config, parse_hhmm
from .models import ET, OrderIntent, PortfolioState, Position
from .risk import RiskEngine
from .scout import build_proposal, completed_session
from .sizing import position_size, practice_position_size
from .strategies.base import Bar, EvalContext, Signal


@dataclass
class Trade:
    symbol: str
    entry_ts: str
    entry: float
    qty: int
    stop: float
    target: float
    exit_ts: str = ""
    exit: float = 0.0
    reason: str = ""
    pnl: float = 0.0
    r_multiple: float = 0.0
    fees: float = 0.0


@dataclass
class BacktestResult:
    strategy: str
    symbol: str
    start_equity: float
    end_equity: float
    trades: list[Trade] = field(default_factory=list)
    equity_curve: list[float] = field(default_factory=list)

    @property
    def total_return_pct(self) -> float:
        return (self.end_equity / self.start_equity - 1) * 100 if self.start_equity else 0.0

    @property
    def max_drawdown_pct(self) -> float:
        peak, worst = self.start_equity, 0.0
        for eq in self.equity_curve:
            peak = max(peak, eq)
            if peak:
                worst = max(worst, (peak - eq) / peak * 100)
        return worst

    @property
    def win_rate(self) -> float:
        if not self.trades:
            return 0.0
        return sum(1 for t in self.trades if t.pnl > 0) / len(self.trades) * 100

    @property
    def profit_factor(self) -> float:
        gross_win = sum(t.pnl for t in self.trades if t.pnl > 0)
        gross_loss = -sum(t.pnl for t in self.trades if t.pnl < 0)
        if gross_loss == 0:
            return float("inf") if gross_win > 0 else 0.0
        return gross_win / gross_loss

    @property
    def avg_r(self) -> float:
        if not self.trades:
            return 0.0
        return sum(t.r_multiple for t in self.trades) / len(self.trades)

    def summary(self) -> dict:
        return {
            "strategy": self.strategy,
            "symbol": self.symbol,
            "trades": len(self.trades),
            "total_return_pct": round(self.total_return_pct, 3),
            "max_drawdown_pct": round(self.max_drawdown_pct, 3),
            "win_rate_pct": round(self.win_rate, 1),
            "profit_factor": round(self.profit_factor, 2) if self.profit_factor != float("inf") else "inf",
            "avg_r": round(self.avg_r, 2),
            "fees_usd": round(sum(t.fees for t in self.trades), 2),
            "end_equity": round(self.end_equity, 2),
        }


def run(cfg: Config, strategy, bars: Sequence[Bar], *, symbol: str = "SPY",
        start_equity: float = 100_000.0, slippage_bps: float = 2.0,
        half_spread_bps: float = 0.0, commission_per_order: float = 0.0) -> BacktestResult:
    slip = (slippage_bps + half_spread_bps) / 10_000.0
    comm = float(commission_per_order)
    cash = start_equity
    pos: Trade | None = None
    result = BacktestResult(strategy=strategy.name, symbol=symbol,
                            start_equity=start_equity, end_equity=start_equity)
    peak = start_equity
    session_bars: list[Bar] = []
    entries_today: dict[str, int] = {}
    ctx: EvalContext | None = None

    for bar in bars:
        if not session_bars or bar.day != session_bars[0].day:
            session_bars = []
            entries_today = {}
            times = cfg.session_times(bar.day)
            ctx = EvalContext(
                flat_by_minutes=times.flat_by,
                no_entry_after_minutes=times.entry_end if times.entries_allowed else 0,
            )
        session_bars.append(bar)

        # intrabar risk checks on an open position (stop first, conservative)
        if pos is not None:
            if bar.low <= pos.stop:
                _close(pos, bar, pos.stop * (1 - slip), "STOP_HIT", result, cash, comm)
                cash = result.end_equity
                pos = None
            elif bar.high >= pos.target:
                _close(pos, bar, pos.target * (1 - slip), "TARGET_HIT", result, cash, comm)
                cash = result.end_equity
                pos = None

        equity = cash if pos is None else cash + pos.qty * bar.close
        peak = max(peak, equity)
        result.equity_curve.append(round(equity, 2))

        state = PortfolioState(
            equity=equity, cash=cash, peak_equity=peak,
            positions={symbol: Position(symbol, pos.qty, pos.entry, bar.close)} if pos else {},
            quote_age_s=0.0,
            entries_today_by_symbol=dict(entries_today),
        )
        ctx.in_position = pos is not None
        ctx.bars_held = len(session_bars) - _index_of_entry(session_bars, pos) if pos else 0
        if pos:
            ctx.entry, ctx.stop, ctx.target = pos.entry, pos.stop, pos.target

        sig: Signal = strategy.evaluate(session_bars, ctx)

        if pos is not None and sig.action == "EXIT":
            _close(pos, bar, bar.close * (1 - slip), sig.reason, result, cash, comm)
            cash = result.end_equity
            pos = None
        elif pos is None and sig.action == "ENTER_LONG":
            if entries_today.get(symbol, 0) >= int(cfg.risk["session"]["max_entries_per_symbol_per_day"]):
                continue
            qty, detail = position_size(cfg, state, symbol=symbol,
                                        entry=bar.close, stop=sig.stop)
            if qty > 0:
                fill = bar.close * (1 + slip)
                cash -= qty * fill + comm
                entries_today[symbol] = entries_today.get(symbol, 0) + 1
                pos = Trade(symbol=symbol, entry_ts=bar.ts, entry=fill, qty=qty,
                            stop=sig.stop, target=sig.target, fees=comm)

        equity = cash if pos is None else cash + pos.qty * bar.close
        result.equity_curve[-1] = round(equity, 2)
        peak = max(peak, equity)

    if pos is not None:
        last = bars[-1]
        _close(pos, last, last.close * (1 - slip), "END_OF_DATA", result, cash, comm)
        cash = result.end_equity
        result.equity_curve[-1] = round(cash, 2)

    result.end_equity = round(cash, 2)
    return result


def run_mvp(cfg: Config, policy: dict, bars: Sequence[Bar], *, commission_per_order: float,
            symbol: str = "SPY", slippage_bps: float = 2.0,
            half_spread_bps: float = 0.0) -> BacktestResult:
    """Replay MVP signals/sizing on complete start-labeled sessions with hypothetical fills."""
    import math

    costs = (commission_per_order, slippage_bps, half_spread_bps)
    if not all(math.isfinite(v) and v >= 0 for v in costs) or slippage_bps + half_spread_bps >= 10000:
        raise ValueError("INVALID_REPLAY_COSTS")
    if commission_per_order > policy["risk"]["fee_reserve_per_order_usd"]:
        raise ValueError("COMMISSION_EXCEEDS_FEE_RESERVE")
    if symbol not in policy["strategy"]["symbols"] or symbol not in cfg.instruments["symbols"]:
        raise ValueError("SYMBOL_NOT_ELIGIBLE")
    sessions: dict[str, list[Bar]] = {}
    previous = None
    for bar in bars:
        ts = datetime.fromisoformat(bar.ts)
        if ts.tzinfo is None:
            raise ValueError("TIMEZONE_REQUIRED")
        if previous is not None and ts <= previous:
            raise ValueError("BARS_NOT_MONOTONIC")
        previous = ts
        local_bar = replace(bar, ts=ts.astimezone(ET).isoformat())
        sessions.setdefault(local_bar.day, []).append(local_bar)
    for day, session in sessions.items():
        closing = parse_hhmm(cfg.risk["session"].get("early_closes", {}).get(day, "16:00"))
        expected = (closing - 9 * 60 - 30) // 5
        if len(session) != expected:
            raise ValueError("INCOMPLETE_SESSION")
        end = datetime.fromisoformat(session[-1].ts) + timedelta(minutes=5)
        if len(completed_session(session, end)) != expected or end.hour * 60 + end.minute != closing:
            raise ValueError("INCOMPLETE_SESSION")

    cash = float(policy["strategy_budget_usd"])
    result = BacktestResult("orb_mvp", symbol, cash, cash)
    peak, losses = cash, 0
    slip = (slippage_bps + half_spread_bps) / 10000
    comm = float(commission_per_order)
    risk = policy["risk"]
    engine = RiskEngine(cfg)
    for day, session in sessions.items():
        pos = None
        opening_high = 0.0
        entries, orders = 0, 0
        day_start = cash
        times = cfg.session_times(day)
        flat_by = min(parse_hhmm(policy["strategy"]["flat_by_et"]), times.flat_by - 5)
        for i, bar in enumerate(session):
            now = datetime.fromisoformat(bar.ts) + timedelta(minutes=5)
            decision_bar = replace(bar, ts=now.isoformat())
            equity = cash if pos is None else cash + pos.qty * bar.close
            peak = max(peak, equity)
            if pos is not None:
                price, reason = bar.close, ""
                if bar.low <= pos.stop:
                    price, reason = min(bar.open, pos.stop), "STOP"
                elif bar.high >= pos.target:
                    price, reason = pos.target, "TARGET"
                elif day_start - equity >= risk["daily_loss_usd"]:
                    reason = "DAILY_LOSS_EXIT"
                elif peak - equity >= risk["drawdown_usd"]:
                    reason = "DRAWDOWN_EXIT"
                elif now.hour * 60 + now.minute >= flat_by:
                    reason = "SESSION_FLATTEN"
                elif bar.close < opening_high:
                    reason = "FAILED_BREAKOUT"
                if reason:
                    _close(pos, decision_bar, price * (1 - slip), reason, result, cash, comm)
                    cash = result.end_equity
                    losses = losses + 1 if pos.pnl < 0 else 0
                    orders += 1
                    pos = None
            elif (i >= int(policy["strategy"]["opening_bars"]) and times.entries_allowed
                  and times.entry_start <= now.hour * 60 + now.minute <= times.entry_end
                  and entries < risk["max_entries_per_symbol_per_day"]
                  and orders < risk["max_orders_per_day"] - 1
                  and day_start - cash < risk["daily_loss_usd"]
                  and peak - cash < risk["drawdown_usd"]):
                try:
                    proposal = build_proposal(session[:i + 1], policy, now, symbol)
                except ValueError as exc:
                    if str(exc) not in {"OUTSIDE_STRATEGY_WINDOW", "WARMUP", "ENTRY_WINDOW_CLOSED",
                                        "NO_BREAKOUT", "WEAK_VOLUME", "DEGENERATE_STOP"}:
                        raise
                else:
                    entry = round(bar.close * (1 + slip), 2)
                    stop, target = proposal["stop"], proposal["target"]
                    if (0 < stop < entry < target and (entry - stop) / entry <= .05
                            and entry <= round(proposal["entry"] * (1 + risk["entry_slippage_bps"] / 10000), 2)):
                        state = PortfolioState(equity=cash, cash=cash, peak_equity=peak,
                            day_start_equity=day_start, orders_today=orders, consecutive_losses=losses,
                            entries_today_by_symbol={symbol: entries}, quote_age_s=0., now_et=now)
                        qty = practice_position_size(policy, state, entry=entry, stop=stop)
                        intent = OrderIntent("paper_test", symbol, "BUY", qty, entry, strategy="orb")
                        if qty > 0 and engine.pre_trade(intent, state).ok:
                            cash -= qty * entry + comm
                            pos = Trade(symbol, now.isoformat(), entry, qty, stop, target, fees=comm)
                            opening_high = proposal["opening_high"]
                            entries += 1
                            orders += 1
            equity = cash if pos is None else cash + pos.qty * bar.close
            result.equity_curve.append(round(equity, 2))
            peak = max(peak, equity)
        if pos is not None:
            raise ValueError("REPLAY_POSITION_NOT_FLAT")
    result.end_equity = round(cash, 2)
    return result


def _close(trade: Trade, bar: Bar, price: float, reason: str, result: BacktestResult,
           cash: float, commission: float = 0.0) -> None:
    trade.exit_ts = bar.ts
    trade.exit = price
    trade.reason = reason
    trade.fees = round(trade.fees + commission, 2)
    trade.pnl = round((price - trade.entry) * trade.qty - trade.fees, 2)
    initial_risk = (trade.entry - trade.stop) * trade.qty
    trade.r_multiple = round(trade.pnl / initial_risk, 3) if initial_risk > 0 else 0.0
    result.trades.append(trade)
    # realize into the result equity used by the caller
    result.end_equity = round(cash + trade.qty * price - commission, 2)


def _index_of_entry(session_bars: list[Bar], pos: Trade | None) -> int:
    if pos is None:
        return 0
    for i, b in enumerate(session_bars):
        if b.ts == pos.entry_ts:
            return i
    return 0


def synthetic_session(day: str = "2026-11-16", *, breakout: bool = True,
                      n_bars: int = 78) -> list[Bar]:
    """Deterministic 5-minute tape for offline smoke tests (no market data needed)."""
    bars: list[Bar] = []
    price = 100.0
    for i in range(n_bars):
        minutes = 9 * 60 + 35 + i * 5
        hh, mm = divmod(minutes, 60)
        base_vol = 1_000_000.0
        drift = 0.0
        vol = base_vol
        if i < 3:                       # opening range: tight, average volume
            drift = 0.02 if i % 2 == 0 else -0.02
        elif breakout and i == 3:       # breakout bar: gap up, heavy volume
            drift, vol = 0.55, base_vol * 3
        elif breakout and i < 20:       # follow-through
            drift, vol = 0.09, base_vol * 1.6
        elif breakout:                  # fade
            drift, vol = -0.05, base_vol * 1.2
        o = price
        c = round(price + drift, 4)
        h = round(max(o, c) + 0.03, 4)
        low = round(min(o, c) - 0.03, 4)
        price = c
        bars.append(Bar(
            ts=f"{day}T{hh:02d}:{mm:02d}:00-05:00",
            open=o, high=h, low=low, close=c, volume=vol,
        ))
    return bars
