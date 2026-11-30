"""Research cost assumptions; zero commission does not establish broker fee policy."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PATH = ROOT / "config" / "costs.json"


@dataclass(frozen=True)
class Costs:
    commission_per_order_usd: float = 0.0
    half_spread_bps: float = 0.0


@dataclass(frozen=True)
class CostTable:
    default: Costs
    symbols: dict[str, Costs]

    def for_symbol(self, symbol: str) -> Costs:
        return self.symbols.get(symbol.upper(), self.default)


def load_costs(path: Path | str | None = None) -> CostTable:
    p = Path(path) if path else DEFAULT_PATH
    if not p.exists():
        return CostTable(Costs(), {})
    data = json.loads(p.read_text(encoding="utf-8"))
    if data.get("version") != 1:
        raise ValueError(f"{p}: costs version must be 1")
    default = Costs(float(data.get("default", {}).get("commission_per_order_usd", 0.0)),
                    float(data.get("default", {}).get("half_spread_bps", 0.0)))
    symbols = {}
    for sym, meta in data.get("symbols", {}).items():
        symbols[sym.upper()] = Costs(
            float(meta.get("commission_per_order_usd", default.commission_per_order_usd)),
            float(meta.get("half_spread_bps", default.half_spread_bps)))
    return CostTable(default, symbols)
