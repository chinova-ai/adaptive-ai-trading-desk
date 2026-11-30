"""Reusability rails for Scout.

`agents/prompts/scout.md` is an instance: dates, decision numbers, the ten-symbol universe,
budgets and event windows all live in its prose. This suite proves the same split works for
research — `scout_core.md` holds no instance data, the research spec holds all of it, the
render is deterministic, and a bad spec is refused rather than silently deployed.
"""
from __future__ import annotations

import contextlib
import io
import json
import re
import unittest
from pathlib import Path

from tea import scoutspec

ROOT = Path(__file__).resolve().parents[1]
REUSABLE = ROOT / "agents" / "reusable"
CORE = scoutspec.CORE.read_text()
SHIPPED = (ROOT / "agents" / "prompts" / "scout.md").read_text()
SPEC_PATHS = sorted((REUSABLE / "runs").glob("*research*.json"))


class CoreCarriesNoInstanceData(unittest.TestCase):
    def test_no_calendar_date(self):
        hits = sorted(set(re.findall(r"20\d{2}-\d{2}-\d{2}", CORE)))
        self.assertEqual(hits, [], f"core must not name a date; found {hits}")

    def test_no_decision_number(self):
        hits = sorted(set(re.findall(r"\bdecision\s+0\d{3}\b", CORE)))
        self.assertEqual(hits, [], f"core must not cite a decision; found {hits}")

    def test_no_bare_ticker(self):
        hits = sorted(set(re.findall(r"\b(?:SPY|QQQ|IWM|AAPL|MSFT|AMZN|GOOGL|META|NVDA|TSLA|FUTU)\b", CORE)))
        self.assertEqual(hits, [], f"core must not embed the universe; found {hits}")

    def test_no_broker_tool_name(self):
        # `quote_session_verified` is a contract field, not a tool; the rest of the quote_
        # namespace is reserved for broker tools.
        hits = sorted(set(re.findall(
            r"\b(?:quote_(?!session_verified)[a-z_]+|sim_trade_[a-z_]+|news_search)\b", CORE)))
        self.assertEqual(hits, [], f"core must not name a broker tool; found {hits}")

    def test_no_contract_series(self):
        self.assertNotIn("US.", CORE)

    def test_has_the_reusable_sections(self):
        for heading in (
            "## 1. Role and authority",
            "## 2. Tools and data handling",
            "## 3. Guard brief procedure",
            "## 4. Evidence standard",
            "## 5. Output contract",
            "## 6. Budgets and boundaries",
            "## 7. Escalation and honesty",
        ):
            self.assertIn(heading, CORE)

    def test_has_exactly_one_binding_marker(self):
        self.assertEqual(CORE.count(scoutspec.MARKER), 1)

    def test_core_cites_its_own_split_test(self):
        self.assertIn("tests/test_scout_spec.py", CORE)


class ResearchSpecsAreValid(unittest.TestCase):
    def test_at_least_one_spec(self):
        self.assertTrue(SPEC_PATHS, "no research specs found in agents/reusable/runs/")

    def test_every_spec_loads(self):
        for path in SPEC_PATHS:
            with self.subTest(spec=path.name):
                scoutspec.load(path)

    def test_invalid_specs_are_rejected(self):
        base = json.loads(SPEC_PATHS[0].read_text())
        bad_cases = {
            "missing budgets": lambda s: s.pop("budgets"),
            "fast mode on a cycle the run does not have": lambda s: s["brief"].update(
                {"cycles_et": ["15:45"], "fast_mode_cycle_et": "15:59"}),
            "research priority inside the universe": lambda s: s["research_only_priorities"][0]
                .__setitem__("symbol", s["universe"][0]["symbol"]),
            "positioning per symbol exceeds the call budget": lambda s: s["budgets"].__setitem__(
                "positioning_per_symbol_max", s["budgets"]["positioning_calls_max"] + 1),
            "duplicate event code": lambda s: s["events"]["types"].append(
                dict(s["events"]["types"][0])),
            "unknown window unit": lambda s: s["events"]["types"][0].__setitem__("window_unit", "weeks"),
            "non-UTC window": lambda s: s.__setitem__("valid_to", "2026-11-28T02:00:00+08:00"),
        }
        for name, mutate in bad_cases.items():
            spec = json.loads(json.dumps(base))
            mutate(spec)
            with self.subTest(case=name):
                with self.assertRaises(scoutspec.SpecError):
                    scaffolds = scoutspec.validate(spec, json.loads(scoutspec.SCHEMA.read_text()))
                    self.assertTrue(scaffolds)
                    scoutspec._check_research_invariants(spec)

    def test_research_scope_can_exceed_the_execution_universe(self):
        """Research-only priorities are the portable way to widen discovery without trading scope."""
        for path in SPEC_PATHS:
            spec = scoutspec.load(path)
            universe = {u["symbol"] for u in spec["universe"]}
            for p in spec.get("research_only_priorities", []):
                self.assertNotIn(p["symbol"].split(".")[-1], universe)


