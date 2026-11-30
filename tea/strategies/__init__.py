from .base import Bar, EvalContext, Signal, Strategy
from .momentum_pullback import MomentumPullback
from .orb import OpeningRangeBreakout
from .vwap_reversion import VWAPReversion

REGISTRY = {
    OpeningRangeBreakout.name: OpeningRangeBreakout,
    VWAPReversion.name: VWAPReversion,
    MomentumPullback.name: MomentumPullback,
}


def build(name: str, **overrides) -> Strategy:
    if name not in REGISTRY:
        raise KeyError(f"unknown strategy {name!r}; known: {sorted(REGISTRY)}")
    return REGISTRY[name](**overrides)


__all__ = ["Bar", "EvalContext", "Signal", "Strategy", "REGISTRY", "build",
           "OpeningRangeBreakout", "VWAPReversion", "MomentumPullback"]
