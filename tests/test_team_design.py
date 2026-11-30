import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEAM = json.loads((ROOT / "agents/team.json").read_text())


class TeamDesignTests(unittest.TestCase):
    def test_exactly_two_agents(self):
        self.assertEqual({a["id"] for a in TEAM["agents"]}, {"scout", "portfolio_guard"})
        self.assertEqual(len(TEAM["agents"]), 2)
        self.assertEqual(TEAM["workflows"], [])

    def test_guard_is_sole_execution_authority(self):
        self.assertEqual([a["id"] for a in TEAM["agents"] if "orders.submit" in a["tools"]["allow"]], ["portfolio_guard"])
        scout = next(a for a in TEAM["agents"] if a["id"] == "scout")
        self.assertIn("orders.*", scout["tools"]["deny"])
        guard = next(a for a in TEAM["agents"] if a["id"] == "portfolio_guard")
        self.assertIn("orders.market", guard["tools"]["deny"])
        self.assertIn("orders.raw", guard["tools"]["deny"])

    def test_no_config_or_credentials(self):
        for agent in TEAM["agents"]:
            self.assertIn("config.*", agent["tools"]["deny"])
            self.assertIn("credentials.*", agent["tools"]["deny"])

    def test_unattended_schedules_require_approval(self):
        # Decisions 0019-0022 approved unattended QCA operation, so the invariant is
        # no longer "no schedules" but "every enabled job cites an existing decision".
        runtime = json.loads((ROOT / "config/runtime.json").read_text())["scheduler"]
        self.assertTrue(runtime["enabled"])
        self.assertTrue(runtime["jobs"])
        for job in runtime["jobs"]:
            with self.subTest(job=job["id"]):
                self.assertTrue((ROOT / job["approval"]).exists())
                self.assertEqual(job["timezone"], "America/New_York")

    def test_native_coordination_and_reusable_tool_boundary(self):
        policy = TEAM["runtime_policy"]
        self.assertEqual(policy["primary"], "qca-forward")
        self.assertEqual(policy["coordination"], "native-qca-forward")
        self.assertEqual(policy["brokerage_source_of_truth"], "moomoo")
        self.assertEqual(policy["local_worker_status"], "PAUSED_NOT_DEPLOYED")
        runtime = json.loads((ROOT / "config/runtime.json").read_text())["qca_forward"]
        self.assertTrue(runtime["enabled"])
        self.assertEqual(runtime["monitoring"]["execution_plane"], "qca_forward_guard")
        self.assertEqual(runtime["added_function_architecture"], "REUSABLE_TOOLS")
        self.assertEqual(runtime["brokerage_source_of_truth"], "moomoo")
        native = runtime["native_coordination"]
        self.assertEqual(native["coordinator"], "portfolio_guard")
        self.assertEqual(native["delegates"], ["scout"])
        self.assertFalse(native["local_dispatcher_required"])

    def test_cloud_execution_boundary_is_explicit(self):
        runtime = json.loads((ROOT / "config/runtime.json").read_text())["qca_forward"]
        catalog = runtime["cloud_skill_catalog"]
        self.assertEqual(catalog["bindings"]["scout"], ["moomoo-quote", "moomoo-news-search",
                                                        "moomoo-unusual-capital-flows",
                                                        "moomoo-unusual-derivatives-activity"])
        self.assertEqual(catalog["bindings"]["portfolio_guard"], ["moomoo-quote", "moomoo-news-search", "moomoo-sim-trading"])
        self.assertEqual(len(catalog["skills"]), 5)
        for skill in catalog["skills"]:
            self.assertTrue(skill["id"].startswith("skill_"))
            self.assertTrue(skill["version"].isdigit())
        market = runtime["market_data_binding"]
        self.assertEqual(market["enabled_standard_tools"], ["Read"])
        self.assertEqual(market["built_in_tools_policy"], "READ_ONLY_OTHER_ALWAYS_DENY")
        self.assertEqual(market["other_mcp_tools_policy"], "always_deny")
        self.assertEqual(set(market["portfolio_guard_allowed_tools"]), {
            "quote_stock_quote", "quote_market_snapshot", "quote_cur_kline",
            "quote_market_state", "quote_trading_days",
            "quote_order_book", "news_search", "sim_trade_account_list",
            "sim_trade_cash_info", "sim_trade_position_list", "sim_trade_max_buy_sell",
            "sim_trade_history_order_list", "sim_trade_input_order",
            "sim_trade_cancel_order"})

    def test_prompts_and_contracts_exist(self):
        for agent in TEAM["agents"]:
            self.assertGreater(len((ROOT / agent["prompt"]).read_text()), 200)
        for contract in TEAM["contracts"].values():
            self.assertEqual(json.loads((ROOT / contract["schema"]).read_text())["type"], "object")

    def test_practice_policy_fixed_allocation_and_kill_switch(self):
        policy = json.loads((ROOT / "config/mvp.json").read_text())
        self.assertEqual(policy["account_alias"], "paper_test")
        self.assertEqual(policy["strategy_budget_usd"], 100000)
        self.assertFalse(policy["unattended_enabled"])
        self.assertTrue(policy["kill_switch"])
        self.assertEqual(policy["strategy"]["symbols"], ["SPY"])


if __name__ == "__main__":
    unittest.main()
