import copy
import hashlib
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from _helpers import make_config
from tea.config import ROOT
from tea.forward_client import ForwardError
from tea.forward_worker import WorkerScope
from tea.practice import PracticeGuard, PracticeBlocked, fingerprint, load_policy, monitor_snapshot
from tea.broker.practice_cli import PracticeBroker
from tea.scout import stamp

NOW = datetime(2026, 11, 18, 15, 0, tzinfo=timezone.utc)
SESSIONS = {"scout": "sess_" + "a" * 24, "portfolio_guard": "sess_" + "b" * 24}


def pins():
    return {key: hashlib.sha256((ROOT / "config" / name).read_bytes()).hexdigest()
            for key, name in (("policy_sha256", "mvp.json"), ("risk_limits_sha256", "risk_limits.json"),
                              ("instruments_sha256", "instruments.json"))}


class ScopeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.cfg = make_config(trading_enabled=True)
        self.binding = {k: self.cfg.runtime["qca_forward"][k] for k in ("identity_id", "templates")}
        self.clock = lambda: NOW

    def tearDown(self):
        self.tmp.cleanup()

    def base(self, kind):
        scope = {"kind": kind, "status": "APPROVED", "approved_by": "human",
                 "persistent_dispatch": True, "schedule_authority": False,
                 "identity_id": self.binding["identity_id"], "templates": self.binding["templates"],
                 "sessions": SESSIONS, "run_id": "run-scope-0001",
                 "valid_from": stamp(NOW - timedelta(hours=1)), "valid_until": stamp(NOW + timedelta(hours=6))}
        if kind == WorkerScope.SHADOW:
            scope.update(mode="shadow_only", order_authority=False, competition_authority=False,
                         account_alias="paper_test")
        else:
            scope.update(mode="execute_bounded", order_authority=True, competition_authority=True,
                         account_alias="competition", qualification_decision_id="qual-test",
                         activation_decision_id="act-test", **pins())
        return scope

    def write_scope(self, scope):
        path = self.dir / "scope.json"
        path.write_text(json.dumps(scope))
        return path

    def write_decisions(self, scope_path, *, budget=120, scope_hash=None):
        (self.dir / "qual-test.json").write_text(json.dumps(
            {"kind": "strategy_qualification_record", "status": "APPROVED", "approved_by": "human"}))
        (self.dir / "act-test.json").write_text(json.dumps(
            {"kind": "competition_activation_record", "status": "APPROVED", "approved_by": "human",
             "schedule_id": "sch_test", "credit_budget": budget,
             "scope_sha256": scope_hash or hashlib.sha256(scope_path.read_bytes()).hexdigest()}))

    def scope(self, kind=WorkerScope.COMPETITION, **overrides):
        scope = {**self.base(kind), **overrides}
        path = self.write_scope(scope)
        if kind == WorkerScope.COMPETITION:
            self.write_decisions(path)
        return WorkerScope(path, self.binding, SESSIONS, approval_dir=self.dir,
                           clock=self.clock, cfg=self.cfg)

    def test_shadow_scope_unchanged(self):
        scope = self.scope(WorkerScope.SHADOW)
        self.assertEqual(scope.kind, WorkerScope.SHADOW)
        self.assertEqual(scope.account_alias, "paper_test")

    def test_competition_scope_passes_all_gates(self):
        scope = self.scope()
        self.assertEqual(scope.kind, WorkerScope.COMPETITION)
        self.assertEqual(scope.account_alias, "competition")

    def test_missing_qualification_blocks(self):
        scope = self.scope()
        (self.dir / "qual-test.json").unlink()
        with self.assertRaisesRegex(ForwardError, "FORWARD_QUALIFICATION_REQUIRED"):
            scope.check()

    def test_non_human_qualification_blocks(self):
        scope = self.scope()
        (self.dir / "qual-test.json").write_text(json.dumps(
            {"kind": "strategy_qualification_record", "status": "APPROVED", "approved_by": "agent"}))
        with self.assertRaisesRegex(ForwardError, "FORWARD_QUALIFICATION_REQUIRED"):
            scope.check()

    def test_activation_scope_hash_mismatch_blocks(self):
        scope = self.scope()
        self.write_decisions(scope.path, scope_hash="0" * 64)
        with self.assertRaisesRegex(ForwardError, "FORWARD_ACTIVATION_SCOPE_MISMATCH"):
            scope.check()

    def test_credit_budget_over_cap_blocks(self):
        scope = self.scope()
        self.write_decisions(scope.path, budget=121)
        with self.assertRaisesRegex(ForwardError, "FORWARD_ACTIVATION_SCOPE_MISMATCH"):
            scope.check()

    def test_trading_disabled_blocks(self):
        scope = self.scope()
        scope.cfg = make_config(trading_enabled=False)
        with self.assertRaisesRegex(ForwardError, "FORWARD_TRADING_DISABLED"):
            scope.check()

    def test_policy_hash_mismatch_blocks(self):
        scope = self.scope()
        raw = json.loads(scope.path.read_text())
        raw["policy_sha256"] = "1" * 64
        scope.path.write_text(json.dumps(raw))
        self.write_decisions(scope.path)
        scope.initial_hash = None
        with self.assertRaisesRegex(ForwardError, "FORWARD_POLICY_HASH_MISMATCH"):
            scope.check()

    def test_scope_rewrite_after_first_check_blocks(self):
        scope = self.scope()
        raw = json.loads(scope.path.read_text())
        raw["run_id"] = "run-scope-0002"
        scope.path.write_text(json.dumps(raw))
        with self.assertRaisesRegex(ForwardError, "FORWARD_WORKER_SCOPE_CHANGED"):
            scope.check()

    def test_competition_scope_with_paper_alias_rejected(self):
        with self.assertRaisesRegex(ForwardError, "FORWARD_WORKER_SCOPE_REQUIRED"):
            self.scope(account_alias="paper_test")

    def test_expired_window_blocks(self):
        with self.assertRaisesRegex(ForwardError, "FORWARD_WORKER_SCOPE_EXPIRED"):
            self.scope(valid_until=stamp(NOW - timedelta(minutes=1)))

    def test_competition_scope_without_cfg_rejected(self):
        path = self.write_scope(self.base(WorkerScope.COMPETITION))
        self.write_decisions(path)
        with self.assertRaisesRegex(ForwardError, "FORWARD_WORKER_SCOPE_REQUIRED"):
            WorkerScope(path, self.binding, SESSIONS, approval_dir=self.dir, clock=self.clock)


class GuardAliasTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.cfg = make_config(trading_enabled=True, paper_id="PAPER-6810", competition_id="PAPER-COMP-0002")
        self.now = lambda: NOW

    def tearDown(self):
        self.tmp.cleanup()

    def snapshot(self, alias):
        return {"account_alias": alias, "account_fingerprint": fingerprint(self.cfg, alias),
                "simulated": True, "market_id": 100, "complete": True, "captured_at": stamp(NOW),
                "cash": 1000000., "free_cash": 1000000., "total_assets": 1000000.,
                "positions": {}, "orders": []}

    def competition_policy(self):
        policy = copy.deepcopy(load_policy())
        policy.update(account_alias="competition", account_last4="0002", unattended_enabled=True)
        return policy

    def test_competition_guard_fails_closed_on_v1_policy(self):
        with self.assertRaisesRegex(PracticeBlocked, "PRACTICE_ACCOUNT_POLICY_MISMATCH"):
            PracticeGuard(self.dir / "c.db", cfg=self.cfg, policy=load_policy(), now=self.now,
                          approval_dir=self.dir, account_alias="competition").__enter__()

    def test_competition_guard_initializes_with_v2_style_policy(self):
        guard = PracticeGuard(self.dir / "c.db", cfg=self.cfg, policy=self.competition_policy(),
                              now=self.now, approval_dir=self.dir, account_alias="competition").__enter__()
        try:
            recon = guard.initialize(self.snapshot("competition"))
            self.assertEqual(recon["verdict"], "CLEAN")
            self.assertEqual(guard._get("cash"), 100000)
            self.assertEqual(guard._get("account_alias"), "competition")
        finally:
            guard.__exit__(None, None, None)
        status = monitor_snapshot(self.dir / "c.db")
        self.assertEqual(status["account_alias"], "competition")
        self.assertEqual(status["strategy_budget"], 100000)

    def test_paper_guard_binding_unchanged(self):
        self.assertEqual(fingerprint(self.cfg), fingerprint(self.cfg, "paper_test"))
        guard = PracticeGuard(self.dir / "p.db", cfg=self.cfg, policy=load_policy(), now=self.now,
                              approval_dir=self.dir).__enter__()
        try:
            self.assertEqual(guard.initialize(self.snapshot("paper_test"))["verdict"], "CLEAN")
            self.assertEqual(guard.account_alias, "paper_test")
        finally:
            guard.__exit__(None, None, None)

    def test_unknown_alias_rejected(self):
        with self.assertRaisesRegex(PracticeBlocked, "UNKNOWN_ACCOUNT_ALIAS"):
            PracticeGuard(self.dir / "x.db", cfg=self.cfg, account_alias="live_do_not_touch")

    def test_cross_account_snapshot_rejected(self):
        guard = PracticeGuard(self.dir / "c.db", cfg=self.cfg, policy=self.competition_policy(),
                              now=self.now, approval_dir=self.dir, account_alias="competition").__enter__()
        try:
            self.assertEqual(guard.reconcile(self.snapshot("paper_test"))["verdict"], "UNVERIFIED")
        finally:
            guard.__exit__(None, None, None)


