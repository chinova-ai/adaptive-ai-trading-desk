"""Opening Range Breakout (long only).

Hypothesis: liquid large-caps/ETFs that break the first 15-minute range on
above-average volume continue in the direction of the break for the remainder
of the session. Suited to a short competition window because it needs no
multi-day holding and exits intraday.

Rules (deterministic):
  ENTRY  close > ORH*(1+buffer), volume > vol_mult * mean(OR volume),
         and inside the entry window (09:35-15:30 ET).
  STOP   max(ORL, entry - 0.75*(ORH-ORL))  -> bounded risk per share.
  TARGET entry + r_mult * (entry - stop).
  EXIT   stop, target, close back below ORH (failed breakout), 15:55 ET.
"""
from __future__ import annotations

from typing import Sequence

from .base import Bar, EvalContext, Signal, true_range, _long_exit


class OpeningRangeBreakout:
    name = "orb"
    params = {
        "opening_bars": 3,        # 3 x 5min = 15min opening range
        "breakout_buffer_bps": 5.0,
        "volume_mult": 1.3,
        "stop_fraction_of_range": 0.75,
        "r_multiple": 2.0,
        "max_bars_held": 70,
    }

    def __init__(self, **overrides):
        self.params = {**self.params, **overrides}

    def evaluate(self, bars: Sequence[Bar], ctx: EvalContext) -> Signal:
        p = self.params
        n_open = int(p["opening_bars"])
        if len(bars) < n_open + 1:
            return Signal("HOLD", "WARMUP")

        bar = bars[-1]
        opening = bars[:n_open]
        orh = max(b.high for b in opening)
        orl = min(b.low for b in opening)
        or_vol = sum(b.volume for b in opening) / n_open
        rng = max(orh - orl, 1e-9)

        if ctx.in_position:
            exit_sig = _long_exit(bar, ctx)
            if exit_sig:
                return exit_sig
            if bar.close < orh:
                return Signal("EXIT", "FAILED_BREAKOUT")
            if ctx.bars_held >= int(p["max_bars_held"]):
                return Signal("EXIT", "MAX_BARS_HELD")
            return Signal("HOLD", "IN_POSITION")

        if bar.minutes >= ctx.no_entry_after_minutes:
            return Signal("HOLD", "ENTRY_WINDOW_CLOSED")
        if bar.day != opening[0].day:
            return Signal("HOLD", "NO_OVERNIGHT_CARRY")

        buffer = float(p["breakout_buffer_bps"]) / 10_000.0
        trigger = orh * (1 + buffer)
        if bar.close <= trigger:
            return Signal("HOLD", "NO_BREAKOUT", detail={"orh": orh, "close": bar.close})
        if bar.volume < float(p["volume_mult"]) * or_vol:
            return Signal("HOLD", "WEAK_VOLUME", detail={"vol": bar.volume, "need": or_vol * p["volume_mult"]})

        stop = max(orl, bar.close - float(p["stop_fraction_of_range"]) * rng)
        if stop >= bar.close:
            return Signal("HOLD", "DEGENERATE_STOP")
        target = bar.close + float(p["r_multiple"]) * (bar.close - stop)
        return Signal(
            "ENTER_LONG", "ORB_BREAKOUT",
            stop=round(stop, 4), target=round(target, 4),
            detail={"orh": round(orh, 4), "orl": round(orl, 4), "atr": round(true_range(bars, 14), 4)},
        )
