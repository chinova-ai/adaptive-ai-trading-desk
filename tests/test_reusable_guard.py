"""Reusability rails for the Portfolio Guard.

The competition artifact (`agents/prompts/portfolio_guard_p0.txt`) is an *instance*: every
session date, sleeve window, floor and decision number lives in its prose. This suite proves
the split works — the reusable core carries no instance data, the run spec carries all of it,
the renderer joins them into a byte-identical deploy artifact, and that artifact reproduces
the numbers the shipped prompt actually enforces.

If a date, a decision number or a broker tool name ever appears in `guard_core.md`, the split
has failed and a new run is again a 1,187-line rewrite. That is the finding these tests exist
to catch.
"""

from __future__ import annotations

import contextlib
import io
import json
import re
import unittest
from datetime import date, datetime
from pathlib import Path

from tea import runspec

ROOT = Path(__file__).resolve().parents[1]
REUSABLE = ROOT / "agents" / "reusable"
CORE = runspec.CORE.read_text()
SHIPPED = (ROOT / "agents" / "prompts" / "portfolio_guard_p0.txt").read_text()
# runs/ also holds research specs, which have no sleeves; a Guard spec is the file with them.
SPEC_PATHS = sorted(p for p in (REUSABLE / "runs").glob("*.json")
                    if "sleeves" in json.loads(p.read_text()))


class CoreCarriesNoInstanceData(unittest.TestCase):
    def test_no_calendar_date(self):
        hits = sorted(set(re.findall(r"20\d{2}-\d{2}-\d{2}", CORE)))
        self.assertEqual(hits, [], f"core must not name a session date; found {hits}")

    def test_no_decision_number(self):
        hits = sorted(set(re.findall(r"\bdecision\s+0\d{3}\b", CORE)))
        self.assertEqual(hits, [], f"core must not cite a decision; found {hits}")

    def test_no_bare_ticker(self):
        hits = sorted(set(re.findall(r"\b(?:SPY|QQQ|IWM|AAPL|MSFT|AMZN|GOOGL|META|NVDA|TSLA)\b", CORE)))
        self.assertEqual(hits, [], f"core must not embed the universe; found {hits}")

    def test_no_broker_tool_name(self):
        """The tool binding lives in the run spec, so swapping brokerage touches no core text."""
        hits = sorted(set(re.findall(r"\b(?:quote_[a-z_]+|sim_trade_[a-z_]+|news_search)\b", CORE)))
        self.assertEqual(hits, [], f"core must not name a broker tool; found {hits}")

    def test_has_the_reusable_sections(self):
        for heading in (
            "## 1. Role and authority",
            "## 2. Enabled tools and the no-substitution rule",
            "## 3. Cycle order",
            "## 4. Pre-trade gate order",
            "## 5. Protection states",
            "## 6. Sleeves are data, not prose",
            "## 7. Report contract",
            "## 8. Abort and escalation",
            "## 9. Deploy discipline",
        ):
            self.assertIn(heading, CORE)

    def test_has_exactly_one_binding_marker(self):
        self.assertEqual(CORE.count(runspec.MARKER), 1)


