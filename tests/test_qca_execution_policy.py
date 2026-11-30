import json
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
GUARD = (ROOT / "agents" / "prompts" / "portfolio_guard.md").read_text()
RUNTIME = json.loads((ROOT / "config" / "runtime.json").read_text())
V4 = json.loads((ROOT / "config" / "competition_v4.json").read_text())
AGENTS = (ROOT / "AGENTS.md").read_text()

EXECUTION_TOOLS = {
    "quote_stock_quote",
    "quote_market_snapshot",
    "quote_cur_kline",
    "quote_market_state",
    "quote_trading_days",
    "quote_order_book",
    "news_search",
    "sim_trade_account_list",
    "sim_trade_cash_info",
    "sim_trade_position_list",
    "sim_trade_max_buy_sell",
    "sim_trade_history_order_list",
    "sim_trade_input_order",
    "sim_trade_cancel_order",
}


class QcaExecutionPolicyTest(unittest.TestCase):
    def test_guard_prompt_owns_execution(self):
        self.assertNotIn("read-only and has no competition order authority", GUARD)
        for tool in EXECUTION_TOOLS:
            self.assertIn(tool, GUARD, tool)
        self.assertIn("9977", GUARD)
        self.assertIn("market_id", GUARD)
        self.assertIn("LIMIT", GUARD)
        self.assertIn("never market", GUARD)

    def test_guard_prompt_numbers_match_v4_policy(self):
        risk, strategy = V4["risk"], V4["strategy"]
        # Decision 0044 raises the QCA dip sizing to $45,000 and decision 0048 caps it at
        # the T&C $40,000 per name while the local v4 policy (retired plane) keeps 30,000;
        # assert the 0048 values explicitly.
        self.assertIn("≤ $40,000", GUARD)
        self.assertIn("$40,000 for every symbol", GUARD)
        self.assertIn("buys <=40000 (event <=10000)", GUARD)
        self.assertIn(f"{risk['max_orders_per_day']}", GUARD)
        self.assertIn(f"{risk['max_qty_per_order']} shares", GUARD)
        self.assertIn(f"capped at {risk['max_qty_per_order']}", GUARD)
        self.assertNotIn("capped at 100", GUARD)
        self.assertIn("SCOUT_CAUTION_REDUCED", GUARD)
        self.assertIn("min(24000,", GUARD)
        self.assertIn("0025-entry-window-start-2026-11-18", GUARD)
        self.assertIn("only from 2026-11-18", GUARD)
        self.assertNotIn("no entry on 2026-11-18", GUARD)
        self.assertEqual(len(strategy["symbols"]), 10)
        self.assertIn(strategy["entry_start_et"], GUARD)
        self.assertIn(strategy["entry_end_et"], GUARD)
        self.assertIn("SMA(20)", GUARD)
        self.assertIn("sma50", GUARD)
        self.assertIn("0.95", GUARD)
        self.assertIn(str(strategy["max_hold_sessions"]), GUARD)
        self.assertIn("11:30", GUARD)
        self.assertIn(strategy["flat_on_dates"][0], GUARD)

    def test_daily_halt_thresholds_follow_from_v4(self):
        equity = V4["strategy_budget_usd"]
        drawdown = equity - V4["risk"]["drawdown_usd"]
        # Decision 0051 lowers the retained fixed floor to $96,000 while the $2,500
        # daily halt (E_prev_close - 2500) and the $94,000 hard halt are unchanged,
        # so the retained floor is asserted explicitly rather than derived.
        self.assertIn(f"{drawdown:,}", GUARD)
        self.assertIn("E_prev_close - 2500", GUARD)
        self.assertIn("max(96000, daily_floor)", GUARD)
        self.assertIn("net assets ≤ $96,000 → protective flatten", GUARD)
        self.assertIn("not a daily P/L definition", GUARD)
        self.assertIn("DAILY_BASELINE_UNVERIFIED", GUARD)

    def test_event_sleeve_matches_decision_0024(self):
        ev = V4["event_sleeve"]
        self.assertTrue(ev["enabled"])
        self.assertEqual(ev["decision"], "0024")
        self.assertFalse(ev["options_authorized"])
        self.assertIn(f"{ev['max_notional_usd']:,}", GUARD)
        self.assertIn("≤ 1 open event position", GUARD)
        self.assertIn(ev["entry_start_date"], GUARD)
        self.assertIn(ev["entry_last_date"], GUARD)
        self.assertIn(ev["hard_flatten_at_et"][:10], GUARD)
        self.assertIn(ev["token_prefix"], GUARD)
        self.assertIn("E1", GUARD)
        self.assertIn("E2", GUARD)
        self.assertIn("E3", GUARD)
        self.assertIn("NORMAL", GUARD)
        self.assertIn("No options and no", GUARD)
        self.assertTrue(ev["counts_inside_gross_cap"])

    def test_runtime_allowlist_is_exact(self):
        binding = RUNTIME["qca_forward"]["market_data_binding"]
        self.assertEqual(set(binding["portfolio_guard_allowed_tools"]), EXECUTION_TOOLS)
        self.assertEqual(len(binding["scout_allowed_tools"]), 11)
        self.assertIn("sim_trade_input_order", binding["portfolio_guard_allowed_tools"])
        self.assertNotIn("sim_trade_input_order", binding["scout_allowed_tools"])
        self.assertEqual(binding["other_mcp_tools_policy"], "always_deny")
        self.assertEqual(binding["built_in_tools_policy"], "READ_ONLY_OTHER_ALWAYS_DENY")
        self.assertTrue(RUNTIME["qca_forward"]["enabled"])
        self.assertEqual(RUNTIME["qca_forward"]["monitoring"]["execution_plane"],
                         "qca_forward_guard")

    def test_armed_schedule_is_recorded_with_approval(self):
        # Decision 0022 armed the schedule after the observe-only acceptance session.
        scheduler = RUNTIME["scheduler"]
        self.assertTrue(scheduler["enabled"])
        armed = [j for j in scheduler["jobs"] if j.get("id", "").startswith("sched_")]
        self.assertTrue(armed)
        for job in armed:
            self.assertEqual(job["timezone"], "America/New_York")
            self.assertEqual(len(job["cron"].split()), 5)

    def test_local_runner_is_fallback_only(self):
        self.assertEqual(RUNTIME["desktop_local"]["status"],
                         "MANUAL_FALLBACK_ONLY_NO_ORDERS")
        self.assertIn("QCA", AGENTS)
        self.assertIn("0021", AGENTS)

    def test_prompt_has_no_unbounded_retry_language(self):
        lowered = GUARD.lower()
        self.assertNotIn("retry until", lowered)
        self.assertIn("never retry", lowered)
        for token in ("credentials", "tokens", "cookies"):
            self.assertIn(token, lowered)
        self.assertIn("last-4", lowered)

    def test_exit_math_is_consistent(self):
        stop = GUARD
        self.assertRegex(stop, r"5% below")
        self.assertIn("floor", stop)
        self.assertIn("bid", stop)
        self.assertIn("15:50", stop)
        self.assertIn("partial", stop.lower())


if __name__ == "__main__":
    unittest.main()
