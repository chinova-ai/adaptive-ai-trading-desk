"""Competition T&C compliance tests — the deploy-time rail that decision 0048's lesson demanded.

Every value here is frozen from the binding competition terms (docs/11-handbook-analysis.md
§9, recorded 2026-11-20) and decision 0048. The 2026-11-23 QQQ rejection (-5) happened
because the 40%-of-initial-assets per-name cap was never mechanically checked against the
shipped prompt: decision 0044's $45k sizing exceeded the $40,000 rail for a full session.

These tests validate the exact artifact that ships (agents/prompts/portfolio_guard_p0.txt)
and the local policy (config/competition_v4.json). Any future sizing change must pass them
BEFORE deployment; a failure is a finding, not a diff to patch around.
"""

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
P0 = (ROOT / "agents" / "prompts" / "portfolio_guard_p0.txt").read_text()
V4 = json.loads((ROOT / "config" / "competition_v4.json").read_text())

# Frozen from the T&C (docs/11-handbook-analysis.md §9) + decision 0048.
INITIAL_ASSETS_USD = 100_000
PER_NAME_CAP_USD = 40_000            # 40% of *initial* account assets, per stock/ETF name
PRICE_FLOOR_USD = 1.00               # tradable price floor
MARKET_CAP_FLOOR_USD = 500_000_000   # tradable mcap floor; satisfied via the §4-universe-only restriction
ORDERS_PER_DAY_CEILING = 200         # T&C ceiling; ours: 20
MAX_POSITIONS_CEILING = 100          # T&C ceiling; ours: 4
GROSS_MARGIN_CEILING_USD = 2 * INITIAL_ASSETS_USD  # 50% long margin => max 200% exposure
OPTIONS_EXCLUDED_FROM_CAP = True     # options are not counted in the 40% cap; 0049 caps the put reservation at $40k anyway

# The only "45,000"/"45000" string legal in the shipped prompt: the historical 0044
# intro sentence. Decision 0049 (2026-11-24, human-approved) moved the options-sleeve
# put reservation from $45,000 to $40,000 for consistency with the per-name cap even
# though options are exempt from the T&C 40% clause.
_ALLOWED_45K_CONTEXTS = (
    "per-trade notional to $45,000 with matching position and tier caps",
    "live $45,000 rail",
)


class TcComplianceTests(unittest.TestCase):
    def test_tc_constants_frozen_from_source(self):
        self.assertEqual(PER_NAME_CAP_USD, round(0.40 * INITIAL_ASSETS_USD))
        self.assertEqual(ORDERS_PER_DAY_CEILING, 200)
        self.assertEqual(MAX_POSITIONS_CEILING, 100)

    def test_no_stock_etf_sizing_exceeds_per_name_cap(self):
        for pattern in ("45,000", "45000"):
            for m in re.finditer(pattern, P0):
                window = P0[max(0, m.start() - 45): m.end() + 45]
                self.assertTrue(
                    any(ctx in window for ctx in _ALLOWED_45K_CONTEXTS),
                    f"unauthorized sizing string '{pattern}' in p0 at offset {m.start()}: ...{window}...",
                )
        self.assertNotIn("| 45,000 |", P0)
        self.assertNotIn("min(45000", P0)
        self.assertNotIn("min(27000", P0)
        self.assertNotIn("buys <=45000", P0)

    def test_prompt_encodes_the_tc_per_name_rail(self):
        self.assertIn("| T&C per-name cap (0048) |", P0)
        self.assertIn("40% of initial account assets", P0)
        self.assertIn("no new buying in a symbol already above it", P0)
        self.assertEqual(P0.count("min(40000"), 4)   # intro, §4 T&C row, §5 Size, §5g call-sleeve cost
        self.assertIn("cost <= min(40000, 0.95 * verified cash)", P0)  # §5g 0057 sleeve cap
        self.assertEqual(P0.count("SIZE_REDUCED_BY_TC_CAP"), 3)
        self.assertEqual(P0.count("≤ $40,000"), 3)    # per-trade row, position-cap row, put reservation (0049)
        self.assertEqual(P0.count("| 40,000 |"), 10)  # universe rows
        self.assertIn("min(24000", P0)                # CAUTION cap at 60% of $40k
        self.assertIn("buys <=40000 (event <=10000)", P0)
        self.assertIn("min(30000, 120000 - committed_exposure)", P0)  # cap sleeve <= cap
        self.assertIn("min(10000, 120000 - committed_exposure)", P0)  # event sleeve <= cap

    def test_put_reservation_capped_at_40k_0049(self):
        self.assertIn("reservation 20% of strike × 100 ≤ $40,000", P0)
        self.assertIn("`put_reservation <= 40000`", P0)
        self.assertNotIn("45000", P0)
        self.assertEqual(P0.count("$45,000"), 2)  # 0044 history sentence + 0049 intro sentence, both historical mentions

    def test_floors_and_ceilings_within_tc(self):
        self.assertIn("| Price floor | $1.00", P0)
        self.assertIn("20 executions", P0)
        self.assertLessEqual(20, ORDERS_PER_DAY_CEILING)
        self.assertIn("at most 4 committed positions", P0)
        self.assertLessEqual(4, MAX_POSITIONS_CEILING)
        self.assertIn("≤ $120,000", P0)
        self.assertLessEqual(V4["risk"]["max_gross_usd"], GROSS_MARGIN_CEILING_USD)

    def test_event_sleeve_universe_restriction_satisfies_mcap_floor(self):
        # The $500M mcap floor is met by restricting the event sleeve to the §4 universe;
        # if that restriction is ever removed, a per-ticker mcap check must be added.
        self.assertIn("ordinary shares in the §4 universe only", P0)
        self.assertLessEqual(V4["event_sleeve"]["max_notional_usd"], PER_NAME_CAP_USD)

    def test_local_v4_policy_within_tc(self):
        risk = V4["risk"]
        self.assertEqual(V4["strategy_budget_usd"], INITIAL_ASSETS_USD)
        self.assertLessEqual(risk["per_trade_usd"], PER_NAME_CAP_USD)
        self.assertLessEqual(risk["max_position_usd"], PER_NAME_CAP_USD)
        self.assertLessEqual(risk["max_gross_usd"], GROSS_MARGIN_CEILING_USD)
        self.assertLessEqual(risk["max_positions"], MAX_POSITIONS_CEILING)
        self.assertLessEqual(risk["max_orders_per_day"], ORDERS_PER_DAY_CEILING)
        self.assertLessEqual(V4["event_sleeve"]["max_notional_usd"], PER_NAME_CAP_USD)


if __name__ == "__main__":
    unittest.main()