class RunSpecsAreValid(unittest.TestCase):
    def test_at_least_one_spec(self):
        self.assertTrue(SPEC_PATHS, "no run specs found in agents/reusable/runs/")

    def test_every_spec_loads_and_validates(self):
        for path in SPEC_PATHS:
            with self.subTest(spec=path.name):
                runspec.load(path)

    def test_invalid_specs_are_rejected(self):
        """The validator must refuse, not merely accept. A silent pass here is the whole risk."""
        base = json.loads(SPEC_PATHS[0].read_text())

        bad_cases = {
            "missing rails": lambda s: s.pop("rails"),
            "unknown key": lambda s: s.__setitem__("typo_rail", 1),
            "option holds into expiry": lambda s: s["sleeves"].__getitem__(0)["hard_close"]
                                                  .__setitem__("never_hold_into_expiry", False),
            "option without a contract rule": lambda s: s["sleeves"].__getitem__(0)
                                                        .__setitem__("asset", "option"),
        }
        for name, mutate in bad_cases.items():
            spec = json.loads(json.dumps(base))
            mutate(spec)
            if name in ("option holds into expiry", "option without a contract rule"):
                # Make sleeve 0 an option sleeve so the rule is the one under test.
                spec["sleeves"][0]["asset"] = "option"
                spec["sleeves"][0]["expiry_rule"] = "same session"
                spec["sleeves"][0]["archetype"] = "long_option"
            with self.subTest(case=name):
                with self.assertRaises(runspec.SpecError):
                    runspec.validate(spec, json.loads(runspec.SCHEMA.read_text()))
                    runspec._check_run_invariants(spec)

    def test_every_sleeve_window_sits_inside_the_run(self):
        for path in SPEC_PATHS:
            spec = runspec.load(path)
            run_from = date.fromisoformat(spec["valid_from"][:10])
            run_to = date.fromisoformat(spec["valid_to"][:10])
            for sleeve in spec["sleeves"]:
                with self.subTest(spec=path.name, sleeve=sleeve["id"]):
                    start = date.fromisoformat(sleeve["window"]["from"])
                    end = date.fromisoformat(sleeve["window"]["to"])
                    self.assertLessEqual(start, end)
                    self.assertGreaterEqual(start, run_from)
                    self.assertLessEqual(end, run_to)

    def test_no_sleeve_can_enter_today(self):
        """This instance is spent: every entry window closed before the 2026-11-28 hand-off."""
        horizon = date(2026, 11, 28)
        for path in SPEC_PATHS:
            for sleeve in runspec.load(path)["sleeves"]:
                with self.subTest(spec=path.name, sleeve=sleeve["id"]):
                    self.assertLess(date.fromisoformat(sleeve["window"]["to"]), horizon)

    def test_every_stop_has_exactly_one_trigger(self):
        for path in SPEC_PATHS:
            for sleeve in runspec.load(path)["sleeves"]:
                with self.subTest(spec=path.name, sleeve=sleeve["id"]):
                    kinds = [k for k in ("multiple_of_entry", "pct_below_entry") if k in sleeve["stop"]]
                    self.assertEqual(len(kinds), 1, f"stop must name one trigger, got {kinds}")