class BrokerAliasTests(unittest.TestCase):
    def setUp(self):
        self.cfg = make_config(trading_enabled=True, competition_id="PAPER-COMP-0002")

    def rows(self, account_type, aid):
        return {"accounts": [{"account_id": aid, "market_id": 100, "account_type": account_type}]}

    def test_competition_binding_requires_account_type_2(self):
        broker = PracticeBroker(cfg=self.cfg, account_alias="competition")
        with patch.object(broker, "_call", return_value=self.rows(1, "PAPER-COMP-0002")):
            with self.assertRaisesRegex(PracticeBlocked, "COMPETITION_BINDING_NOT_VERIFIED"):
                broker.verify_binding()
        with patch.object(broker, "_call", return_value=self.rows(2, "PAPER-COMP-0002")):
            binding = broker.verify_binding()
        self.assertEqual(binding["account_alias"], "competition")
        self.assertEqual(binding["account_fingerprint"], fingerprint(self.cfg, "competition"))

    def test_paper_binding_still_requires_account_type_1(self):
        broker = PracticeBroker(cfg=self.cfg)
        with patch.object(broker, "_call", return_value=self.rows(2, "PAPER-TEST-0001")):
            with self.assertRaisesRegex(PracticeBlocked, "ORDINARY_PAPER_BINDING_NOT_VERIFIED"):
                broker.verify_binding()
        with patch.object(broker, "_call", return_value=self.rows(1, "PAPER-TEST-0001")):
            self.assertEqual(broker.verify_binding()["account_alias"], "paper_test")


class FakeClient:
    def __init__(self, binding, event):
        self.binding, self.event = binding, event
        self.sent = []
        self.delivered = False

    def get_session(self, sid):
        role = next(r for r, s in SESSIONS.items() if s == sid)
        return {"id": sid, "identity_id": self.binding["identity_id"],
                "template": {"id": self.binding["templates"][role]},
                "status": "idle", "archived_at": None}

    def list_events(self, sid, *, after_id=None):
        if after_id is None and not self.delivered and sid == SESSIONS["portfolio_guard"]:
            return {"data": [self.event], "has_more": False,
                    "last_id": self.event["id"], "first_id": self.event["id"]}
        return {"data": [], "has_more": False, "last_id": None, "first_id": None}

    def send_events(self, sid, events, *, key):
        self.sent.append((sid, events, key))
        self.delivered = True
        return "evt_" + "d" * 24


class WorkerDispatchTests(unittest.TestCase):
    base = ScopeTests.base
    write_scope = ScopeTests.write_scope
    write_decisions = ScopeTests.write_decisions
    scope = ScopeTests.scope

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.cfg = make_config(trading_enabled=True)
        self.binding = {k: self.cfg.runtime["qca_forward"][k] for k in ("identity_id", "templates")}
        self.clock = lambda: NOW
        self.event = {"id": "evt_" + "c" * 24, "session_id": SESSIONS["portfolio_guard"],
                      "type": "agent.custom_tool_use", "name": "practice_guard_cycle",
                      "input": {}, "processed_at": stamp(NOW)}

    def tearDown(self):
        self.tmp.cleanup()

    def test_shadow_dispatch_delivers_once_and_counts_no_broker_writes(self):
        from tea.forward_worker import ForwardWorker, worker_status
        scope = ScopeTests.scope(self, WorkerScope.SHADOW)
        client = FakeClient(self.binding, self.event)

        def dispatch(session, event):
            return {"session_id": session["id"], "idempotency_key": "key-" + event["id"],
                    "events": [{"type": "user.custom_tool_result", "custom_tool_use_id": event["id"],
                                "is_error": False, "content": []}]}

        with ForwardWorker(self.dir / "worker.db", client, self.binding, SESSIONS, dispatch, scope,
                           clock=lambda: NOW) as worker:
            worker.step()
            worker.step()
            self.assertEqual(worker.counts, {"host_calls": 1, "cloud_results": 1, "broker_writes": 0})
            row = worker.db.execute("SELECT state FROM outbox").fetchone()
            self.assertEqual(row["state"], "SENT")
        self.assertEqual(len(client.sent), 1)
        status = worker_status(self.dir / "worker.db", now=NOW)
        self.assertEqual(status["mode"], "shadow_only")
        self.assertFalse(status["broker_order_authority"])

    def test_competition_scope_halts_before_dispatch_when_trading_disabled(self):
        from tea.forward_worker import ForwardWorker
        scope = ScopeTests.scope(self, WorkerScope.COMPETITION)
        scope.cfg = make_config(trading_enabled=False)
        client = FakeClient(self.binding, self.event)
        calls = []

        def dispatch(session, event):
            calls.append(event)
            raise AssertionError("dispatch must not run while trading is disabled")

        with self.assertRaisesRegex(ForwardError, "FORWARD_TRADING_DISABLED"):
            with ForwardWorker(self.dir / "worker.db", client, self.binding, SESSIONS, dispatch, scope,
                               clock=lambda: NOW) as worker:
                worker.step()
        self.assertEqual(calls, [])
        self.assertEqual(client.sent, [])


if __name__ == "__main__":
    unittest.main()