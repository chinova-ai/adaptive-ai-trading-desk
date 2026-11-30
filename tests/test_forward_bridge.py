import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from _helpers import make_config
from tea.forward_bridge import ForwardBridge, TOOLS
from tea.practice import PracticeBlocked, PracticeGuard, load_policy
from tea.scout import build_proposal, stamp
from tea.strategies.base import Bar
from test_practice import Broker


class ForwardBridgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name)
        self.now = datetime(2026, 11, 18, 14, 50, tzinfo=timezone.utc)
        self.cfg = make_config(paper_id="PAPER-6810")
        self.cfg.runtime["qca_forward"] = {"enabled": False, "identity_id": "idn_test",
            "templates": {"scout": "tmpl_scout", "portfolio_guard": "tmpl_guard"}}
        self.policy = load_policy()
        self.guard = self.open_guard()
        self.broker = Broker(self.cfg, lambda: self.now)
        self.broker.bars = Mock(return_value=[
            Bar(ts=(self.now - timedelta(minutes=20 - i * 5)).isoformat(),
                open=700, high=701, low=699, close=700, volume=1000) for i in range(3)] + [
            Bar(ts=(self.now - timedelta(minutes=5)).isoformat(),
                open=700, high=703, low=700, close=702, volume=2000)])
        self.session = {"id": "sess_test", "identity_id": "idn_test",
                        "template": {"id": "tmpl_scout"}, "status": "idle", "archived_at": None}
        self.event = {"id": "evt_test", "session_id": "sess_test", "type": "agent.custom_tool_use",
                      "name": "practice_market_context", "input": {}, "processed_at": stamp(self.now)}
        self.bridge = ForwardBridge(self.guard, self.broker, session_id="sess_test")

    def open_guard(self):
        return PracticeGuard(self.path / "guard.db", cfg=self.cfg, policy=self.policy,
                             now=lambda: self.now).__enter__()

    def tearDown(self):
        self.guard.__exit__(None, None, None)
        self.tmp.cleanup()

    def handle(self):
        return self.bridge.handle(self.session, self.event)

    def test_market_context_contains_no_account_or_credentials(self):
        self.broker.snapshot = Mock(side_effect=AssertionError("Scout must not access accounts"))
        self.session["config"] = {"environment_variables": {"PRIVATE": "do-not-return"}}
        out = self.handle()
        result = json.loads(out["events"][0]["content"][0]["text"])
        self.assertEqual(result["status"], "MARKET_CONTEXT")
        self.assertEqual(len(result["bars"]), 4)
        self.assertEqual(result["timestamp_label"], "start")
        self.assertEqual(out["events"][0]["type"], "user.custom_tool_result")
        self.assertEqual(out["events"][0]["custom_tool_use_id"], "evt_test")
        self.assertNotIn("do-not-return", json.dumps(out))
        self.assertNotIn("PAPER-6810", json.dumps(out))
        self.assertEqual(self.broker.calls, 0)

    def test_market_time_evidence_uses_exchange_bar_end_and_new_york_date(self):
        self.now += timedelta(seconds=37)
        body = json.loads(self.handle()["events"][0]["content"][0]["text"])
        self.assertEqual(body["captured_at"], "2026-11-18T14:50:37Z")
        self.assertEqual(body["time_evidence"], {
            "computed_by": "host", "timezone": "America/New_York",
            "captured_at_et": "2026-11-18T09:50:37-05:00", "session_date_et": "2026-11-18",
            "last_bar_start_et": "2026-11-18T09:45:00-05:00",
            "last_bar_end_et": "2026-11-18T09:50:00-05:00", "last_bar_age_seconds": 37.0})
        self.assertEqual(body["bars"][-1]["ts"], "2026-11-18T09:45:00-05:00")

    def test_market_time_evidence_respects_daylight_saving_offset(self):
        self.now = datetime(2026, 10, 30, 13, 50, tzinfo=timezone.utc)
        self.event["processed_at"] = stamp(self.now)
        self.broker.bars.return_value = [
            Bar(ts=(self.now - timedelta(minutes=20 - i * 5)).isoformat(),
                open=700, high=701, low=699, close=700, volume=1000) for i in range(4)]
        body = json.loads(self.handle()["events"][0]["content"][0]["text"])
        self.assertEqual(body["time_evidence"]["captured_at_et"], "2026-10-30T09:50:00-04:00")
        self.assertEqual(body["time_evidence"]["last_bar_start_et"], "2026-10-30T09:45:00-04:00")
        self.assertEqual(body["time_evidence"]["last_bar_age_seconds"], 0.0)

    def test_expired_request_records_request_stage_before_any_broker_read(self):
        self.event["processed_at"] = stamp(self.now - timedelta(seconds=61))
        self.broker.snapshot = Mock(side_effect=AssertionError("No broker access"))
        with self.assertRaisesRegex(PracticeBlocked, "STALE_OR_FUTURE_DATA"):
            self.handle()
        row = self.guard.db.execute("SELECT event,code,detail FROM decisions WHERE code=?",
                                    ("STALE_OR_FUTURE_DATA",)).fetchone()
        self.assertEqual(row["event"], "NO_TRADE")
        self.assertEqual(json.loads(row["detail"]), {
            "stage": "forward_event_freshness", "broker_reads": 0, "broker_writes": 0})
        self.broker.bars.assert_not_called()
        self.broker.snapshot.assert_not_called()
        self.assertEqual(self.guard.db.execute("SELECT count(*) FROM forward_calls").fetchone()[0], 0)

    def test_scout_cannot_request_guard_account_or_execution_tools(self):
        for name in ("practice_guard_status", "practice_guard_cycle", "sim_trade_input_order", "Bash"):
            self.event["name"] = name
            with self.subTest(name=name), self.assertRaisesRegex(PracticeBlocked, "FORWARD_TOOL_DENIED"):
                self.handle()
        self.assertEqual(self.broker.calls, 0)

    def test_exact_identity_session_and_template_binding(self):
        for key, value, reason in [("identity_id", "idn_other", "BINDING_MISMATCH"),
                                   ("id", "sess_other", "BINDING_MISMATCH"),
                                   ("template", {"id": "tmpl_other"}, "TEMPLATE_MISMATCH"),
                                   ("status", "running", "NOT_WAITING"),
                                   ("archived_at", stamp(self.now), "NOT_WAITING")]:
            session = {**self.session, key: value}
            with self.subTest(key=key), self.assertRaisesRegex(PracticeBlocked, reason):
                self.bridge.handle(session, self.event)
        self.broker.bars.assert_not_called()

    def test_missing_identity_is_not_invented(self):
        self.cfg.runtime["qca_forward"]["identity_id"] = None
        with self.assertRaisesRegex(PracticeBlocked, "FORWARD_IDENTITY_REQUIRED"):
            self.handle()

    def test_event_session_mismatch(self):
        self.event["session_id"] = "sess_other"
        with self.assertRaisesRegex(PracticeBlocked, "BINDING_MISMATCH"):
            self.handle()

    def test_missing_stale_future_or_incremental_event_is_rejected(self):
        cases = [({"type": "agent.content_block_delta"}, "EVENT_INVALID"),
                 ({"processed_at": stamp(self.now - timedelta(seconds=61))}, "STALE_OR_FUTURE_DATA"),
                 ({"processed_at": stamp(self.now + timedelta(seconds=1))}, "STALE_OR_FUTURE_DATA")]
        for changes, reason in cases:
            with self.subTest(changes=changes), self.assertRaisesRegex(PracticeBlocked, reason):
                self.bridge.handle(self.session, {**self.event, **changes})
        del self.event["processed_at"]
        with self.assertRaisesRegex(PracticeBlocked, "TIMESTAMP_REQUIRED"):
            self.handle()

    def test_remote_cannot_supply_execution_flags_approval_or_paths(self):
        for params in ({"execute": True}, {"approval": "/some/path"}, {"path": "/private"}):
            self.event["input"] = params
            with self.subTest(params=params), self.assertRaisesRegex(PracticeBlocked, "HANDOFF_INVALID"):
                self.handle()
        self.broker.bars.assert_not_called()

    def test_duplicate_event_is_durable_across_restart(self):
        first = self.handle()
        with self.assertRaisesRegex(PracticeBlocked, "DUPLICATE_FORWARD_HANDOFF"):
            self.handle()
        self.guard.__exit__(None, None, None)
        self.guard = self.open_guard()
        self.bridge = ForwardBridge(self.guard, self.broker, session_id="sess_test")
        with self.assertRaisesRegex(PracticeBlocked, "DUPLICATE_FORWARD_HANDOFF"):
            self.handle()
        self.assertEqual(self.broker.bars.call_count, 1)
        saved = json.loads(self.guard.db.execute("SELECT response FROM forward_calls").fetchone()[0])
        self.assertEqual(first, saved)

    def test_changed_or_uncertain_event_never_reexecutes(self):
        self.handle()
        self.event["processed_at"] = stamp(self.now - timedelta(seconds=1))
        with self.assertRaisesRegex(PracticeBlocked, "HANDOFF_CHANGED"):
            self.handle()
        self.event["processed_at"] = stamp(self.now)
        with self.guard.db:
            self.guard.db.execute("UPDATE forward_calls SET status='PREPARED'")
        with self.assertRaisesRegex(PracticeBlocked, "HANDOFF_OUTCOME_UNRESOLVED"):
            self.handle()
        self.assertEqual(self.broker.bars.call_count, 1)

    def test_host_failure_saves_safe_error_without_replay(self):
        self.broker.bars = Mock(side_effect=OSError("private credential diagnostic"))
        result = self.handle()
        self.assertTrue(result["events"][0]["is_error"])
        self.assertNotIn("private credential", json.dumps(result))
        with self.assertRaisesRegex(PracticeBlocked, "DUPLICATE_FORWARD_HANDOFF"):
            self.handle()

    def test_stale_market_data_returns_known_reason_without_account_access(self):
        bars = self.broker.bars()
        self.broker.bars.return_value = bars
        self.now += timedelta(minutes=6)
        self.event["processed_at"] = stamp(self.now)
        self.broker.snapshot = Mock(side_effect=AssertionError("Scout must not access accounts"))
        result = self.handle()
        body = json.loads(result["events"][0]["content"][0]["text"])
        self.assertEqual(body["reason"], "STALE_BARS")
        self.assertTrue(result["events"][0]["is_error"])
        self.assertEqual(self.broker.calls, 0)

    def test_unrecognized_data_exception_is_not_returned(self):
        self.broker.bars = Mock(side_effect=ValueError("private diagnostic"))
        result = self.handle()
        self.assertNotIn("private diagnostic", json.dumps(result))
        self.assertEqual(json.loads(result["events"][0]["content"][0]["text"])["reason"],
                         "FORWARD_HOST_CALL_FAILED")

    def test_guard_status_reconciles_and_redacts_account(self):
        self.session["template"]["id"] = "tmpl_guard"
        self.event["name"] = "practice_guard_status"
        result = self.handle()
        body = json.loads(result["events"][0]["content"][0]["text"])
        self.assertEqual(body["reconciliation"]["verdict"], "CLEAN")
        self.assertEqual(body["account_last4"], "6810")
        self.assertNotIn("PAPER-6810", json.dumps(result))
        self.assertEqual(self.broker.calls, 0)

    def test_guard_status_labels_estimated_fees_without_claiming_clean(self):
        self.session["template"]["id"] = "tmpl_guard"
        self.event["name"] = "practice_guard_status"
        self.guard.assume_paper_fees = True
        self.guard.initialize = Mock(return_value={"verdict": "ESTIMATED_FEES", "problems": []})
        result = self.handle()
        body = json.loads(result["events"][0]["content"][0]["text"])
        self.assertEqual(body["status"], "RECONCILED_ESTIMATED_FEES")
        self.assertEqual(body["reconciliation"]["verdict"], "ESTIMATED_FEES")
        self.assertEqual(body["broker_writes"], 0)
        self.assertFalse(result["events"][0]["is_error"])
        self.assertEqual(self.broker.calls, 0)

    def test_guard_cycle_defaults_to_shadow_and_accepts_realistic_handoff_delay(self):
        self.session["template"]["id"] = "tmpl_guard"
        self.event["name"] = "practice_guard_cycle"
        proposal = build_proposal(self.broker.bars(), self.policy, self.now)
        self.event["input"] = {"proposal": proposal}
        self.now += timedelta(seconds=10)
        result = self.handle()
        body = json.loads(result["events"][0]["content"][0]["text"])
        self.assertEqual(body["status"], "SHADOW")
        self.assertEqual(self.broker.calls, 0)
        self.assertFalse(result["events"][0]["is_error"])

    def test_guard_recomputes_tampered_proposal_before_shadow_acceptance(self):
        self.session["template"]["id"] = "tmpl_guard"
        self.event["name"] = "practice_guard_cycle"
        proposal = build_proposal(self.broker.bars(), self.policy, self.now)
        proposal["target"] += 1
        self.event["input"] = {"proposal": proposal}
        result = self.handle()
        body = json.loads(result["events"][0]["content"][0]["text"])
        self.assertEqual(body["reason"], "PROPOSAL_EVIDENCE_MISMATCH")
        self.assertEqual(self.broker.calls, 0)

    def test_shadow_binding_never_grants_order_authority(self):
        self.session["template"]["id"] = "tmpl_guard"
        self.event["name"] = "practice_guard_cycle"
        for enabled in (False, True):
            self.cfg.runtime["qca_forward"]["enabled"] = enabled
            self.bridge = ForwardBridge(self.guard, self.broker, session_id="sess_test",
                                        execute=True, approval_path=self.path / "approval.json")
            with self.subTest(enabled=enabled), self.assertRaisesRegex(PracticeBlocked, "FORWARD_SHADOW_ONLY"):
                self.handle()
        self.assertEqual(self.broker.calls, 0)
        self.assertEqual(self.guard.db.execute("SELECT count(*) FROM forward_calls").fetchone()[0], 0)

    def test_proposal_age_and_malformed_timestamp_fail_closed(self):
        proposal = build_proposal(self.broker.bars(), self.policy, self.now)
        for generated, reason in [(stamp(self.now - timedelta(seconds=61)), "STALE_OR_FUTURE_DATA"),
                                  (stamp(self.now + timedelta(seconds=1)), "STALE_OR_FUTURE_DATA"),
                                  ("private diagnostic text", "MALFORMED_PROPOSAL")]:
            with self.subTest(generated=generated), self.assertRaisesRegex(PracticeBlocked, reason):
                self.guard.validate_strategy_proposal({**proposal, "generated_at_utc": generated},
                                                     self.broker.bars())
        decisions = " ".join(row[0] for row in self.guard.db.execute("SELECT code FROM decisions"))
        self.assertNotIn("private diagnostic", decisions)

    def test_nan_and_schema_errors_are_rejected_before_reservation(self):
        self.session["template"]["id"] = "tmpl_guard"
        self.event["name"] = "practice_guard_cycle"
        proposal = build_proposal(self.broker.bars(), self.policy, self.now)
        self.event["input"] = {"proposal": {**proposal, "entry": float("nan")}}
        with self.assertRaisesRegex(PracticeBlocked, "HANDOFF_INVALID"):
            self.handle()
        self.assertEqual(self.guard.db.execute("SELECT count(*) FROM forward_calls").fetchone()[0], 0)

    def test_cycle_redacts_unexpected_error_details(self):
        scout = Mock(side_effect=ValueError("private diagnostic"))
        result = self.guard.cycle(self.broker, scout)
        self.assertEqual(result["reason"], "CYCLE_INPUT_OR_BROKER_INVALID")
        self.assertNotIn("private diagnostic", str(list(self.guard.db.execute("SELECT * FROM decisions"))))

    def test_missing_scout_handoff_cannot_generate_an_entry(self):
        self.session["template"]["id"] = "tmpl_guard"
        self.event["name"] = "practice_guard_cycle"
        result = self.handle()
        body = json.loads(result["events"][0]["content"][0]["text"])
        self.assertEqual(body["reason"], "SCOUT_PROPOSAL_REQUIRED")
        self.assertEqual(self.broker.calls, 0)

    def test_cli_tools_listing_never_initializes_broker(self):
        from tea.practice_cli import main
        with patch("tea.practice_cli.PracticeBroker") as broker_type, patch("builtins.print"):
            self.assertEqual(main(["forward-tools"]), 0)
            broker_type.assert_not_called()

    def test_cli_dispatch_is_shadow_local_and_does_not_fetch_accounts(self):
        from tea.practice_cli import main
        session_path, event_path = self.path / "session.json", self.path / "event.json"
        session_path.write_text(json.dumps(self.session))
        event_path.write_text(json.dumps(self.event))
        with patch("tea.practice_cli.PracticeGuard") as guard_type, \
                patch("tea.practice_cli.PracticeBroker") as broker_type, \
                patch("tea.practice_cli.ForwardBridge") as bridge_type, patch("builtins.print"):
            bridge_type.return_value.handle.return_value = {"events": [{"is_error": False}]}
            self.assertEqual(main(["forward-tool", "--session-id", "sess_test",
                                   "--forward-session", str(session_path), "--forward-event", str(event_path)]), 0)
            self.assertFalse(bridge_type.call_args.kwargs["execute"])
            bridge_type.return_value.handle.assert_called_once_with(self.session, self.event)
            guard_type.return_value.__enter__.return_value.initialize.assert_not_called()
            broker_type.return_value.snapshot.assert_not_called()
            bridge_type.return_value.handle.return_value = {"events": [{"is_error": True}]}
            self.assertEqual(main(["forward-tool", "--session-id", "sess_test",
                                   "--forward-session", str(session_path), "--forward-event", str(event_path)]), 2)

    def test_cli_missing_context_blocks_without_broker_reads(self):
        from tea.practice_cli import main
        with patch("tea.practice_cli.PracticeGuard"), patch("tea.practice_cli.PracticeBroker") as broker_type, \
                patch("builtins.print"):
            self.assertEqual(main(["forward-tool"]), 2)
            broker_type.return_value.snapshot.assert_not_called()

    def test_tool_declarations_use_client_side_custom_schema(self):
        self.assertEqual(len(TOOLS), 3)
        for tool in TOOLS:
            self.assertEqual(tool["type"], "custom")
            self.assertEqual(tool["input_schema"]["type"], "object")
            self.assertNotIn("permission_policy", tool)


if __name__ == "__main__":
    unittest.main()
