"""Momentum pullback continuation (long only).

Hypothesis: on trend days, the first pullback to a rising fast EMA that closes
back above it resumes the trend. Lower trade count than ORB, better entry price.

  ENTRY  ema_fast > ema_slow (uptrend), close > ema_slow,
         recent low touched ema_fast, current close back above ema_fast,
         previous close was below ema_fast (fresh reclaim).
  STOP   min(low of last 3 bars) - 0.25 * ATR(14), max 4% risk.
  TARGET entry + 2R.
  EXIT   stop, target, trend flip (ema_fast < ema_slow), 15:55 ET.
"""
from __future__ import annotations

from typing import Sequence

from .base import Bar, EvalContext, Signal, ema, true_range, _long_exit


class MomentumPullback:
    name = "momentum_pullback"
    params = {
        "ema_fast": 9,
        "ema_slow": 21,
        "pullback_tol_bps": 15.0,
        "atr_period": 14,
        "atr_stop_mult": 0.25,
        "r_multiple": 2.0,
        "max_stop_pct": 0.04,
        "max_bars_held": 40,
    }

    def __init__(self, **overrides):
        self.params = {**self.params, **overrides}

    def evaluate(self, bars: Sequence[Bar], ctx: EvalContext) -> Signal:
        p = self.params
        slow_n = int(p["ema_slow"])
        if len(bars) < slow_n + 2:
            return Signal("HOLD", "WARMUP")

        closes = [b.close for b in bars]
        fast = ema(closes, int(p["ema_fast"]))
        slow = ema(closes, slow_n)
        bar, prev = bars[-1], bars[-2]

        if ctx.in_position:
            exit_sig = _long_exit(bar, ctx)
            if exit_sig:
                return exit_sig
            if fast[-1] < slow[-1]:
                return Signal("EXIT", "TREND_FLIP")
            if ctx.bars_held >= int(p["max_bars_held"]):
                return Signal("EXIT", "MAX_BARS_HELD")
            return Signal("HOLD", "IN_POSITION")

        if bar.minutes >= ctx.no_entry_after_minutes:
            return Signal("HOLD", "ENTRY_WINDOW_CLOSED")

        uptrend = fast[-1] > slow[-1] and bar.close > slow[-1]
        if not uptrend:
            return Signal("HOLD", "NO_UPTREND")

        tol = float(p["pullback_tol_bps"]) / 10_000.0
        touched = min(b.low for b in bars[-3:]) <= fast[-1] * (1 + tol)
        reclaimed = prev.close <= fast[-2] and bar.close > fast[-1] and bar.close > bar.open
        if not (touched and reclaimed):
            return Signal("HOLD", "NO_PULLBACK_RECLAIM", detail={"ema_fast": round(fast[-1], 4)})

        atr = true_range(bars, int(p["atr_period"]))
        swing_low = min(b.low for b in bars[-3:])
        stop = swing_low - float(p["atr_stop_mult"]) * atr
        stop = max(stop, bar.close * (1 - float(p["max_stop_pct"])))
        if stop >= bar.close:
            return Signal("HOLD", "DEGENERATE_STOP")
        target = bar.close + float(p["r_multiple"]) * (bar.close - stop)
        return Signal(
            "ENTER_LONG", "MOMENTUM_PULLBACK_RECLAIM",
            stop=round(stop, 4), target=round(target, 4),
            detail={"ema_fast": round(fast[-1], 4), "ema_slow": round(slow[-1], 4), "atr": round(atr, 4)},
        )
