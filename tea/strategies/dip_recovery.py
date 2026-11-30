"""Multi-session dip recovery (long only, SPY).

Hypothesis: when a broad index ETF is stretched below its 50-session mean while
its 20-session return is at least 5% negative, the following week has positive
expectancy for a long position held through the reversion to the 20-session mean.

Evidence (daily bars 2020-12-28..2026-11-17, SPY; reproduce with `python3 -m
tea.v4_study`): 31 qualifying entries, 67.7% winners, +1.01% mean per trade after
fees, 7.3% max compounded drawdown. Conditional 5-session forward return after a
dip: n=120, 65.8% up.

Rules:
  STATE  20-session return <= dip_return_pct AND close < SMA(50).
  ENTRY  any completed intraday bar inside the entry window (the host buys at
         the ask); the signal itself is formed on the previous daily close.
  STOP   5% below entry (tested; no-stop and ATR stop variants were not better).
  TARGET SMA(20) of daily closes.
  EXIT   stop, target, 5 held sessions, or a scheduled pre-close flatten date.

Pure functions only: no I/O, no clock, no randomness.
"""
from __future__ import annotations

import math
from typing import Sequence


def sma(values: Sequence[float], period: int) -> float:
    if period <= 0 or len(values) < period:
        raise ValueError("DAILY_HISTORY_INCOMPLETE")
    return sum(values[-period:]) / period


def dip_state(closes: Sequence[float], *, lookback: int, threshold_pct: float,
              sma_period: int) -> tuple[bool, dict]:
    if lookback <= 0 or len(closes) <= lookback:
        raise ValueError("DAILY_HISTORY_INCOMPLETE")
    ret_pct = (closes[-1] / closes[-1 - lookback] - 1) * 100
    mean = sma(closes, sma_period)
    detail = {"return_lookback_pct": round(ret_pct, 2), "close": closes[-1],
              "sma": round(mean, 2), "lookback": lookback}
    return bool(ret_pct <= threshold_pct and closes[-1] < mean), detail


def floor_stop(entry: float, stop_pct: float) -> float:
    """Stop rounded toward the entry side so the distance never exceeds stop_pct."""
    if entry <= 0 or not 0 < stop_pct < 1:
        raise ValueError("INVALID_STOP_INPUT")
    return round(math.floor(round(entry * (1 - stop_pct) * 100, 6)) / 100, 2)
