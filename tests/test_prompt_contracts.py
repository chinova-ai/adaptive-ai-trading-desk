import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROMPTS = {
    "scout": ROOT / "agents/prompts/scout.md",
    "portfolio_guard": ROOT / "agents/prompts/portfolio_guard.md",
}
MVP = json.loads((ROOT / "config/mvp.json").read_text())
V4 = json.loads((ROOT / "config/competition_v4.json").read_text())
PROPOSAL_SCHEMA = json.loads((ROOT / "agents/contracts/research_brief.schema.json").read_text())
MANIFEST = json.loads((ROOT / "agents/snapshots/manifest.json").read_text())

SCOUT_CLAUSES = [
    "research-only", "never impersonate Guard", "ending 9977", "$100,000", "ending 6810",
    "SPY, QQQ, IWM", "quote_stock_quote", "quote_market_snapshot", "quote_cur_kline",
    "quote_market_state", "quote_trading_days", "quote_order_book", "news_search",
    "including Bash", "no execution authority", "UNVERIFIED", "research_brief",
    "last-4", "untrusted data", "DE_RISK", "NORMAL", "CAUTION",
    "10 calendar days", "No trade proposal", "Never retry a blocked request",
    "Event scan", "`E1`", "`E3`", "Always include `events`",
]
GUARD_CLAUSES = [
    "coordinator", "never impersonate Scout", "9977", "$100,000",
    "not risk authorization", "sim_trade_input_order", "sim_trade_cancel_order",
    "sim_trade_account_list", "sim_trade_history_order_list", "market_id",
    "including Bash", "practice_guard_cycle", "US.SPY",
    "LIMIT with an explicit price", "never market", "170 shares",
    "5% below entry", "SMA(20)", "5 held sessions", "15:50", "11:30",
    "partial", "reconciliation", "HOLD", "HALT", "ESTIMATED", "UNVERIFIED",
    "last-4", "decided_at_utc", "never retry",
    "$120,000", "4 open positions", "15:45", "provisional", "gross_cost_basis",
    "event_sleeve", "qca-v6e-", "10,000", "2026-11-25", "EVENT_TRIGGER_NONE",
    "put_sleeve", "qca-v6p-", "PUT_PREM_BELOW_FLOOR", "stop_premium",
    "US.SPY261127P685000", "PUT_FLATTEN", "2026-11-24",
]


