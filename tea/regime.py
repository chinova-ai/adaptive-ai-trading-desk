"""Opening-range regime classification for the desktop-local fallback runner.

Three regimes by the opening-range width relative to prior-day ATR:
  TREND      : or_width / atr >= wide (default 0.50)
  RANGE      : or_width / atr <= narrow (default 0.35)
  AMBIGUOUS : between the bands, or degenerate inputs

The SPY 4-state classifier (S1_UP/S2_DOWN/S3_CHOP/S4_CRASH) lives in
tea/regime_spy.py; it feeds the research backtests, not the runner.
"""
from __future__ import annotations

TREND = "TREND"
RANGE = "RANGE"
AMBIGUOUS = "AMBIGUOUS"

_STRATEGIES: dict[str, tuple[str, ...]] = {
    TREND: ("orb",),
    RANGE: ("vwap_reversion",),
}


def opening_range(day_bars, n: int) -> tuple[float, float]:
    bars = day_bars[:n]
    return max(b.high for b in bars), min(b.low for b in bars)


def classify(or_width: float, atr: float, *, wide: float = 0.5, narrow: float = 0.35) -> str:
    if wide < narrow or or_width <= 0 or atr <= 0:
        return AMBIGUOUS
    ratio = or_width / atr
    if ratio >= wide:
        return TREND
    if ratio <= narrow:
        return RANGE
    return AMBIGUOUS


def active_strategies(regime: str) -> tuple[str, ...]:
    return _STRATEGIES.get(regime, ())
