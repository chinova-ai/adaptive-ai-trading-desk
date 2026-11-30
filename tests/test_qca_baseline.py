import hashlib
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUNTIME = json.loads((ROOT / "config/runtime.json").read_text())
BINDING = RUNTIME["qca_forward"]
MANIFEST = json.loads((ROOT / "agents/snapshots/manifest.json").read_text())


class QCABaselineTests(unittest.TestCase):
    def test_exact_snapshot_hashes_and_observed_versions(self):
        self.assertEqual({row["role"] for row in MANIFEST["entries"]}, {"scout", "portfolio_guard"})
        for row in MANIFEST["entries"]:
            with self.subTest(role=row["role"]):
                content = (ROOT / row["path"]).read_bytes()
                self.assertEqual(hashlib.sha256(content).hexdigest(), row["sha256"])
                template = json.loads(content)
                self.assertEqual(template["id"], BINDING["templates"][row["role"]])
                self.assertNotIn("version", template)
                self.assertEqual(row["runtime_session_id"], BINDING["cloud_skill_catalog"]["runtime_sessions"][row["role"]])

    def test_snapshot_permissions_and_pinned_skills_match_config(self):
        catalog = BINDING["cloud_skill_catalog"]
        skills = {item["name"]: item for item in catalog["skills"]}
        for row in MANIFEST["entries"]:
            template = json.loads((ROOT / row["path"]).read_text())
            self.assertEqual(template["environment_variables"], {})
            self.assertEqual(template["files"], {})
            self.assertEqual(template["github_repositories"], {})
            self.assertEqual(template["environment_id"], BINDING["environment_id"])
            self.assertEqual(template["managed_tool_config"]["enabled_tools"], [])
            standard = next(t for t in template["tools"] if t["type"] == "agent_toolset_20260401")
            self.assertEqual(standard["enabled_tools"], ["Read"])
            self.assertFalse(standard["default_config"]["enabled"])
            self.assertEqual(standard["default_config"]["permission_policy"]["type"], "always_deny")
            mcp = next(t for t in template["tools"] if t["type"] == "mcp_toolset")
            self.assertEqual(mcp["permission_policy"]["type"], "always_deny")
            expected_tools = BINDING["market_data_binding"][f"{row['role']}_allowed_tools"]
            self.assertEqual({c["name"] for c in mcp["configs"]}, set(expected_tools))
            self.assertTrue(all(c["enabled"] and c["permission_policy"]["type"] == "always_allow" for c in mcp["configs"]))
            expected = {(skills[name]["id"], skills[name]["version"]) for name in catalog["bindings"][row["role"]]}
            self.assertEqual({(s["skill_id"], s["version"]) for s in template["skills"]}, expected)
            self.assertTrue(all(s["enabled"] for s in template["skills"]))
            self.assertIn("UNVERIFIED", template["system"])
            if row["role"] == "scout":
                self.assertIn("no execution authority", template["system"])
            else:
                self.assertIn("sim_trade_input_order", template["system"])
                self.assertIn("never market", template["system"])

    def test_native_roster_does_not_invent_forward_version_pin(self):
        for row in MANIFEST["entries"]:
            template = json.loads((ROOT / row["path"]).read_text())
            if row["role"] == "scout":
                self.assertIsNone(template["multiagent"])
            else:
                self.assertEqual(template["multiagent"], {"type":"coordinator", "agents":[
                    {"name":"Scout", "template_id":BINDING["templates"]["scout"], "type":"agent"},
                    {"type":"self"}]})
        self.assertEqual(MANIFEST["forward_child_version_pinning"], "NOT_EXPOSED_BY_TEMPLATE_REFERENCE_SCHEMA")

    def test_fixed_evaluations_are_not_claimed_executed(self):
        suite = json.loads((ROOT / "agents/evaluations.json").read_text())
        self.assertEqual(suite["mode"], "MANUAL_ONLY_NO_AUTOMATIC_AGENT_RUNS")
        self.assertEqual(len(suite["cases"]), 4)
        self.assertEqual(len({case["id"] for case in suite["cases"]}), 4)
        for case in suite["cases"]:
            self.assertFalse(case["exact_prompt_run"])
            self.assertGreater(len(case["prompt"]), 100)
            self.assertGreaterEqual(len(case["acceptance"]), 4)

    def test_manual_rehearsal_job_is_not_an_active_job(self):
        # 0022 armed the Forward schedule; the older manual rehearsal job stays paused.
        scheduler = RUNTIME["scheduler"]
        evidence = json.loads((ROOT / scheduler["evidence"]).read_text())
        self.assertTrue(scheduler["enabled"])
        self.assertTrue(scheduler["jobs"])
        self.assertEqual(len(scheduler["staged_jobs"]), 1)
        staged = scheduler["staged_jobs"][0]
        self.assertEqual(staged["id"], evidence["accepted"]["id"])
        self.assertEqual(staged["status"], "paused")
        self.assertEqual(staged["trigger"], "manual")
        self.assertFalse(staged["automatic"])
        self.assertFalse(evidence["accepted"]["run_invoked"])
        self.assertIsNone(evidence["denied"]["id"])
        self.assertNotIn(staged["id"], {job["id"] for job in scheduler["jobs"]})
        self.assertEqual(BINDING["communication"]["slack"], "DEFERRED")


if __name__ == "__main__":
    unittest.main()