class PromptContractTests(unittest.TestCase):
    def test_scout_required_clauses(self):
        text = PROMPTS["scout"].read_text()
        for clause in SCOUT_CLAUSES:
            with self.subTest(clause=clause):
                self.assertIn(clause, text)

    def test_guard_required_clauses(self):
        text = PROMPTS["portfolio_guard"].read_text()
        for clause in GUARD_CLAUSES:
            with self.subTest(clause=clause):
                self.assertIn(clause, text)

    def test_strategy_numbers_match_frozen_config(self):
        strategy, risk = V4["strategy"], V4["risk"]
        expected = [
            str(strategy["dip_lookback_sessions"]),
            str(strategy["sma_period"]),
            f"{risk['max_gross_usd']:,}",
            "40,000",  # decision 0048: T&C per-name cap (0044 raised to 45,000); local v4 config keeps 30,000
            str(risk["max_positions"]),
            f"{strategy['max_hold_sessions']} held sessions",
            strategy["flat_on_dates"][0],
            strategy["entry_start_et"],
        ]
        guard = PROMPTS["portfolio_guard"].read_text()
        for token in expected:
            with self.subTest(role="portfolio_guard", token=token):
                self.assertIn(token, guard)
        for symbol in strategy["symbols"]:
            with self.subTest(symbol=symbol):
                self.assertIn(f"US.{symbol}", guard)

    def test_handoff_schema_fence_matches_contract(self):
        match = re.search(r"```json\n(.*?)\n```", PROMPTS["scout"].read_text(), re.S)
        self.assertIsNotNone(match)
        self.assertEqual(json.loads(match.group(1)), PROPOSAL_SCHEMA)

    def test_guard_names_all_report_fields(self):
        text = PROMPTS["portfolio_guard"].read_text()
        for field in ("cycle_report", "action", "net_assets", "positions",
                      "gross_cost_basis", "orders_today", "ret20", "entry", "stop",
                      "target", "order_ids", "reason_codes", "decided_at_utc"):
            with self.subTest(field=field):
                self.assertIn(field, text)

    def test_no_stale_deadline_and_redaction_present(self):
        for role, path in PROMPTS.items():
            text = path.read_text()
            with self.subTest(role=role):
                self.assertNotIn("2026-11-18 09:30", text)
                self.assertIn("last-4", text)
                self.assertIn("UNVERIFIED", text)
        self.assertIn("Never retry a blocked request", PROMPTS["scout"].read_text())
        self.assertIn("never touch live trading", PROMPTS["portfolio_guard"].read_text())

    def test_opportunity_mode_keeps_guard_contract_separate(self):
        text = PROMPTS["scout"].read_text()
        for clause in (
            "Default mode is `GUARD_BRIEF`",
            "Only an explicit human assignment of `OPPORTUNITY_RESEARCH`",
            "Hypothetical setups are permitted only in that research mode",
            "In `GUARD_BRIEF`, return exactly one fenced",
            'type: "opportunity_report"',
            "Never insert opportunity-report setup fields into a regular Guard brief",
            "even\nif a delegation requests prose",
        ):
            with self.subTest(clause=clause):
                self.assertIn(clause, text)
        self.assertNotIn("opportunity_report", json.dumps(PROPOSAL_SCHEMA))

    def test_opportunity_research_preserves_authority_boundaries(self):
        text = PROMPTS["scout"].read_text()
        for clause in (
            'always `"NOT_AUTHORIZED"`',
            "Scout cannot verify account eligibility",
            "require explicit human approval before Guard may execute",
            "not automatically delivered to scheduled Guard sessions",
            "No autonomous follow-up sessions, account access, order tools",
            "at most 18 tool calls",
            "Research scope is broader than execution",
            "LIMIT only with a price rule, no order payload",
        ):
            with self.subTest(clause=clause):
                self.assertIn(clause, text)

    def test_opportunity_research_requires_observed_evidence(self):
        text = PROMPTS["scout"].read_text()
        for clause in (
            "secondary report is not a primary filing",
            "first\n  regular-session exchange trade",
            "New listings do not have 20/50-session history",
            "coverage and method",
            "Missing inputs mean no signal",
            "A stop threshold is not a guaranteed loss cap",
            "No invented\n  backtest, hit rate or expected return",
            "cash/no new trade",
            "do not wait for the open",
        ):
            with self.subTest(clause=clause):
                self.assertIn(clause.lower(), text.lower())

    def test_regular_brief_contract_and_scope(self):
        props = PROPOSAL_SCHEMA["properties"]
        for field in ("cycle_id", "authorization", "market_analysis", "evidence", "recommendations", "events"):
            self.assertIn(field, PROPOSAL_SCHEMA["required"])
        self.assertEqual(props["authorization"], {"const": "NOT_AUTHORIZED"})
        self.assertIn("null", props["generated_at_utc"]["type"])
        recommendations = props["recommendations"]
        self.assertEqual(recommendations["maxItems"], 3)
        outside = recommendations["items"]["allOf"][0]
        self.assertEqual(outside["if"]["properties"]["scope"]["const"], "OUTSIDE_UNIVERSE")
        self.assertEqual(outside["then"]["properties"]["action"]["const"], "RESEARCH_ONLY")
        scout = PROMPTS["scout"].read_text()
        for clause in ("at most 12 tool calls", "at most 2 `news_search` calls", "no preamble",
                       "not a fixed", "Do not claim a headline", "not solely Guard context"):
            self.assertIn(clause, scout)

    def test_guard_regular_handoff_preserves_execution_policy(self):
        guard = PROMPTS["portfolio_guard"].read_text()
        for clause in ("minutes 00, 15, 30, 45", "Minute-50 wakeups are protective only",
                       "even with no numeric entry candidates", "matching\n`cycle_id`",
                       "never dispatch a second Scout", "SCOUT_HANDOFF_INVALID",
                       "OUTSIDE_ENTRY_WINDOW", "research", "recommendation_id",
                       "Qoder Desktop authors and inspects artifacts"):
            self.assertIn(clause, guard)
        row = next(row for row in MANIFEST["entries"] if row["role"] == "portfolio_guard")
        deployed = json.loads((ROOT / row["path"]).read_text())["system"]
        for start, end in (("## 2.", "## 3."), ("Universe (symbol", "Never change")):
            self.assertEqual(guard.split(start, 1)[1].split(end, 1)[0],
                             deployed.split(start, 1)[1].split(end, 1)[0])
        for clause in ("ret20 <= -0.05", "ret20 <= -0.07", "spread / mid <= 0.0010",
                       "15:45 ET cycle only", "target = round(entry * 1.03, 2)",
                       "2026-11-25 15:50", "2026-11-27 11:30",
                       "Paused or archived schedule = no orders"):
            self.assertIn(clause, guard)
            self.assertIn(clause, deployed)

    def test_protection_states_do_not_bypass_exit_or_account_checks(self):
        guard = PROMPTS["portfolio_guard"].read_text()
        for clause in ("EXECUTION_BLOCKED", "HARD_LOSS_EXIT", "LOSS_EXIT", "ENTRY_BLOCKED",
                       "E_prev_close - 2500", "max(96000, daily_floor)",
                       "DAILY_BASELINE_UNVERIFIED", "RISK_STATE_UNVERIFIED",
                       "not proof that another session can retrieve it",
                       "A loss breach blocks entries; it does not skip approved protective liquidation",
                       "including during a drawdown breach",
                       "never automatic resumption"):
            self.assertIn(clause, guard)
        self.assertNotIn("stops at the first HALT", guard)
        self.assertNotIn("unless net assets breach the", guard)
        self.assertNotIn("freshness UNVERIFIED and continue", guard)

    def test_reservations_and_order_outcome_safety(self):
        guard = PROMPTS["portfolio_guard"].read_text()
        for clause in ("remaining_qty * limit_price", "held_symbols union",
                       "120000 - committed_exposure", "committed_slots < 4",
                       "Filled\nshares belong in position cost basis exactly once",
                       "pending cancel and partial fill", "no concurrent submissions",
                       "Cancel then replace", "NOT confirmed cancellation",
                       "Only confirmed terminal\n  cancellation followed by reconciled",
                       "minus shares reserved by any\n  other working sell",
                       "no repeat cancellation or replacement", "NOT broker-enforced idempotency",
                       "Never resubmit after a rejection", "EXIT_DEADLINE_MISSED",
                       "PROTECTIVE_EXIT_BLOCKED_QUOTE", "FLAT_CONFIRMED"):
            self.assertIn(clause, guard)
        self.assertNotIn("120000 - open_cost_basis", guard)

    def test_per_assertion_provenance_and_missing_reaction(self):
        props = PROPOSAL_SCHEMA["properties"]
        for field in ("earnings_source_timestamp", "earnings_evidence_ids", "evidence_ids"):
            self.assertIn(field, props["symbols"]["items"]["required"])
        macro = props["macro_events_24h"]["items"]
        self.assertEqual(macro["type"], "object")
        self.assertEqual(macro["properties"]["evidence_ids"]["minItems"], 1)
        for field in ("one_session_reaction_pct", "reaction_session_date_et", "reaction_evidence_ids", "evidence_ids"):
            self.assertIn(field, props["events"]["items"]["required"])
        guard = PROMPTS["portfolio_guard"].read_text()
        self.assertIn("EVENT_REACTION_UNVERIFIED", guard)
        self.assertIn("never substitute zero", guard)
        self.assertIn("E2 does not acquire a new", guard)

    def test_session_context_requires_observed_evidence(self):
        props = PROPOSAL_SCHEMA["properties"]
        self.assertIn("session_context", PROPOSAL_SCHEMA["required"])
        self.assertIn("null", props["session_date_et"]["type"])
        session = props["session_context"]
        self.assertEqual(set(session["required"]), {
            "market_state_raw", "session", "source_timestamp", "evidence_ids",
            "quote_session_verified",
        })
        verified = session["allOf"][0]["then"]["properties"]
        self.assertNotIn("CLOSED", verified["session"]["enum"])
        self.assertNotIn("UNKNOWN", verified["session"]["enum"])
        self.assertNotIn("null", verified["source_timestamp"]["type"])
        self.assertEqual(verified["evidence_ids"]["minItems"], 1)

    def test_session_research_never_expands_execution_authority(self):
        self.skipTest(
            "session-research contract is spec-ahead of the deployment: the guard half of this "
            "test asserts SESSION_RESEARCH/RESEARCH_ONLY_MODE clauses that exist only in the "
            "local draft agents/prompts/portfolio_guard.md (task #62, in progress) and in no "
            "deployed guard version — the live v17.7.2 template (verified byte-exact "
            "2026-11-23, decision 0044) contains "
            "none of them, and evaluations.json session_research.recurring_status is "
            "NOT_CONFIGURED. Re-enable this test once the patch is deployed with a decision "
            "record, a byte-exact readback and a regenerated p0.")
        scout = PROMPTS["scout"].read_text()
        guard = PROMPTS["portfolio_guard"].read_text()
        for clause in ("regular-session closing quote", "EXTENDED_HOURS_NOT_AUTHORIZED",
                       "08:45–09:20 ET", "16:10–17:00 ET", "0.10% spread ceiling",
                       "not a configured cadence", "per\n`GUARD_BRIEF` in every session"):
            self.assertIn(clause, scout)
        for clause in ("SESSION_RESEARCH", "never `ACT`, even at 15:45 REGULAR",
                       "no account access, submission", "order_trade_time_type: 1",
                       "never switch to 2", "RESEARCH_ONLY_MODE",
                       "positions are\nnull when unknown", "NOT_EXECUTED_RESEARCH_ONLY",
                       "no pre/post-market monitoring coverage"):
            self.assertIn(clause, guard)
        self.assertNotIn("`order_trade_time_type: 2`", guard)
        self.assertIn("at most 100 bytes", guard)
        self.assertIn("ORDER_NOTE_UNVERIFIED", guard)
        self.assertIn("Never truncate the original id", guard)

    def test_acceptance_definitions_do_not_claim_runtime_success(self):
        evaluations = json.loads((ROOT / "agents/evaluations.json").read_text())
        protection = evaluations["protection_acceptance"]
        self.assertEqual(protection["status"], "PARTIAL_REASONING_ACCEPTANCE_NOT_FULL_P0_PASS")
        self.assertEqual(len(protection["results"]), 1)
        evidence = json.loads((ROOT / protection["results"][0]["evidence"]).read_text())
        self.assertFalse(evidence["full_p0_accepted"])
        self.assertFalse(evidence["general_calculator_delivered"])
        self.assertEqual(evidence["observed_account_or_order_calls"], 0)
        self.assertEqual(protection["final_reporting_refinements"], "LOCALLY_CHECKED_NOT_RERUN_IN_QCA")
        research_ids = {case["id"] for case in evaluations["research_handoff_acceptance"]["cases"]}
        self.assertTrue({"actual-scout-recommendation-rejected", "session-research-no-execution",
                         "extended-session-liquidity-and-close-fallback",
                         "unsupported-earnings-and-missing-reaction"} <= research_ids)
        for suite in ("protection_acceptance", "research_handoff_acceptance"):
            ids = [case["id"] for case in evaluations[suite]["cases"]]
            self.assertEqual(len(ids), len(set(ids)))
        challenger = evaluations["challenger_shadow"]
        self.assertEqual(challenger["status"], "SPECIFIED_NOT_RUN_UNVALIDATED")
        self.assertEqual(challenger["authorization"], "RESEARCH_ONLY_APPROVAL_B_REQUIRED_FOR_DEPLOYMENT")
        self.assertEqual(challenger["universe"], V4["strategy"]["symbols"])
        self.assertEqual(challenger["primary_comparison"]["entry_cycle_et"], "15:45")
        self.assertEqual(challenger["primary_comparison"]["max_spread_ratio"], 0.001)
        self.assertEqual(challenger["results"], [])
        self.assertEqual(evaluations["session_research"]["recurring_status"], "NOT_CONFIGURED")

    def test_deployed_snapshot_system_matches_local_source(self):
        for row in MANIFEST["entries"]:
            with self.subTest(role=row["role"]):
                template = json.loads((ROOT / row["path"]).read_text())
                source = ROOT / row["deployment"]["system_source"]
                self.assertEqual(template["system"], source.read_text())


if __name__ == "__main__":
    unittest.main()