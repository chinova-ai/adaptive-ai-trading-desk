"""Shared value objects."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, time as dtime
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")


@dataclass(frozen=True)
class OrderIntent:
    account: str
    symbol: str
    side: str              # BUY | SELL
    qty: int
    limit_price: float
    order_type: str = "LIMIT"
    strategy: str = ""
    bar_ts: str = ""
    reason: str = ""

    def normalized(self) -> "OrderIntent":
        return OrderIntent(
            account=self.account, symbol=self.symbol.upper(), side=self.side.upper(),
            qty=int(self.qty), limit_price=float(self.limit_price),
            order_type=self.order_type.upper(), strategy=self.strategy,
            bar_ts=self.bar_ts, reason=self.reason,
        )

    @property
    def notional(self) -> float:
        return float(self.qty) * float(self.limit_price)


@dataclass
class Position:
    symbol: str
    qty: int
    avg_price: float
    market_price: float

    @property
    def market_value(self) -> float:
        return self.qty * self.market_price


@dataclass
class PortfolioState:
    equity: float
    cash: float
    positions: dict[str, Position] = field(default_factory=dict)
    day_start_equity: float = 0.0
    peak_equity: float = 0.0
    orders_today: int = 0
    consecutive_losses: int = 0
    quote_age_s: float = 0.0
    now_et: datetime | None = None
    entries_today_by_symbol: dict[str, int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.day_start_equity <= 0:
            self.day_start_equity = self.equity
        if self.peak_equity <= 0:
            self.peak_equity = max(self.equity, self.day_start_equity)
        if self.now_et is None:
            self.now_et = datetime.now(ET)

    @property
    def gross_exposure(self) -> float:
        return sum(abs(p.market_value) for p in self.positions.values())

    @property
    def net_exposure(self) -> float:
        return sum(p.market_value for p in self.positions.values())

    @property
    def minutes_et(self) -> int:
        return self.now_et.hour * 60 + self.now_et.minute

    @property
    def day_loss_pct(self) -> float:
        if self.day_start_equity <= 0:
            return 0.0
        return max(0.0, (self.day_start_equity - self.equity) / self.day_start_equity * 100)

    @property
    def drawdown_pct(self) -> float:
        if self.peak_equity <= 0:
            return 0.0
        return max(0.0, (self.peak_equity - self.equity) / self.peak_equity * 100)


@dataclass
class RiskDecision:
    ok: bool
    codes: list[str]
    max_qty: int = 0
    detail: dict = field(default_factory=dict)

    def explain(self) -> str:
        return "OK" if self.ok else "BLOCKED: " + ", ".join(self.codes)


def is_regular_session(now: datetime | None = None) -> bool:
    now = now or datetime.now(ET)
    if now.weekday() >= 5:
        return False
    return dtime(9, 30) <= now.timetz().replace(tzinfo=None) <= dtime(16, 0)