class RenderIsDeterministic(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec = runspec.load(SPEC_PATHS[0])
        cls.text = runspec.render_prompt(CORE, cls.spec)

    def test_same_inputs_same_bytes(self):
        again = runspec.render_prompt(CORE, runspec.load(SPEC_PATHS[0]))
        self.assertEqual(self.text, again)
        self.assertEqual(runspec.sha256(self.text), runspec.sha256(again))

    def test_marker_is_consumed(self):
        self.assertNotIn(runspec.MARKER, self.text)
        self.assertIn("## 0. Run specification", self.text)

    def test_no_unrendered_or_empty_values(self):
        self.assertNotIn("None", self.text)
        self.assertNotIn("{{", self.text)

    def test_every_sleeve_appears_once(self):
        for sleeve in self.spec["sleeves"]:
            with self.subTest(sleeve=sleeve["id"]):
                self.assertEqual(self.text.count(f"**`{sleeve['id']}`**"), 1)

    def test_a_stock_sleeve_is_never_told_to_flatten_at_the_cancel_time(self):
        """`hard_close` on a stock sleeve means 'cancel the unfilled entry', not 'exit'."""
        dip_block = self.text.split("**`dip`**")[1].split("**`")[0]
        self.assertIn("Entry cancel: 15:50 ET", dip_block)
        self.assertNotIn("Hard close: 15:50 ET", dip_block)

    def test_option_sleeves_are_told_never_to_hold_into_expiry(self):
        for sleeve in self.spec["sleeves"]:
            if sleeve["asset"] != "option":
                continue
            with self.subTest(sleeve=sleeve["id"]):
                block = self.text.split(f"**`{sleeve['id']}`**")[1].split("**`")[0]
                self.assertIn("never hold into expiry", block)

    def test_render_is_far_smaller_than_the_hand_written_instance(self):
        # Not a quality claim on its own — evidence that the instance was prose bloat, not logic.
        self.assertLess(len(self.text.splitlines()), len(SHIPPED.splitlines()) // 2)


class RenderReproducesTheShippedPolicy(unittest.TestCase):
    """The rendered artifact must carry the numbers the deployed prompt actually enforces."""

    @classmethod
    def setUpClass(cls):
        cls.spec = runspec.load(REUSABLE / "runs" / "competition-2026-11-18.json")
        cls.text = runspec.render_prompt(CORE, cls.spec)

    def assert_both(self, rendered, needle=None):
        needle = needle or rendered
        self.assertIn(rendered, self.text)
        self.assertIn(needle, SHIPPED)

    def test_per_name_cap(self):
        cap = self.spec["rails"]["per_name_cap"]
        self.assertEqual(cap["absolute_usd"], 40000)
        self.assertEqual(cap["pct_of_initial"], 0.40)
        self.assert_both("min($40,000, 0.40 × net assets)", "min(40000, 0.40 × net_assets)")

    def test_loss_rails(self):
        self.assert_both("$2,500 below prior verified close", "$2,500")
        self.assert_both("$96,000")
        self.assert_both("$94,000")

    def test_order_and_exposure_caps(self):
        self.assert_both("170 shares")
        self.assert_both("$120,000")

    def test_final_session_call(self):
        sleeve = next(s for s in self.spec["sleeves"] if s["id"] == "final_session_call")
        self.assertEqual(sleeve["stop"]["multiple_of_entry"], 0.45)
        self.assert_both("0.995", "0.995× session_open")
        self.assertIn("0.985", self.text)
        self.assertIn("0.985×", SHIPPED)
        self.assertIn("0.988", self.text)
        self.assertIn("session_open", self.text)
        self.assertIn("0.988 * session_open", SHIPPED)
        self.assert_both("0.45× entry premium")

    def test_final_session_floor_override(self):
        override = self.spec["rails"]["floor_override"]
        self.assertEqual(override["retained_floor_usd"], 58000)
        self.assertEqual(override["hard_halt_usd"], 56000)
        self.assert_both("$58,000")
        self.assert_both("$56,000")

    def test_every_shipped_decision_appears_in_the_render(self):
        covered = {s["decision"] for s in self.spec["sleeves"]}
        covered |= set(self.spec["authority"]["decisions"])
        for decision in ("0042", "0045", "0053", "0056", "0057", "0058"):
            with self.subTest(decision=decision):
                self.assertIn(decision, covered)
                self.assertIn(decision, self.text)

    def test_floor_override_buffer_exceeds_the_sleeve_max_loss(self):
        """Machine-visible version of the honest caveat: the 11-27 floors are anomaly rails.

        Starting from $100,000, the retained floor is hit at a -$42,000 drawdown while the
        sleeve's maximum loss is $40,000 of premium — so the floor cannot fire from that
        position alone. It is a last-resort anomaly trip, not protection for the trade.
        """
        sleeve = next(s for s in self.spec["sleeves"] if s["id"] == "final_session_call")
        buffer_usd = self.spec["capital_usd"] - self.spec["rails"]["floor_override"]["retained_floor_usd"]
        self.assertGreaterEqual(buffer_usd, sleeve["max_loss_usd"])

    def test_daily_halt_exemptions_are_the_two_that_shipped(self):
        exempt = sorted(
            s["id"] for s in self.spec["sleeves"]
            if any(e["rail"] == "daily_loss_halt" for e in s.get("exemptions", []))
        )
        self.assertEqual(exempt, ["afternoon_goal", "final_session_call"])
        for sleeve_id in exempt:
            block = self.text.split(f"**`{sleeve_id}`**")[1].split("**`")[0]
            self.assertIn("Exempt from `daily_loss_halt`", block)

    def test_rendered_artifact_passes_the_competition_tc_cap_check(self):
        """The render, not just the frozen instance, must carry the 0048 T&C rail."""
        cap = self.spec["rails"]["per_name_cap"]
        self.assertLessEqual(cap["absolute_usd"], 40000)
        self.assertLessEqual(cap["pct_of_initial"], 0.40)
        self.assertIn("min($40,000, 0.40 × net assets)", self.text)
        self.assertNotIn("45,000", self.text)
        self.assertNotIn("45000", self.text)


class RenderCarriesEveryRule(unittest.TestCase):
    """Rule coverage: the render must state each procedure the hand-written instance enforced.

    The instance is frozen, so this is a coverage check, not a byte diff: every rule family
    that lived in its prose must appear in the rendered artifact, with its numbers coming
    from the spec rather than from the core.
    """

    @classmethod
    def setUpClass(cls):
        cls.spec = runspec.load(REUSABLE / "runs" / "competition-2026-11-18.json")
        cls.text = runspec.render_prompt(CORE, cls.spec)
        cls.core = CORE

    def test_five_protection_states(self):
        for state in ("EXECUTION_BLOCKED", "HARD_LOSS_EXIT", "LOSS_EXIT",
                      "ENTRY_BLOCKED", "NORMAL"):
            with self.subTest(state=state):
                self.assertIn(state, self.text)

    def test_baseline_and_commitment_arithmetic(self):
        for needle in ("E_prev_close = cash_now", "net_cash_flow_today",
                       "qty_at_prior_close", "committed_exposure", "committed_slots",
                       "reserved_buy_notional"):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.text)

    def test_calculation_containment(self):
        for needle in ("CALCULATION_UNVERIFIED", "PROTECTIVE_CALCULATION_BLOCKED",
                       "never a substitute estimate"):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.text)

    def test_entry_procedure_is_complete(self):
        for needle in ("truncated mid-series", "rank_tie_epsilon_pct", "verdict_gate",
                       "caution_size_factor", "earnings_window_days", "TOKEN_UNVERIFIED",
                       "bounded read-only reconciliation", "authority.retry"):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.text)

    def test_exit_procedure_is_complete(self):
        for needle in ("Cancel then replace", "PROTECTIVE_EXIT_BLOCKED_QUOTE",
                       "EXIT_DEADLINE_MISSED", "FLAT_CONFIRMED", "no stacked sell",
                       "hold_cap_sessions"):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.text)

    def test_freshness_spread_fee_deadline_numbers_come_from_the_spec(self):
        r = self.spec["rails"]
        self.assertIn(f"≤ {r['max_quote_age_seconds']} s", self.text)
        self.assertIn(f"≤ {r['snapshot_age_seconds']} s", self.text)
        self.assertIn(f"≤ {r['decision_input_max_age_seconds']} s", self.text)
        self.assertIn(f"{r['spread_bps_max']} bps", self.text)
        self.assertIn(r["submit_deadline_et"], self.text)
        self.assertIn(f"≤ {r['max_open_orders']} working orders", self.text)
        self.assertIn(f"±{r['baseline_tolerance_pct'] * 100:.0f}%", self.text)
        self.assertIn(f"${r['fees']['per_order_usd']:.2f}/order", self.text)
        self.assertIn(f"${r['fees']['per_share_usd']:.6f}/share", self.text)

    def test_screener_parameters_come_from_the_spec(self):
        sc = self.spec["strategy"]["screener"]
        self.assertIn(f"{sc['kline']['bars']} bars", self.text)
        self.assertIn(f"≥ {sc['min_completed_closes']} completed closes", self.text)
        self.assertIn(f"ret{sc['ret_lookback']}", self.text)
        self.assertIn(f"SMA{sc['sma_slow']}", self.text)
        self.assertIn(f"{sc['thresholds']['ETF'] * 100:.1f}%", self.text)
        self.assertIn(f"{sc['thresholds']['EQUITY'] * 100:.1f}%", self.text)

    def test_every_option_sleeve_states_its_code_and_checks(self):
        for sleeve in self.spec["sleeves"]:
            if sleeve["asset"] != "option":
                continue
            with self.subTest(sleeve=sleeve["id"]):
                block = self.text.split(f"**`{sleeve['id']}`**")[1].split("**`")[0]
                self.assertIn(sleeve["contract"]["code_prefix"], block)
                self.assertIn("Contract checks", block)
                self.assertIn("Reason codes", block)

    def test_stock_sleeves_name_their_archetype_and_codes(self):
        for sleeve in self.spec["sleeves"]:
            if sleeve["asset"] == "option":
                continue
            with self.subTest(sleeve=sleeve["id"]):
                block = self.text.split(f"**`{sleeve['id']}`**")[1].split("**`")[0]
                self.assertIn(f"`{sleeve['archetype']}`", block)
                self.assertIn(f"prefix `{sleeve['reason_prefix']}`", block)

    def test_core_never_names_a_contract_series(self):
        self.assertNotIn("US.", CORE)

    def test_research_brief_items_render(self):
        for fact in self.spec["research"]["brief_facts"]:
            with self.subTest(fact=fact[:30]):
                self.assertIn(fact, self.text)


