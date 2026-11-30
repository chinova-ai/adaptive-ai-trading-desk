"""Intraday VWAP mean reversion (long only).

Hypothesis: in range-bound sessions, liquid names stretch below session VWAP
by ~2 standard deviations and revert toward VWAP. Explicitly disabled on
trend days by requiring the close to turn up and the deviation to be shrinking.

  ENTRY  z = (close - vwap)/sigma_closes <= -z_entry,
         current bar bullish (close > open),
         close > previous close (turn confirmed).
  STOP   entry - stop_sigma * sigma_closes, capped at 3% of entry.
  TARGET session VWAP.
  EXIT   stop, target, z >= -0.25 (reverted), 15:55 ET.
"""
from __future__ import annotations

from typing import Sequence

from .base import Bar, EvalContext, Signal, session_vwap, stdev, true_range, _long_exit


class VWAPReversion:
    name = "vwap_reversion"
    params = {
        "z_entry": 2.0,
        "z_exit": -0.25,
        "stop_sigma": 1.0,
        "lookback": 12,
        "max_stop_pct": 0.03,
        "max_bars_held": 30,
        "stop_atr_frac": 0.0,   # 0 disables: widen the stop to a fraction of 5-min ATR
        "atr_period": 20,
        "min_rr": 0.0,          # 0 disables: require target distance >= min_rr * stop distance
    }

    def __init__(self, **overrides):
        self.params = {**self.params, **overrides}

    def evaluate(self, bars: Sequence[Bar], ctx: EvalContext) -> Signal:
        p = self.params
        lookback = int(p["lookback"])
        if len(bars) < lookback + 2:
            return Signal("HOLD", "WARMUP")

        bar = bars[-1]
        vwap = session_vwap(bars)
        if vwap <= 0:
            return Signal("HOLD", "NO_VWAP")
        closes = [b.close for b in bars[-lookback:]]
        sigma = stdev(closes)
        if sigma <= 0:
            return Signal("HOLD", "ZERO_SIGMA")
        z = (bar.close - vwap) / sigma

        if ctx.in_position:
            exit_sig = _long_exit(bar, ctx)
            if exit_sig:
                return exit_sig
            if z >= float(p["z_exit"]):
                return Signal("EXIT", "REVERTED_TO_VWAP", detail={"z": round(z, 3), "vwap": round(vwap, 4)})
            if ctx.bars_held >= int(p["max_bars_held"]):
                return Signal("EXIT", "MAX_BARS_HELD")
            return Signal("HOLD", "IN_POSITION")

        if bar.minutes >= ctx.no_entry_after_minutes:
            return Signal("HOLD", "ENTRY_WINDOW_CLOSED")
        if z > -float(p["z_entry"]):
            return Signal("HOLD", "NOT_STRETCHED", detail={"z": round(z, 3)})
        if bar.close <= bar.open or bar.close <= bars[-2].close:
            return Signal("HOLD", "NO_TURN", detail={"z": round(z, 3)})

        raw_stop = bar.close - float(p["stop_sigma"]) * sigma
        floor_stop = bar.close * (1 - float(p["max_stop_pct"]))
        stop = max(raw_stop, floor_stop)
        atr_frac = float(p["stop_atr_frac"])
        atr = true_range(bars, int(p["atr_period"])) if atr_frac > 0 else 0.0
        if atr > 0:
            stop = max(min(stop, bar.close - atr_frac * atr), floor_stop)
        risk = bar.close - stop
        reward = vwap - bar.close
        if float(p["min_rr"]) > 0 and risk > 0 and reward < float(p["min_rr"]) * risk:
            return Signal("HOLD", "R_R_TOO_LOW",
                          detail={"z": round(z, 3), "risk": round(risk, 4),
                                  "reward": round(reward, 4), "atr": round(atr, 4)})
        return Signal(
            "ENTER_LONG", "VWAP_STRETCH_REVERSION",
            stop=round(stop, 4), target=round(vwap, 4),
            detail={"z": round(z, 3), "vwap": round(vwap, 4), "sigma": round(sigma, 4),
                    "atr": round(atr, 4)},
        )
