"""Strategy primitives. Pure functions over bars; no I/O, no clock, no randomness."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, Sequence


@dataclass(frozen=True)
class Bar:
    ts: str          # ISO-ish session timestamp, e.g. "2026-11-16T09:35:00-05:00"
    open: float
    high: float
    low: float
    close: float
    volume: float

    @property
    def minutes(self) -> int:
        """Minutes since ET midnight, parsed from ts HH:MM."""
        hh, mm = self.ts[11:16].split(":")
        return int(hh) * 60 + int(mm)

    @property
    def day(self) -> str:
        return self.ts[:10]


@dataclass
class EvalContext:
    in_position: bool = False
    entry: float = 0.0
    stop: float = 0.0
    target: float = 0.0
    bars_held: int = 0
    flat_by_minutes: int = 15 * 60 + 55
    no_entry_after_minutes: int = 15 * 60 + 30


@dataclass(frozen=True)
class Signal:
    action: str               # ENTER_LONG | EXIT | HOLD
    reason: str
    stop: float = 0.0
    target: float = 0.0
    detail: dict = field(default_factory=dict)


class Strategy(Protocol):
    name: str
    params: dict

    def evaluate(self, bars: Sequence[Bar], ctx: EvalContext) -> Signal: ...


# ---------------- indicators (stdlib) ----------------

def ema(values: Sequence[float], period: int) -> list[float]:
    if not values:
        return []
    k = 2.0 / (period + 1.0)
    out = [float(values[0])]
    for v in values[1:]:
        out.append(k * float(v) + (1 - k) * out[-1])
    return out


def session_vwap(bars: Sequence[Bar]) -> float:
    pv = sum(((b.high + b.low + b.close) / 3.0) * b.volume for b in bars)
    vol = sum(b.volume for b in bars)
    return pv / vol if vol > 0 else 0.0


def stdev(values: Sequence[float]) -> float:
    n = len(values)
    if n < 2:
        return 0.0
    mean = sum(values) / n
    return (sum((v - mean) ** 2 for v in values) / (n - 1)) ** 0.5


def true_range(bars: Sequence[Bar], period: int) -> float:
    window = bars[-period:] if len(bars) >= period else bars
    if not window:
        return 0.0
    trs = []
    for prev, cur in zip(window, window[1:]):
        trs.append(max(cur.high - cur.low, abs(cur.high - prev.close), abs(cur.low - prev.close)))
    if not trs:
        trs = [b.high - b.low for b in window]
    return sum(trs) / len(trs)


def _time_exit(bar: Bar, ctx: EvalContext) -> Signal | None:
    if bar.minutes >= ctx.flat_by_minutes:
        return Signal("EXIT", "TIME_FLAT_BY", detail={"minutes": bar.minutes})
    return None


def _long_exit(bar: Bar, ctx: EvalContext, *, extra: str | None = None,
               extra_reason: str = "") -> Signal | None:
    if ctx.in_position and ctx.stop > 0 and bar.close <= ctx.stop:
        return Signal("EXIT", "STOP_HIT", detail={"close": bar.close, "stop": ctx.stop})
    if ctx.in_position and ctx.target > 0 and bar.close >= ctx.target:
        return Signal("EXIT", "TARGET_HIT", detail={"close": bar.close, "target": ctx.target})
    if extra == "exit":
        return Signal("EXIT", extra_reason)
    timed = _time_exit(bar, ctx)
    return timed