class StrategySemanticsMatchShippedV17_20(unittest.TestCase):
    """Focused regression tests for the strategy conditions the 11-30 review caught.

    v17.20 semantics (agents/prompts/portfolio_guard_p0.txt, verified live 2026-11-27):
    fade gate requires spot >= 0.995 x session_open (0.985 on the 10:30 look), below
    the line FINAL_GAP_FADED; the exit ladder SELLs the full open/remaining quantity at
    12:30 and 12:45; the bear-fade and afternoon-goal gates are spot <= 0.995 x prior_close
    AND spot >= 1.005 x session_low, strike = floor(spot). The reusable specs must not
    dilute these into reversed or qualitative forms.
    """

    @classmethod
    def setUpClass(cls):
        cls.built = {p: (runspec.load(p), runspec.render_prompt(CORE, runspec.load(p)))
                     for p in SPEC_PATHS}
        cls.final_specs = {p: v for p, v in cls.built.items()
                           if any(s["id"] == "final_session_call" for s in v[0]["sleeves"])}
        # The trading-capable competition spec and the demo spec both carry the 11-27 sleeve set.
        self_names = {p.name for p in cls.final_specs}
        assert {"competition-2026-11-18.json", "demo-2026-11-30.json"} <= self_names, self_names

    def test_final_session_fade_inequality_is_gte(self):
        for path, (spec, text) in self.final_specs.items():
            trigger = next(s for s in spec["sleeves"] if s["id"] == "final_session_call")["trigger"]
            with self.subTest(spec=path.name):
                self.assertIn("spot >= 0.995 x session_open", trigger)
                self.assertIn("spot >= 0.985 x session_open", trigger)
                self.assertIn("FINAL_GAP_FADED", trigger)
                self.assertIn("[0.015, 0.030)", trigger)
                self.assertNotIn("spot <= fade_line", trigger)
                self.assertIn("spot >= 0.995 x session_open", text)
                self.assertNotIn("spot <= fade_line", text)

    def test_final_session_exit_ladder_sells_full_quantity_each_rung(self):
        for path, (spec, text) in self.final_specs.items():
            sleeve = next(s for s in spec["sleeves"] if s["id"] == "final_session_call")
            with self.subTest(spec=path.name):
                self.assertEqual(sleeve["exits"],
                                 [{"at_et": "12:30", "fraction": 1.0},
                                  {"at_et": "12:45", "fraction": 1.0}])
                block = text.split("**`final_session_call`**")[1].split("**`")[0]
                self.assertIn("Exit ladder: 12:30 ET 100%, 12:45 ET 100%", block)

    def test_bear_and_goal_gates_are_numerical(self):
        for path, (spec, text) in self.final_specs.items():
            for sleeve_id in ("bear_fade", "afternoon_goal"):
                trigger = next(s for s in spec["sleeves"] if s["id"] == sleeve_id)["trigger"]
                with self.subTest(spec=path.name, sleeve=sleeve_id):
                    self.assertIn("spot <= 0.995 x prior_close", trigger)
                    self.assertIn("spot >= 1.005 x session_low", trigger)
                    self.assertIn("floor(spot)", trigger)
                    self.assertIn("spot <= 0.995 x prior_close", text)

    def test_shipped_v17_20_anchor_is_unchanged(self):
        """These tests pin against the frozen instance; if it moves, re-verify, don't relax."""
        self.assertIn("spot >= 0.995 * session_open", SHIPPED)
        self.assertIn("spot >= 0.985 * session_open", SHIPPED)
        self.assertIn("FINAL_GAP_FADED", SHIPPED)
        self.assertIn("SELL the full open quantity", SHIPPED)
        self.assertIn("spot <= 0.995 * prior_close", SHIPPED)
        self.assertIn("spot >= 1.005 * session_low", SHIPPED)


class DeployLaneIsWired(unittest.TestCase):
    def test_core_points_at_both_mandatory_gates(self):
        self.assertIn("tests/test_tc_compliance.py", CORE)
        self.assertIn("tests/test_reusable_guard.py", CORE)

    def test_tc_suite_still_reads_the_shipped_artifact(self):
        tc = (ROOT / "tests" / "test_tc_compliance.py").read_text()
        self.assertIn("portfolio_guard_p0.txt", tc)

    def test_cli_validate_and_render(self):
        spec = SPEC_PATHS[0]
        out = ROOT / "logs" / "_render_check.md"
        sink = io.StringIO()
        try:
            with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
                self.assertEqual(runspec.main(["validate", str(spec)]), 0)
                self.assertEqual(runspec.main(["render", "--spec", str(spec), "--out", str(out)]), 0)
            self.assertIn("## 0. Run specification", out.read_text())
        finally:
            out.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