class RenderIsDeterministic(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec = scoutspec.load(SPEC_PATHS[0])
        cls.text = scoutspec.render_prompt(CORE, cls.spec)

    def test_same_inputs_same_bytes(self):
        again = scoutspec.render_prompt(CORE, scoutspec.load(SPEC_PATHS[0]))
        self.assertEqual(self.text, again)
        self.assertEqual(scoutspec.sha256(self.text), scoutspec.sha256(again))

    def test_marker_is_consumed(self):
        self.assertNotIn(scoutspec.MARKER, self.text)
        self.assertIn("## 0. Research specification", self.text)

    def test_no_unrendered_or_empty_values(self):
        self.assertNotIn("None", self.text)
        self.assertNotIn("{{", self.text)

    def test_every_universe_symbol_appears_once(self):
        for u in self.spec["universe"]:
            with self.subTest(symbol=u["symbol"]):
                self.assertEqual(self.text.count(f"| {u['symbol']} |"), 1)

    def test_event_windows_and_scope_render(self):
        for t in self.spec["events"]["types"]:
            with self.subTest(code=t["code"]):
                self.assertIn(f"| `{t['code']}` |", self.text)
                unit = "New York sessions" if t["window_unit"] == "sessions" else "calendar days"
                self.assertIn(f"last {t['window']} {unit}", self.text)
                if t.get("detail"):
                    self.assertIn(t["detail"], self.text)
        self.assertIn("equities only", self.text)


class RenderCarriesEveryRule(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec = scoutspec.load(SPEC_PATHS[0])
        cls.text = scoutspec.render_prompt(CORE, cls.spec)

    def test_budget_numbers_come_from_the_spec(self):
        b = self.spec["budgets"]
        self.assertIn(f"{b['tool_calls_max']} tool calls", self.text)
        self.assertIn(f"{b['news_calls_max']} `news_search`", self.text)
        self.assertIn(f"{b['positioning_calls_max']} positioning calls", self.text)
        self.assertIn(f"{b['positioning_per_symbol_max']} per candidate symbol", self.text)
        self.assertIn(f"{b['target_seconds']} s per brief", self.text)
        self.assertIn(f"{b['words_max']} words", self.text)
        self.assertIn(f"{b['evidence_max']} evidence items", self.text)
        if b.get("opportunity_tool_calls_max"):
            self.assertIn(f"{b['opportunity_tool_calls_max']} tool calls", self.text)

    def test_gate_and_horizon_come_from_the_spec(self):
        b = self.spec["brief"]
        self.assertIn(f"{b['earnings_gate_days']} calendar days", self.text)
        self.assertIn(f"{b['hold_horizon_sessions']} sessions", self.text)
        self.assertIn(f"{b['spread_ceiling_bps']} bps", self.text)
        self.assertIn(b["submit_by_et"], self.text)

    def test_vocabularies_come_from_the_spec(self):
        for v in self.spec["brief"]["verdicts"]:
            self.assertIn(f"`{v}`", self.text)
        for a in self.spec["brief"]["recommendations_actions"]:
            self.assertIn(f"`{a}`", self.text)
        for s in self.spec["contract"]["opportunity_statuses"]:
            self.assertIn(f"`{s}`", self.text)

    def test_tools_and_contract_render(self):
        for t in self.spec["tools"]["read"]:
            self.assertIn(t, self.text)
        self.assertIn(self.spec["contract"]["brief_schema"], self.text)
        self.assertIn('"type": "research_brief"', self.text)

    def test_research_priorities_and_study_windows_render(self):
        for p in self.spec["research_only_priorities"]:
            self.assertIn(f"`{p['symbol']}`", self.text)
        for w in self.spec["study_windows_et"]:
            self.assertIn(f"{w['from']}\u2013{w['to']} ET", self.text)
        self.assertIn("not a configured cadence", self.text)

    def test_account_is_redacted_to_last4(self):
        self.assertIn(f"last-4 `{self.spec['account']['last4']}`", self.text)
        self.assertNotIn("4321", self.text)

    def test_fast_mode_ordering_reaches_the_core(self):
        self.assertIn("Fast mode tightens ordering", self.text)

    def test_render_is_far_smaller_than_the_hand_written_instance(self):
        self.assertLess(len(self.text.splitlines()), len(SHIPPED.splitlines()))


class DeployLaneIsWired(unittest.TestCase):
    def test_cli_validate_and_render(self):
        spec = SPEC_PATHS[0]
        out = ROOT / "logs" / "_scout_render_check.md"
        sink = io.StringIO()
        try:
            with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
                self.assertEqual(scoutspec.main(["validate", str(spec)]), 0)
                self.assertEqual(scoutspec.main(["render", "--spec", str(spec), "--out", str(out)]), 0)
            self.assertIn("## 0. Research specification", out.read_text())
        finally:
            out.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
