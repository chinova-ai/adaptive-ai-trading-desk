"""Policy packs as data — every profile's rendered Guard must sit inside its pack.

`tests/test_tc_compliance.py` pins the frozen competition artifact. This suite is the
reusable half: it loads whatever pack a profile names, checks the Guard spec against it and
then checks the *rendered text* still carries those numbers — so a renderer that drops or
loosens a rail fails here even if the spec is correct.
"""
from __future__ import annotations

import json
import unittest
from pathlib import Path

from tea import profile as profile_mod
from tea.runspec import _usd

ROOT = Path(__file__).resolve().parents[1]
PROFILES = sorted((ROOT / "agents" / "reusable" / "profiles").glob("*.json"))


class EveryProfileRespectsItsPack(unittest.TestCase):
    def test_at_least_one_profile(self):
        self.assertTrue(PROFILES)

    def test_pack_is_a_ceiling_on_the_guard_spec(self):
        for path in PROFILES:
            with self.subTest(profile=path.name):
                p = profile_mod.load(path)
                g, pack = p["_resolved"]["guard"], p["_resolved"]["pack"]
                r = g["rails"]
                self.assertLessEqual(r["per_name_cap"]["absolute_usd"],
                                     pack["per_name_cap"]["absolute_usd"])
                self.assertLessEqual(r["per_name_cap"]["pct_of_initial"],
                                     pack["per_name_cap"]["pct_of_initial"])
                self.assertLessEqual(r["orders_per_day"], pack["orders_per_day_ceiling"])
                self.assertLessEqual(r["max_positions"], pack["max_positions_ceiling"])
                self.assertLessEqual(r["gross_cap_usd"],
                                     pack["gross_margin_ceiling_x_initial"] * pack["initial_assets_usd"])
                self.assertGreaterEqual(r["price_floor_usd"], pack["price_floor_usd"])
                self.assertLessEqual(p["valid_to"], pack["final_flat_by"])
                for u in g["universe"]:
                    self.assertLessEqual(u["tier_cap_usd"], pack["per_name_cap"]["absolute_usd"])
                for s in g["sleeves"]:
                    self.assertLessEqual(s["size"]["max_notional_usd"],
                                         pack["per_name_cap"]["absolute_usd"])
                    if s["size"].get("max_cost_usd"):
                        self.assertLessEqual(s["size"]["max_cost_usd"],
                                             pack["per_name_cap"]["absolute_usd"])

    def test_rendered_guard_carries_the_pack_numbers(self):
        for path in PROFILES:
            with self.subTest(profile=path.name):
                p = profile_mod.load(path)
                g, pack = p["_resolved"]["guard"], p["_resolved"]["pack"]
                text = profile_mod.build_artifacts(p)["guard.md"]
                cap = g["rails"]["per_name_cap"]
                self.assertIn(f"min({_usd(cap['absolute_usd'])}, {cap['pct_of_initial']:.2f} × net assets)", text)
                self.assertIn(f"| Orders per day | {g['rails']['orders_per_day']} |", text)
                self.assertIn(f"| Max positions | {g['rails']['max_positions']} |", text)
                self.assertIn(f"| Gross cap | {_usd(g['rails']['gross_cap_usd'])}", text)
                self.assertIn(f"| Price floor | {_usd(g['rails']['price_floor_usd'])} with a two-sided book |", text)
                self.assertIn("SIZE_REDUCED_BY_TC_CAP", text)
                for u in g["universe"]:
                    self.assertIn(f"| {u['symbol']} | {u['class']} | {_usd(u['tier_cap_usd'])} |", text)
                for s in g["sleeves"]:
                    self.assertIn(f"≤ {_usd(s['size']['max_notional_usd'])}", text)

    def test_no_loosened_sizing_strings_reach_a_render(self):
        for path in PROFILES:
            with self.subTest(profile=path.name):
                text = profile_mod.build_artifacts(profile_mod.load(path))["guard.md"]
                for banned in ("45,000", "45000", "min(45000", "buys <=45000"):
                    self.assertNotIn(banned, text)

    def test_pack_declares_where_the_run_ends_flat(self):
        for path in PROFILES:
            with self.subTest(profile=path.name):
                p = profile_mod.load(path)
                self.assertIn("final_flat_by", p["_resolved"]["pack"])
                self.assertLessEqual(p["valid_to"], p["_resolved"]["pack"]["final_flat_by"])

    def test_pack_source_is_recorded(self):
        for path in PROFILES:
            with self.subTest(profile=path.name):
                pack = json.loads((ROOT / profile_mod.load(path)["policy"]["pack"]).read_text())
                self.assertTrue(pack.get("source"), "a pack must say where its numbers come from")


if __name__ == "__main__":
    unittest.main()
