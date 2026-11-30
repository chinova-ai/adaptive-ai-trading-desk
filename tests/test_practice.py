import copy
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from _helpers import make_config
from tea.practice import PracticeGuard, PracticeBlocked, fingerprint, load_policy, monitor_snapshot
from tea.scout import build_proposal, completed_session, stamp
from tea.broker.practice_cli import PracticeBroker
from tea.strategies.base import Bar


class Broker:
    def __init__(self, cfg, now):
        self.now = now
        self.snap = {"account_alias": "paper_test", "account_fingerprint": fingerprint(cfg),
                     "simulated": True, "market_id": 100, "complete": True,
                     "captured_at": stamp(now()), "cash": 1000000., "free_cash": 1000000.,
                     "total_assets": 1000000., "positions": {}, "orders": []}
        self.calls = 0
        self.timeout = False

    def snapshot(self):
        self.snap["captured_at"] = stamp(self.now())
        return copy.deepcopy(self.snap)

    def quote(self, symbol="SPY"):
        return {"symbol": symbol, "bid": 700., "ask": 700.02, "captured_at": stamp(self.now())}

    def submit(self, intent, cid, *, before_send):
        before_send()
        self.calls += 1
        self.snap["orders"].append({"cid": cid, "broker_order_id": str(self.calls),
            "symbol": intent.symbol, "side": intent.side, "qty": intent.qty,
            "price": intent.limit_price, "status": "SUBMITTED", "filled_qty": 0,
            "avg_fill_price": 0., "fee": 0., "created_at": stamp(self.now())})
        if self.timeout:
            raise TimeoutError()
        return {"broker_order_id": str(self.calls)}

    def fill(self, index, qty, price, fee=0., status=None):
        order = self.snap["orders"][index]
        old_cost = order["filled_qty"] * order["avg_fill_price"]
        delta = qty - order["filled_qty"]
        sign = 1 if order["side"] == "BUY" else -1
        sym = order["symbol"]
        self.snap["positions"][sym] = self.snap["positions"].get(sym, 0) + sign * delta
        if self.snap["positions"][sym] == 0:
            del self.snap["positions"][sym]
        self.snap["cash"] -= sign * (qty * price - old_cost) + fee - order["fee"]
        self.snap["free_cash"] = self.snap["cash"]
        order.update(filled_qty=qty, avg_fill_price=price, fee=fee,
                     status=status or ("FILLED" if qty == order["qty"] else "PARTIAL"))


class PracticeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name)
        self.now = datetime(2026, 11, 18, 15, 0, tzinfo=timezone.utc)
        self.cfg = make_config(paper_id="PAPER-6810")
        self.policy = load_policy()
        self.policy["kill_switch"] = False
        self.broker = Broker(self.cfg, lambda: self.now)
        self.approval = self.path / "approval.json"
        self.proposal = {"proposal_id": "test", "symbol": "SPY", "strategy": "orb",
                         "purpose": "execution_rehearsal_not_strategy_performance",
                         "generated_at_utc": stamp(self.now), "bar_ts": stamp(self.now),
                         "entry": 700., "stop": 695., "target": 710., "opening_high": 699.}
        self.approval.write_text(json.dumps({"status": "APPROVED", "approved_by": "human",
            "run_id": "test-run", "account_alias": "paper_test", "account_fingerprint": fingerprint(self.cfg),
            "symbol": "SPY", "supervised": True, "purpose": self.proposal["purpose"],
            "valid_from": stamp(self.now - timedelta(minutes=1)),
            "valid_until": stamp(self.now + timedelta(hours=6)), "sides": ["BUY", "SELL"],
            "max_qty": 1, "max_entry_limit": 701., "min_exit_limit": 680.,
            "stop": 695., "target": 710., "max_submissions": 2}))
        self.guard = self.open_guard()
        self.guard.initialize(self.broker.snapshot())

    def open_guard(self):
        return PracticeGuard(self.path / "practice.db", cfg=self.cfg, policy=self.policy,
                             now=lambda: self.now, approval_dir=self.path,
                             assume_paper_fees=getattr(self, "assume_paper_fees", False)).__enter__()

    def tearDown(self):
        self.guard.__exit__(None, None, None)
        self.tmp.cleanup()

    def buy(self):
        return self.guard.submit(self.broker, self.proposal, self.broker.quote(),
                                 approval_path=self.approval, qty=1)

    def test_budget_is_not_broker_balance(self):
        self.assertEqual(self.guard._get("cash"), 100000)
        self.assertEqual(self.guard._get("baseline_cash"), 1000000)

    def test_initial_trade_fill_protection_closure_reconciliation(self):
        self.buy()
        self.broker.fill(0, 1, 700., .99)
        self.assertEqual(self.guard.reconcile(self.broker.snapshot())["verdict"], "CLEAN")
        self.assertAlmostEqual(self.guard._get("cash"), 99299.01)
        quote = self.broker.quote(); quote.update(bid=694., ask=694.02)
        self.assertEqual(self.guard.exit_reason(quote), "STOP")
        self.guard.submit(self.broker, self.proposal, quote, approval_path=self.approval, side="SELL")
        self.broker.fill(1, 1, 694., 1.)
        self.assertEqual(self.guard.reconcile(self.broker.snapshot())["verdict"], "CLEAN")
        self.assertEqual(list(self.guard.db.execute("SELECT * FROM positions")), [])
        self.assertAlmostEqual(self.guard._get("cash"), 99992.01)

    def test_missing_approval_no_submission(self):
        with self.assertRaisesRegex(PracticeBlocked, "HUMAN_APPROVAL"):
            self.guard.submit(self.broker, self.proposal, self.broker.quote(), qty=1)
        self.assertEqual(self.broker.calls, 0)

    def test_wrong_account_snapshot_blocks(self):
        snap = self.broker.snapshot(); snap["account_fingerprint"] = "wrong"
        self.assertEqual(self.guard.reconcile(snap)["verdict"], "UNVERIFIED")
        with self.assertRaisesRegex(PracticeBlocked, "RECONCILIATION_REQUIRED"):
            self.buy()

    def test_kill_switch_blocks_entry(self):
        self.policy["kill_switch"] = True
        with self.assertRaisesRegex(PracticeBlocked, "KILL_SWITCH"):
            self.buy()

    def test_trading_disabled_blocks(self):
        self.cfg.risk["trading_enabled"] = False
        with self.assertRaisesRegex(PracticeBlocked, "TRADING_DISABLED"):
            self.buy()

    def test_missing_recon_blocks(self):
        with self.guard.db:
            self.guard._set("reconciliation", {})
        with self.assertRaisesRegex(PracticeBlocked, "RECONCILIATION_REQUIRED"):
            self.buy()

    def test_delayed_transport_rechecks_authority_before_sending(self):
        original_submit = self.broker.submit
        def delayed(intent, cid, *, before_send):
            self.now += timedelta(seconds=16)
            return original_submit(intent, cid, before_send=before_send)
        self.broker.submit = delayed
        self.assertEqual(self.buy()["status"], "UNKNOWN")
        self.assertEqual(self.broker.calls, 0)
        self.assertIn("STALE_OR_FUTURE_DATA", [r[0] for r in self.guard.db.execute("SELECT code FROM decisions")])

    def test_approval_expiry_during_binding_check_prevents_send(self):
        approved = json.loads(self.approval.read_text())
        approved["valid_until"] = stamp(self.now + timedelta(seconds=1))
        self.approval.write_text(json.dumps(approved))
        original_submit = self.broker.submit
        def delayed(intent, cid, *, before_send):
            self.now += timedelta(seconds=2)
            return original_submit(intent, cid, before_send=before_send)
        self.broker.submit = delayed
        self.assertEqual(self.buy()["status"], "UNKNOWN")
        self.assertEqual(self.broker.calls, 0)
        self.assertIn("APPROVAL_EXPIRED_BEFORE_SUBMIT",
                      [r[0] for r in self.guard.db.execute("SELECT code FROM decisions")])

    def test_policy_revocation_during_binding_check_prevents_send(self):
        original_submit = self.broker.submit
        def revoked(intent, cid, *, before_send):
            self.cfg.risk["trading_enabled"] = False
            return original_submit(intent, cid, before_send=before_send)
        self.broker.submit = revoked
        self.assertEqual(self.buy()["status"], "UNKNOWN")
        self.assertEqual(self.broker.calls, 0)
        self.assertIn("POLICY_CHANGED_BEFORE_SUBMIT",
                      [r[0] for r in self.guard.db.execute("SELECT code FROM decisions")])

    def test_approval_revocation_during_binding_check_prevents_send(self):
        original_submit = self.broker.submit
        def revoked(intent, cid, *, before_send):
            approved = json.loads(self.approval.read_text())
            approved["status"] = "REVOKED"
            self.approval.write_text(json.dumps(approved))
            return original_submit(intent, cid, before_send=before_send)
        self.broker.submit = revoked
        self.assertEqual(self.buy()["status"], "UNKNOWN")
        self.assertEqual(self.broker.calls, 0)
        self.assertIn("APPROVAL_CHANGED_BEFORE_SUBMIT",
                      [r[0] for r in self.guard.db.execute("SELECT code FROM decisions")])

    def test_monitor_deadline_expiring_during_binding_prevents_exit_send(self):
        self.buy()
        self.broker.fill(0, 1, 700., .99)
        self.guard.reconcile(self.broker.snapshot())
        self.broker.quote = Mock(side_effect=lambda symbol="SPY": {"symbol": symbol, "bid": 694., "ask": 694.02,
                                                     "captured_at": stamp(self.now)})
        original_submit = self.broker.submit
        def delayed(intent, cid, *, before_send):
            self.now += timedelta(seconds=6)
            return original_submit(intent, cid, before_send=before_send)
        self.broker.submit = delayed
        result = self.watch(execute=True, approval_path=self.approval, duration_seconds=6)
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(self.broker.calls, 1)
        self.assertIn("MONITOR_DEADLINE_REQUIRES_REVIEW",
                      [r[0] for r in self.guard.db.execute("SELECT code FROM decisions")])

    def test_adapter_blocks_send_after_slow_binding_lookup(self):
        broker = PracticeBroker(cfg=self.cfg)
        def slow_binding():
            self.now += timedelta(seconds=16)
        broker.verify_binding = Mock(side_effect=slow_binding)
        broker._call = Mock()
        result = self.guard.submit(broker, self.proposal, self.broker.quote(), approval_path=self.approval, qty=1)
        self.assertEqual(result["status"], "UNKNOWN")
        broker._call.assert_not_called()

    def test_adapter_checks_guard_authorization_after_binding_before_transport(self):
        broker = PracticeBroker(cfg=self.cfg)
        actions = []
        broker.verify_binding = Mock(side_effect=lambda: actions.append("binding"))
        broker._call = Mock(side_effect=lambda args: actions.append("send") or {"data": {"order_id": "test"}})
        self.guard.submit(broker, self.proposal, self.broker.quote(), approval_path=self.approval, qty=1)
        self.assertEqual(actions, ["binding", "send"])
        self.assertEqual(broker._call.call_args.args[0][:3], ["sim", "order", "place"])

    def test_stale_recon_blocks(self):
        self.now += timedelta(minutes=1)
        with self.assertRaisesRegex(PracticeBlocked, "RECONCILIATION_STALE"):
            self.buy()

    def test_stale_quote_blocks(self):
        quote = self.broker.quote(); quote["captured_at"] = stamp(self.now - timedelta(minutes=1))
        with self.assertRaisesRegex(PracticeBlocked, "STALE"):
            self.guard.submit(self.broker, self.proposal, quote, approval_path=self.approval, qty=1)

    def test_duplicate_and_pending_exposure_block(self):
        self.buy()
        self.guard.reconcile(self.broker.snapshot())
        with self.assertRaisesRegex(PracticeBlocked, "OPEN_ORDER"):
            self.buy()
        self.assertEqual(self.broker.calls, 1)

    def test_restart_keeps_orders_budget_and_counters(self):
        self.buy(); self.broker.fill(0, 1, 700, .99)
        self.guard.reconcile(self.broker.snapshot())
        self.guard.__exit__(None, None, None); self.guard = self.open_guard()
        self.assertEqual(self.guard.reconcile(self.broker.snapshot())["verdict"], "CLEAN")
        self.assertAlmostEqual(self.guard._get("cash"), 99299.01)
        with self.assertRaisesRegex(PracticeBlocked, "MAX_ENTRIES"):
            self.buy()
        self.assertEqual(self.broker.calls, 1)

    def test_timeout_after_acceptance_never_retried(self):
        self.broker.timeout = True
        self.assertEqual(self.buy()["status"], "UNKNOWN")
        with self.assertRaises(PracticeBlocked):
            self.buy()
        self.assertEqual(self.guard.reconcile(self.broker.snapshot())["verdict"], "CLEAN")
        self.assertEqual(self.guard.db.execute("SELECT status FROM orders").fetchone()[0], "SUBMITTED")
        self.assertEqual(self.broker.calls, 1)

    def test_unknown_missing_at_broker_remains_blocked(self):
        self.broker.timeout = True; self.buy(); self.broker.snap["orders"] = []
        self.assertEqual(self.guard.reconcile(self.broker.snapshot())["verdict"], "MISMATCH")
        with self.assertRaises(PracticeBlocked): self.buy()
        self.assertEqual(self.broker.calls, 1)

    def test_process_lock_and_restart_release(self):
        with self.assertRaisesRegex(PracticeBlocked, "EXECUTION_ALREADY_RUNNING"):
            self.open_guard()
        record = json.loads(next((self.path / "runs").glob("*.json")).read_text())
        self.assertEqual(record["status"], "FAILED")
        self.assertEqual(record["reason_codes"], ["EXECUTION_ALREADY_RUNNING"])
        self.guard.__exit__(None, None, None)
        self.guard = self.open_guard()

    def test_untracked_order_blocks(self):
        self.buy(); self.broker.snap["orders"][0]["cid"] = "external"
        self.assertEqual(self.guard.reconcile(self.broker.snapshot())["verdict"], "MISMATCH")

    def test_cash_drift_blocks(self):
        self.broker.snap["cash"] -= 5
        recon = self.guard.reconcile(self.broker.snapshot())
        self.assertIn("CASH_OR_FEES_MISMATCH", recon["problems"])

    def test_partial_updates_and_repeated_snapshots(self):
        self.buy()
        with self.guard.db:
            self.guard.db.execute("UPDATE orders SET qty=4")
        self.broker.snap["orders"][0]["qty"] = 4
        self.broker.fill(0, 1, 700., .1)
        self.assertEqual(self.guard.reconcile(self.broker.snapshot())["verdict"], "CLEAN")
        self.broker.fill(0, 3, 699., .2)
        self.assertEqual(self.guard.reconcile(self.broker.snapshot())["verdict"], "CLEAN")
        self.assertEqual(self.guard.db.execute("SELECT qty FROM positions").fetchone()[0], 3)
        self.assertAlmostEqual(self.guard._get("cash"), 100000 - 2097 - .2)
        before = self.guard._get("cash")
        self.guard.reconcile(self.broker.snapshot())
        self.assertEqual(before, self.guard._get("cash"))
        self.broker.fill(0, 3, 699., .2, status="CANCELED")
        self.assertEqual(self.guard.reconcile(self.broker.snapshot())["verdict"], "CLEAN")
        self.assertEqual(self.guard.db.execute("SELECT qty FROM positions").fetchone()[0], 3)

    def test_flatten_uses_configured_policy_time(self):
        self.buy(); self.broker.fill(0, 1, 700.)
        self.policy["strategy"]["flat_by_et"] = "10:00"
        self.guard.reconcile(self.broker.snapshot())
        self.assertEqual(self.guard.exit_reason(self.broker.quote()), "SESSION_FLATTEN")

    def test_exit_during_loss_halt_and_kill_switch(self):
        self.buy(); self.broker.fill(0, 1, 700.)
        self.guard.reconcile(self.broker.snapshot())
        with self.guard.db:
            self.guard._set("day_start_equity", 102000.)
        self.policy["kill_switch"] = True
        self.assertEqual(self.guard.exit_reason(self.broker.quote()), "KILL_SWITCH_EXIT")
        self.guard.submit(self.broker, self.proposal, self.broker.quote(), approval_path=self.approval, side="SELL")
        self.assertEqual(self.broker.calls, 2)

    def test_exit_no_scout_or_brief_dependency(self):
        self.buy(); self.broker.fill(0, 1, 700.)
        self.now += timedelta(seconds=61)
        def failing_scout(*args): raise AssertionError("Scout must not be needed for exit")
        result = self.guard.cycle(self.broker, failing_scout)
        self.assertEqual(result["status"], "SHADOW_EXIT")

    def strategy_bars(self, close=702.):
        start = self.now.replace(hour=14, minute=30, second=0, microsecond=0)
        count = int((self.now - start).total_seconds() // 300)
        bars = [Bar(ts=(start + timedelta(minutes=5 * i)).isoformat(),
                    open=700, high=701, low=699, close=700, volume=1000)
                for i in range(3)]
        bars.extend(Bar(ts=(start + timedelta(minutes=5 * i)).isoformat(),
                        open=702, high=703, low=min(701.5, close),
                        close=close if i == count - 1 else 702, volume=2000)
                    for i in range(3, count))
        return bars

    def strategy_buy(self):
        self.broker.quote = Mock(side_effect=lambda symbol="SPY": {
            "symbol": symbol, "bid": 702., "ask": 702., "captured_at": stamp(self.now)})
        bars = self.strategy_bars()
        proposal = build_proposal(bars, self.policy, self.now)
        approval = json.loads(self.approval.read_text())
        approval.update(purpose="strategy", max_entry_limit=703., stop=proposal["stop"], target=proposal["target"])
        self.approval.write_text(json.dumps(approval))
        self.guard.submit(self.broker, proposal, self.broker.quote(),
                          bars=bars, approval_path=self.approval, qty=1)
        self.broker.fill(0, 1, 702., .99)

    def test_failed_breakout_exit_after_entry_window_without_scout(self):
        self.strategy_buy()
        self.now += timedelta(hours=2)
        self.broker.bars = Mock(return_value=self.strategy_bars(close=700.8))
        scout = Mock(side_effect=AssertionError("No Scout needed for exit"))
        result = self.guard.cycle(self.broker, scout, approval_path=self.approval, execute=True)
        self.assertEqual(result["status"], "SUBMITTED")
        self.assertEqual(self.broker.snap["orders"][-1]["side"], "SELL")
        self.assertEqual(self.guard.db.execute(
            "SELECT code FROM decisions WHERE event='EXIT_DECISION' ORDER BY seq DESC LIMIT 1").fetchone()[0],
            "FAILED_BREAKOUT")
        scout.assert_not_called()
        self.broker.fill(1, 1, 702., 1.)
        self.assertEqual(self.guard.reconcile(self.broker.snapshot())["verdict"], "CLEAN")
        self.assertFalse(list(self.guard.db.execute("SELECT * FROM positions")))

    def test_incomplete_failed_breakout_bar_does_not_exit(self):
        self.strategy_buy()
        self.now += timedelta(minutes=1)
        bars = self.strategy_bars()
        bars.append(Bar(ts=self.now.replace(minute=0).isoformat(),
                        open=702, high=703, low=700.8, close=700.8, volume=2000))
        self.broker.bars = Mock(return_value=bars)
        scout = Mock(side_effect=AssertionError("No Scout needed while holding"))
        self.assertEqual(self.guard.cycle(self.broker, scout)["status"], "HOLD")
        self.assertEqual(self.broker.calls, 1)
        scout.assert_not_called()

    def test_stale_bars_do_not_report_healthy_hold(self):
        self.strategy_buy()
        self.broker.bars = Mock(return_value=self.strategy_bars())
        self.now += timedelta(minutes=10)
        result = self.guard.cycle(self.broker, Mock())
        self.assertEqual(result, {"status": "BLOCKED", "reason": "STALE_BARS"})
        self.assertEqual(self.broker.calls, 1)

    def test_price_stop_does_not_wait_for_bar_fetch(self):
        self.strategy_buy()
        self.broker.bars = Mock(side_effect=AssertionError("Stop must precede bar fetch"))
        self.broker.quote = Mock(return_value={
            "symbol": "SPY", "bid": 700., "ask": 700.02, "captured_at": stamp(self.now)})
        result = self.guard.cycle(self.broker, Mock())
        self.assertEqual(result, {"status": "SHADOW_EXIT", "reason": "STOP", "symbol": "SPY"})
        self.broker.bars.assert_not_called()

    def test_changed_broker_order_id_blocks(self):
        self.buy()
        self.broker.snap["orders"][0]["broker_order_id"] = "different"
        result = self.guard.reconcile(self.broker.snapshot())
        self.assertEqual(result["verdict"], "UNVERIFIED")
        self.assertIn("BROKER_ORDER_ID_CHANGED", result["problems"])

    def test_account_rebinding_with_same_last_four_blocks(self):
        self.cfg.accounts["accounts"]["paper_test"]["account_id"] = "DIFFERENT-6810"
        with self.assertRaisesRegex(PracticeBlocked, "ACCOUNT_BINDING_CHANGED"):
            self.buy()
        self.assertEqual(self.broker.calls, 0)

    def test_unexplained_buying_power_change_blocks(self):
        self.broker.snap["free_cash"] *= .8
        result = self.guard.reconcile(self.broker.snapshot())
        self.assertIn("BUYING_POWER_MISMATCH", result["problems"])
        with self.assertRaisesRegex(PracticeBlocked, "RECONCILIATION_REQUIRED"):
            self.buy()

    def test_failed_initialization_records_failure_and_releases_lock(self):
        self.guard.__exit__(None, None, None)
        account_id = self.cfg.accounts["accounts"]["paper_test"]["account_id"]
        self.cfg.accounts["accounts"]["paper_test"]["account_id"] = "DIFFERENT-6810"
        with self.assertRaisesRegex(PracticeBlocked, "ACCOUNT_BINDING_CHANGED"):
            self.open_guard()
        records = [json.loads(p.read_text()) for p in (self.path / "runs").glob("*.json")]
        failed = [r for r in records if r["status"] == "FAILED"]
        self.assertEqual(len(failed), 1)
        self.assertIn("ACCOUNT_BINDING_CHANGED", failed[0]["reason_codes"])
        self.cfg.accounts["accounts"]["paper_test"]["account_id"] = account_id
        self.guard = self.open_guard()

    def fresh_day_approval(self):
        approved = json.loads(self.approval.read_text())
        approved.update(run_id=stamp(self.now), valid_from=stamp(self.now - timedelta(minutes=1)),
                        valid_until=stamp(self.now + timedelta(hours=6)))
        self.approval.write_text(json.dumps(approved))
        self.proposal.update(generated_at_utc=stamp(self.now), bar_ts=stamp(self.now))
        self.guard.reconcile(self.broker.snapshot())

    def close_trade(self, exit_price):
        self.fresh_day_approval()
        index = self.broker.calls
        self.buy()
        self.broker.fill(index, 1, 700., .99)
        self.guard.reconcile(self.broker.snapshot())
        quote = self.broker.quote()
        quote.update(bid=exit_price, ask=exit_price + .02)
        self.guard.submit(self.broker, self.proposal, quote, approval_path=self.approval, side="SELL")
        self.broker.fill(index + 1, 1, exit_price, 1.)
        self.assertEqual(self.guard.reconcile(self.broker.snapshot())["verdict"], "CLEAN")

    def test_loss_streak_includes_fees_and_survives_restart(self):
        for i in range(3):
            if i:
                self.now += timedelta(days=1)
            self.close_trade(700.)
        self.assertEqual(self.guard._state(self.broker.quote()).consecutive_losses, 3)
        self.guard.__exit__(None, None, None)
        self.guard = self.open_guard()
        self.now += timedelta(days=3)
        self.fresh_day_approval()
        with self.assertRaisesRegex(PracticeBlocked, "HALT_CONSECUTIVE_LOSSES"):
            self.buy()
        self.assertEqual(self.broker.calls, 6)

    def test_winning_closed_trade_resets_loss_streak(self):
        self.close_trade(694.)
        self.assertEqual(self.guard._state(self.broker.quote()).consecutive_losses, 1)
        self.now += timedelta(days=1)
        self.close_trade(704.)
        self.assertEqual(self.guard._state(self.broker.quote()).consecutive_losses, 0)

    def test_unknown_fees_block_without_assuming_zero(self):
        self.buy(); self.broker.fill(0, 1, 700.)
        self.broker.snap["orders"][0]["fee"] = None
        result = self.guard.reconcile(self.broker.snapshot())
        self.assertEqual(result["verdict"], "UNVERIFIED")
        self.assertIn("FEE_UNVERIFIED", result["problems"])
        with self.assertRaisesRegex(PracticeBlocked, "RECONCILIATION_REQUIRED"):
            self.guard.submit(self.broker, self.proposal, self.broker.quote(), approval_path=self.approval, side="SELL")

    def enable_fee_assumptions(self):
        self.assume_paper_fees = True
        self.guard.assume_paper_fees = True
        approved = json.loads(self.approval.read_text())
        approved["allow_estimated_fees"] = True
        self.approval.write_text(json.dumps(approved))
        original = self.broker.snapshot
        self.actual_snapshot = original
        def snapshot():
            snap = original()
            for order in snap["orders"]:
                if order["filled_qty"]:
                    order["fee"] = None
            return snap
        self.broker.snapshot = snapshot

    def estimated_roundtrip(self):
        self.buy()
        self.broker.fill(0, 1, 700., .99)
        self.broker.quote = Mock(side_effect=lambda symbol="SPY": {
            "symbol": symbol, "bid": 694., "ask": 694.02, "captured_at": stamp(self.now)})
        return self.watch(lambda: self.broker.fill(1, 1, 694., 1.),
                          execute=True, approval_path=self.approval)

    def test_estimated_fee_model_and_risk_reserve(self):
        from tea.sizing import paper_fee_reserve
        self.assertEqual(paper_fee_reserve(1, 700), 2.5)
        self.assertEqual(paper_fee_reserve(7, 730), 2.5)
        self.assertGreater(paper_fee_reserve(100, 730), 2.5)
        self.enable_fee_assumptions()
        self.policy["risk"]["per_trade_usd"] = 6
        self.proposal["stop"] = 698.5
        with self.assertRaisesRegex(PracticeBlocked, "RISK_SIZING_REJECTED"):
            self.buy()
        self.assertEqual(self.broker.calls, 0)
        self.assertEqual(self.policy["risk"]["fee_reserve_per_order_usd"], 2)

    def test_estimated_fee_flag_does_not_authorize_run(self):
        self.guard.assume_paper_fees = True
        with self.assertRaisesRegex(PracticeBlocked, "FEE_ASSUMPTION_NOT_IN_RUN_APPROVAL"):
            self.buy()
        self.assertEqual(self.broker.calls, 0)

    def test_estimated_fee_mode_keeps_trading_and_kill_switch_checks(self):
        self.enable_fee_assumptions()
        self.cfg.risk["trading_enabled"] = False
        with self.assertRaisesRegex(PracticeBlocked, "TRADING_DISABLED"):
            self.buy()
        self.cfg.risk["trading_enabled"] = True
        self.policy["kill_switch"] = True
        with self.assertRaisesRegex(PracticeBlocked, "KILL_SWITCH"):
            self.buy()
        self.assertEqual(self.broker.calls, 0)

    def test_estimated_fee_mode_keeps_account_binding(self):
        self.enable_fee_assumptions()
        snap = self.broker.snapshot()
        snap["simulated"] = False
        self.assertEqual(self.guard.reconcile(snap)["verdict"], "UNVERIFIED")
        with self.assertRaisesRegex(PracticeBlocked, "RECONCILIATION_REQUIRED"):
            self.buy()
        self.assertEqual(self.broker.calls, 0)

    def test_estimated_fee_stop_fill_flat_and_explicit_accounting(self):
        self.enable_fee_assumptions()
        self.assertEqual(self.estimated_roundtrip()["status"], "FLAT")
        self.assertEqual(self.broker.calls, 2)
        self.assertAlmostEqual(self.guard._get("cash"), 99989.)
        recon = self.guard._get("reconciliation")
        self.assertEqual(recon["verdict"], "ESTIMATED_FEES")
        self.assertEqual(recon["cash_implied_batches"][0]["cash_implied_total_fee"], 1.99)
        self.assertEqual([r[0] for r in self.guard.db.execute("SELECT fee FROM orders")], [2.5, 2.5])
        again = self.guard.reconcile(self.broker.snapshot())
        self.assertEqual(again["cash_variance"], 0)
        self.assertEqual(again["unsettled_fee_allowance"], 0)
        self.assertEqual(len(again["cash_implied_batches"]), 1)
        state = monitor_snapshot(self.path / "practice.db")
        self.assertEqual(state["pnl_basis"], "ESTIMATED_FEES")
        self.assertEqual({o["fee_source"] for o in state["orders"]}, {"ESTIMATED"})
        self.assertNotIn(fingerprint(self.cfg), json.dumps(state))

    def test_estimated_fee_batch_cannot_hide_later_cash_drift(self):
        self.enable_fee_assumptions()
        self.estimated_roundtrip()
        for drift in (-.05, .05):
            snap = self.broker.snapshot()
            snap["cash"] += drift
            result = self.guard.reconcile(snap)
            self.assertIn("CASH_OR_FEES_MISMATCH", result["problems"])
            self.assertEqual(len(self.guard._get("fee_cash_batches")), 1)

    def test_estimated_fees_do_not_allow_unbounded_cash_differences(self):
        self.enable_fee_assumptions()
        self.buy()
        self.broker.fill(0, 1, 700., 2.55)
        self.assertIn("CASH_OR_FEES_MISMATCH", self.guard.reconcile(self.broker.snapshot())["problems"])
        snap = self.broker.snapshot()
        snap["cash"] += 100
        self.assertIn("CASH_OR_FEES_MISMATCH", self.guard.reconcile(snap)["problems"])
        self.assertEqual(self.guard._get("fee_cash_batches", []), [])

    def test_estimated_fees_do_not_allow_cash_drift_without_fills(self):
        self.enable_fee_assumptions()
        self.buy()
        snap = self.broker.snapshot()
        snap["cash"] -= 1
        self.assertIn("CASH_OR_FEES_MISMATCH", self.guard.reconcile(snap)["problems"])
        self.assertEqual(self.guard._get("fee_estimates"), {})

    def test_estimated_fees_do_not_mask_position_mismatch(self):
        self.enable_fee_assumptions()
        self.buy()
        self.broker.fill(0, 1, 700., .99)
        snap = self.broker.snapshot()
        snap["positions"] = {}
        self.assertIn("POSITION_MISMATCH", self.guard.reconcile(snap)["problems"])
        self.assertEqual(self.guard._get("fee_cash_batches", []), [])

    def test_estimates_survive_restart_without_double_charging(self):
        self.enable_fee_assumptions()
        self.buy()
        self.broker.fill(0, 1, 700., .99)
        self.guard.reconcile(self.broker.snapshot())
        before = self.guard._get("cash")
        self.guard.__exit__(None, None, None)
        self.guard = self.open_guard()
        self.assertEqual(self.guard.reconcile(self.broker.snapshot())["verdict"], "ESTIMATED_FEES")
        self.assertEqual(self.guard._get("cash"), before)
        self.guard.assume_paper_fees = False
        self.assertIn("FEE_UNVERIFIED", self.guard.reconcile(self.broker.snapshot())["problems"])
        self.assertEqual(self.broker.calls, 1)

    def test_estimated_mode_never_retries_unknown_submission(self):
        self.enable_fee_assumptions()
        self.broker.timeout = True
        self.assertEqual(self.buy()["status"], "UNKNOWN")
        with self.assertRaises(PracticeBlocked):
            self.buy()
        self.broker.fill(0, 1, 700., .99)
        self.assertEqual(self.guard.reconcile(self.broker.snapshot())["verdict"], "ESTIMATED_FEES")
        self.assertEqual(self.broker.calls, 1)

    def test_unapproved_proposal_cannot_inject_fee_assumptions(self):
        self.proposal["paper_fee_assumption"] = {
            "model": "ordinary_spy_conservative_half_dollar_v1", "per_order_usd": 1000}
        self.buy()
        stored = json.loads(self.guard.db.execute("SELECT proposal FROM orders").fetchone()[0])
        self.assertNotIn("paper_fee_assumption", stored)
        self.broker.fill(0, 1, 700.)
        self.broker.snap["orders"][0]["fee"] = None
        self.guard.assume_paper_fees = True
        self.assertIn("FEE_UNVERIFIED", self.guard.reconcile(self.broker.snapshot())["problems"])

    def test_flat_estimated_batches_survive_restart(self):
        self.enable_fee_assumptions()
        self.estimated_roundtrip()
        self.guard.__exit__(None, None, None)
        self.guard = self.open_guard()
        recon = self.guard.reconcile(self.broker.snapshot())
        self.assertEqual(recon["cash_variance"], 0)
        self.assertEqual(recon["unsettled_fee_allowance"], 0)
        self.assertEqual(recon["verdict"], "ESTIMATED_FEES")

    def test_verified_fees_replace_estimates_without_inventing_allocation(self):
        self.enable_fee_assumptions()
        self.estimated_roundtrip()
        snap = self.broker.snapshot()
        snap["orders"][0]["fee"] = .99
        result = self.guard.reconcile(snap)
        self.assertEqual(result["verdict"], "ESTIMATED_FEES")
        self.assertEqual(result["cash_variance"], 0)
        self.assertEqual(self.guard.reconcile(self.actual_snapshot())["verdict"], "CLEAN")
        self.assertAlmostEqual(self.guard._get("cash"), 99992.01)
        self.assertEqual(self.guard._get("fee_estimates"), {})
        self.guard.assume_paper_fees = False
        self.assertEqual(self.guard.reconcile(self.actual_snapshot())["verdict"], "CLEAN")

    def test_verified_fee_total_must_match_cash_implied_batch(self):
        self.enable_fee_assumptions()
        self.estimated_roundtrip()
        snap = self.actual_snapshot()
        snap["orders"][1]["fee"] = 1.5
        result = self.guard.reconcile(snap)
        self.assertIn("VERIFIED_FEES_DISAGREE_WITH_CASH", result["problems"])

    def test_verified_fee_source_change_is_audited_even_when_amount_matches(self):
        self.enable_fee_assumptions()
        self.buy()
        self.broker.fill(0, 1, 700., 2.5)
        self.guard.reconcile(self.broker.snapshot())
        self.guard.reconcile(self.actual_snapshot())
        event = self.guard.db.execute("SELECT detail FROM decisions WHERE event='ORDER_STATE' ORDER BY seq DESC LIMIT 1").fetchone()
        self.assertEqual(json.loads(event[0])["fee_source"], "VERIFIED")

    def test_verified_fee_cannot_silently_downgrade_to_estimate(self):
        self.enable_fee_assumptions()
        self.buy()
        self.broker.fill(0, 1, 700., .99)
        self.guard.reconcile(self.actual_snapshot())
        result = self.guard.reconcile(self.broker.snapshot())
        self.assertIn("VERIFIED_FEE_EVIDENCE_MISSING", result["problems"])

    def test_partial_fill_estimate_is_charged_once_and_blocks_overlapping_exit(self):
        self.enable_fee_assumptions()
        self.buy()
        with self.guard.db:
            self.guard.db.execute("UPDATE orders SET qty=4")
        self.broker.snap["orders"][0]["qty"] = 4
        self.broker.fill(0, 1, 700., .1)
        self.assertEqual(self.guard.reconcile(self.broker.snapshot())["verdict"], "ESTIMATED_FEES")
        self.broker.fill(0, 3, 699., .2)
        self.assertEqual(self.guard.reconcile(self.broker.snapshot())["verdict"], "ESTIMATED_FEES")
        self.assertAlmostEqual(self.guard._get("cash"), 100000 - 2097 - 2.5)
        before = self.guard._get("cash")
        self.guard.reconcile(self.broker.snapshot())
        self.assertEqual(self.guard._get("cash"), before)
        self.policy["kill_switch"] = True
        self.assertEqual(self.watch(execute=True, approval_path=self.approval)["reason"],
                         "OPEN_ORDER_REQUIRES_RECONCILIATION_OR_CANCEL")
        self.assertEqual(self.broker.calls, 1)

    def test_new_paper_day_uses_new_fee_allowance_not_old_batch(self):
        self.enable_fee_assumptions()
        self.estimated_roundtrip()
        self.now += timedelta(days=1)
        self.fresh_day_approval()
        self.buy()
        pending = self.broker.snapshot()
        pending["cash"] -= .05
        self.assertIn("CASH_OR_FEES_MISMATCH", self.guard.reconcile(pending)["problems"])
        self.broker.fill(2, 1, 700., .99)
        result = self.guard.reconcile(self.broker.snapshot())
        self.assertEqual(result["verdict"], "ESTIMATED_FEES")
        self.assertEqual(result["unsettled_fee_allowance"], 2.5)
        self.assertAlmostEqual(result["cash_variance"], 1.51)

    def watch(self, hook=None, **options):
        start = self.now
        def wait(seconds):
            self.now += timedelta(seconds=seconds)
            if hook:
                hook()
        settings = {"supervised": True, "duration_seconds": 120, "poll_seconds": 2}
        settings.update(options)
        return self.guard.watch_exits(self.broker, monotonic=lambda: (self.now - start).total_seconds(),
                                      wait=wait, **settings)

    def test_exit_monitor_flat_never_fetches_quotes_or_enters(self):
        self.broker.quote = Mock(side_effect=AssertionError("No quote needed when flat"))
        self.broker.bars = Mock(side_effect=AssertionError("No entry research"))
        self.assertEqual(self.watch(), {"status": "FLAT", "polls": 1})
        self.assertEqual(self.broker.calls, 0)

    def test_exit_monitor_requires_supervision_and_bounded_window(self):
        self.broker.snapshot = Mock(side_effect=AssertionError("No broker access before validation"))
        for options, reason in [({"supervised": False}, "SUPERVISION_REQUIRED"),
                                ({"duration_seconds": 301}, "INVALID_MONITOR_WINDOW"),
                                ({"duration_seconds": float('nan')}, "INVALID_MONITOR_WINDOW"),
                                ({"poll_seconds": 0}, "INVALID_MONITOR_WINDOW"),
                                ({"poll_seconds": True}, "INVALID_MONITOR_WINDOW"),
                                ({"execute": True}, "HUMAN_APPROVAL_REQUIRED")]:
            with self.subTest(options=options):
                self.assertEqual(self.watch(**options)["reason"], reason)
        self.broker.snapshot.assert_not_called()

    def test_exit_monitor_shadow_stop_never_submits(self):
        self.buy(); self.broker.fill(0, 1, 700., .99)
        self.broker.quote = Mock(side_effect=lambda symbol="SPY": {
            "symbol": symbol, "bid": 694., "ask": 694.02, "captured_at": stamp(self.now)})
        self.assertEqual(self.watch(), {"status": "SHADOW_EXIT", "reason": "STOP", "symbol": "SPY", "polls": 1})
        self.assertEqual(self.broker.calls, 1)

    def test_exit_monitor_stop_fill_and_flat_reconciliation(self):
        self.buy(); self.broker.fill(0, 1, 700., .99)
        self.broker.quote = Mock(side_effect=lambda symbol="SPY": {
            "symbol": symbol, "bid": 694., "ask": 694.02, "captured_at": stamp(self.now)})
        result = self.watch(lambda: self.broker.fill(1, 1, 694., 1.),
                            execute=True, approval_path=self.approval)
        self.assertEqual(result["status"], "FLAT")
        self.assertEqual(self.broker.calls, 2)
        self.assertAlmostEqual(self.guard._get("cash"), 99992.01)
        self.assertEqual(self.guard._get("reconciliation")["verdict"], "CLEAN")
        codes = [r[0] for r in self.guard.db.execute("SELECT code FROM decisions")]
        self.assertIn("EXIT_MONITOR_POLL", codes)
        self.assertEqual(codes[-1], "EXIT_MONITOR_STOPPED")

    def test_exit_monitor_time_exit_without_scout(self):
        self.buy(); self.broker.fill(0, 1, 700.)
        result = self.watch()
        self.assertEqual(result["reason"], "TEST_TIME_EXIT")
        self.assertEqual(result["polls"], 31)
        self.assertEqual(self.broker.calls, 1)

    def test_exit_monitor_target(self):
        self.buy(); self.broker.fill(0, 1, 700.)
        self.broker.quote = Mock(side_effect=lambda symbol="SPY": {
            "symbol": symbol, "bid": 710., "ask": 710.02, "captured_at": stamp(self.now)})
        self.assertEqual(self.watch()["reason"], "TARGET")

    def test_exit_monitor_failed_breakout_without_scout(self):
        self.strategy_buy()
        self.broker.bars = Mock(return_value=self.strategy_bars(close=700.8))
        self.assertEqual(self.watch()["reason"], "FAILED_BREAKOUT")
        self.assertEqual(self.broker.calls, 1)

    def test_exit_monitor_reloads_kill_switch(self):
        self.buy(); self.broker.fill(0, 1, 700.)
        policy = copy.deepcopy(self.policy)
        policy["kill_switch"] = True
        self.guard._reload_policy = True
        with patch("tea.practice.load_policy", return_value=policy):
            self.assertEqual(self.watch()["reason"], "KILL_SWITCH_EXIT")
        self.assertFalse(self.policy["kill_switch"])

    def test_exit_monitor_disabled_trading_stops_before_poll(self):
        self.cfg.risk["trading_enabled"] = False
        result = self.watch(execute=True, approval_path=self.approval)
        self.assertEqual(result["reason"], "TRADING_DISABLED")
        self.assertEqual(result["polls"], 0)

    def test_exit_monitor_missing_fees_halt_without_retry(self):
        self.buy(); self.broker.fill(0, 1, 700.)
        self.broker.snap["orders"][0]["fee"] = None
        result = self.watch(execute=True, approval_path=self.approval)
        self.assertEqual(result["reason"], "FEE_UNVERIFIED")
        self.assertTrue(result["human_action_required"])
        self.assertEqual(self.broker.calls, 1)

    def test_exit_monitor_connection_loss_redacts_details(self):
        self.buy(); self.broker.fill(0, 1, 700.)
        self.broker.snapshot = Mock(side_effect=OSError("private diagnostic"))
        result = self.watch()
        self.assertEqual(result["reason"], "BROKER_CONNECTION_LOST")
        self.assertNotIn("private diagnostic", json.dumps(result))
        self.assertEqual(self.broker.calls, 1)

    def test_exit_monitor_stale_quote_does_not_claim_protection(self):
        self.buy(); self.broker.fill(0, 1, 700.)
        quote = self.broker.quote()
        quote["captured_at"] = stamp(self.now - timedelta(seconds=20))
        self.broker.quote = Mock(return_value=quote)
        result = self.watch()
        self.assertEqual(result["status"], "BLOCKED")
        self.assertIn("STALE", result["reason"])

    def test_exit_monitor_unknown_submission_stops_then_recovers_without_resubmit(self):
        self.buy(); self.broker.fill(0, 1, 700.)
        self.policy["kill_switch"] = True
        self.broker.timeout = True
        result = self.watch(execute=True, approval_path=self.approval)
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(self.broker.calls, 2)
        self.guard.__exit__(None, None, None); self.guard = self.open_guard()
        self.broker.timeout = False
        result = self.watch(lambda: self.broker.fill(1, 1, 700., 1.),
                            execute=True, approval_path=self.approval)
        self.assertEqual(result["status"], "FLAT")
        self.assertEqual(self.broker.calls, 2)

    def test_exit_monitor_pending_exit_deadline_never_resubmits(self):
        self.buy(); self.broker.fill(0, 1, 700.)
        self.policy["kill_switch"] = True
        result = self.watch(execute=True, approval_path=self.approval, duration_seconds=6)
        self.assertEqual(result["reason"], "MONITOR_DEADLINE_REQUIRES_REVIEW")
        self.assertEqual(self.broker.calls, 2)
        self.assertEqual(self.broker.snap["orders"][-1]["status"], "SUBMITTED")

    def test_exit_monitor_rejected_exit_stops_without_retry(self):
        self.buy(); self.broker.fill(0, 1, 700.)
        self.policy["kill_switch"] = True
        def reject():
            self.broker.snap["orders"][-1]["status"] = "REJECTED"
        result = self.watch(reject, execute=True, approval_path=self.approval)
        self.assertEqual(result["reason"], "BROKER_ORDER_REJECTED")
        self.assertEqual(self.broker.calls, 2)

    def test_exit_monitor_canceled_exit_requires_review(self):
        self.buy(); self.broker.fill(0, 1, 700.)
        self.policy["kill_switch"] = True
        def cancel():
            self.broker.snap["orders"][-1]["status"] = "CANCELED"
        result = self.watch(cancel, execute=True, approval_path=self.approval)
        self.assertEqual(result["reason"], "EXIT_ORDER_NOT_FILLED")
        self.assertEqual(self.broker.calls, 2)

    def test_exit_monitor_partial_entry_at_cutoff_escalates(self):
        self.buy()
        with self.guard.db:
            self.guard.db.execute("UPDATE orders SET qty=2")
        self.broker.snap["orders"][0]["qty"] = 2
        self.broker.fill(0, 1, 700.)
        self.now = self.now.replace(hour=20, minute=50)
        result = self.watch(execute=True, approval_path=self.approval)
        self.assertEqual(result["reason"], "OPEN_ORDER_AT_CUTOFF")
        self.assertEqual(self.broker.calls, 1)

    def test_exit_monitor_partial_entry_stop_does_not_compete_with_resting_buy(self):
        self.buy()
        with self.guard.db:
            self.guard.db.execute("UPDATE orders SET qty=2")
        self.broker.snap["orders"][0]["qty"] = 2
        self.broker.fill(0, 1, 700.)
        self.policy["kill_switch"] = True
        result = self.watch(execute=True, approval_path=self.approval)
        self.assertEqual(result["reason"], "OPEN_ORDER_REQUIRES_RECONCILIATION_OR_CANCEL")
        self.assertEqual(self.broker.calls, 1)

    def test_exit_monitor_slow_read_cannot_submit_past_deadline(self):
        self.buy(); self.broker.fill(0, 1, 700.)
        self.policy["kill_switch"] = True
        def slow_quote(symbol="SPY"):
            self.now += timedelta(seconds=10)
            return {"symbol": symbol, "bid": 700., "ask": 700.02, "captured_at": stamp(self.now)}
        self.broker.quote = slow_quote
        result = self.watch(execute=True, approval_path=self.approval, duration_seconds=6)
        self.assertEqual(result["reason"], "MONITOR_DEADLINE_REQUIRES_REVIEW")
        self.assertEqual(self.broker.calls, 1)

    def test_exit_monitor_interrupt_logs_halt(self):
        self.buy(); self.broker.fill(0, 1, 700.)
        def interrupt():
            raise KeyboardInterrupt()
        self.assertEqual(self.watch(interrupt)["reason"], "MONITOR_INTERRUPTED")

    def test_run_record_uses_guard_identity(self):
        self.guard.event("NO_TRADE", "OUTSIDE_STRATEGY_WINDOW")
        self.guard.__exit__(None, None, None)
        records = list((self.path / "runs").glob("*.json"))
        record = json.loads(records[-1].read_text())
        self.assertEqual(record["agent"], "portfolio_guard")
        self.assertEqual(record["status"], "SKIPPED")
        self.guard = self.open_guard()

    def test_monitor_does_not_create_missing_database(self):
        path = self.path / "absent.db"
        self.assertEqual(monitor_snapshot(path)["status"], "NOT_INITIALIZED")
        self.assertFalse(path.exists())

    def test_monitor_never_exposes_account_fingerprint(self):
        out = monitor_snapshot(self.path / "practice.db")
        self.assertNotIn(fingerprint(self.cfg), json.dumps(out))
        self.assertEqual(out["strategy_budget"], 100000)


class BrokerFeeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "fees.json"
        self.raw = {"order_id": "test-order", "cum_qty": 1, "avg_fill_price": 700.}
        self.record = {"filled_qty": 1, "avg_fill_price": 700., "fee": .99}

    def tearDown(self):
        self.tmp.cleanup()

    def test_fee_file_reloads_and_tracks_exact_cumulative_fill(self):
        self.path.write_text(json.dumps({"test-order": self.record}))
        broker = PracticeBroker(cfg=make_config(), verified_fees_path=self.path)
        self.assertEqual(broker._fee(broker._fees(), self.raw), .99)
        self.raw["cum_qty"] = 2
        self.assertIsNone(broker._fee(broker._fees(), self.raw))
        self.record.update(filled_qty=2, fee=1.5)
        self.path.write_text(json.dumps({"test-order": self.record}))
        self.assertEqual(broker._fee(broker._fees(), self.raw), 1.5)

    def test_missing_fee_is_unknown_not_zero_for_fills(self):
        broker = PracticeBroker(cfg=make_config())
        self.assertIsNone(broker._fee(broker._fees(), self.raw))
        self.raw.update(cum_qty=0, avg_fill_price=0.)
        self.assertEqual(broker._fee(broker._fees(), self.raw), 0.)

    def test_fee_evidence_for_wrong_fill_price_is_not_reused(self):
        broker = PracticeBroker(cfg=make_config(), verified_fees={"test-order": self.record})
        self.raw["avg_fill_price"] = 699.
        self.assertIsNone(broker._fee(broker._fees(), self.raw))

    def test_fee_evidence_rejects_nonfinite_negative_boolean_and_scalar_values(self):
        for value in [.99, {}, {**self.record, "fee": float('nan')},
                      {**self.record, "fee": -1}, {**self.record, "fee": True},
                      {**self.record, "filled_qty": 1.5}, {**self.record, "filled_qty": True},
                      {**self.record, "avg_fill_price": 0}]:
            with self.subTest(value=value):
                broker = PracticeBroker(cfg=make_config(), verified_fees={"test-order": value})
                with self.assertRaisesRegex(PracticeBlocked, "VERIFIED_FEES_INVALID"):
                    broker._fees()

    def test_fee_evidence_missing_or_malformed_file_does_not_reuse_old_values(self):
        broker = PracticeBroker(cfg=make_config(), verified_fees_path=self.path)
        with self.assertRaisesRegex(PracticeBlocked, "VERIFIED_FEES_INVALID"):
            broker._fees()
        self.path.write_text(json.dumps({"test-order": self.record}))
        self.assertEqual(broker._fee(broker._fees(), self.raw), .99)
        self.path.write_text("{")
        with self.assertRaisesRegex(PracticeBlocked, "VERIFIED_FEES_INVALID"):
            broker._fees()

    def test_snapshot_uses_verified_fee_evidence(self):
        broker = PracticeBroker(cfg=make_config(), verified_fees={"test-order": self.record})
        broker.verify_binding = Mock(return_value={"account_alias": "paper_test"})
        order = {**self.raw, "status": 4, "qty": 1, "text": "test-cid", "symbol": "SPY",
                 "side": 1, "price": 700., "create_time": 1795014000000000}
        broker._call = Mock(side_effect=[
            {}, {"data": {"orders": [order]}, "pagination": {"has_more": False}},
            {"short_mv": 0, "balance": 999299.01, "hold": 0, "total_asset": 999999.01}])
        self.assertEqual(broker.snapshot()["orders"][0]["fee"], .99)


class PracticeCommandTests(unittest.TestCase):
    def test_assumed_fee_flag_is_explicit_and_does_not_enable_execution(self):
        from tea.practice_cli import main
        with patch("tea.practice_cli.PracticeGuard") as guard_type, \
                patch("tea.practice_cli.PracticeBroker"), patch("builtins.print"):
            guard = guard_type.return_value.__enter__.return_value
            guard.watch_exits.return_value = {"status": "FLAT"}
            self.assertEqual(main(["watch-exits", "--supervised", "--assume-paper-fees"]), 0)
            self.assertTrue(guard_type.call_args.kwargs["assume_paper_fees"])
            self.assertFalse(guard.watch_exits.call_args.kwargs["execute"])
            self.assertEqual(main(["watch-exits", "--supervised"]), 0)
            self.assertFalse(guard_type.call_args.kwargs["assume_paper_fees"])

    def test_watch_defaults_to_shadow_and_passes_bounded_options(self):
        from tea.practice_cli import main
        with patch("tea.practice_cli.PracticeGuard") as guard_type, \
                patch("tea.practice_cli.PracticeBroker") as broker_type, patch("builtins.print"):
            guard = guard_type.return_value.__enter__.return_value
            guard.watch_exits.return_value = {"status": "FLAT"}
            self.assertEqual(main(["watch-exits", "--supervised"]), 0)
            self.assertFalse(guard.watch_exits.call_args.kwargs["execute"])
            self.assertEqual(guard.watch_exits.call_args.kwargs["duration_seconds"], 120)
            guard.initialize.assert_not_called()
            broker_type.return_value.snapshot.assert_not_called()

    def test_watch_block_returns_nonzero_and_fee_path_not_cached(self):
        from tea.practice_cli import main
        with patch("tea.practice_cli.PracticeGuard") as guard_type, \
                patch("tea.practice_cli.PracticeBroker") as broker_type, patch("builtins.print"):
            guard = guard_type.return_value.__enter__.return_value
            guard.watch_exits.return_value = {"status": "BLOCKED", "reason": "FEE_UNVERIFIED"}
            self.assertEqual(main(["watch-exits", "--supervised", "--verified-fees", "fees.json"]), 2)
            self.assertEqual(broker_type.call_args.kwargs["verified_fees_path"], Path("fees.json"))


class BrokerBarTests(unittest.TestCase):
    def bars(self, ends):
        broker = PracticeBroker(cfg=make_config())
        broker._call = Mock(return_value={"kline_list": [
            {"time_key": int(end.timestamp() * 1000), "open_price": 700., "high_price": 701.,
             "low_price": 699., "close_price": 700., "volume": 1000.} for end in ends]})
        return broker.bars()

    def test_period_end_labels_normalize_to_start(self):
        first_end = datetime(2026, 11, 18, 14, 35, tzinfo=timezone.utc)
        ends = [first_end + timedelta(minutes=i * 5) for i in range(78)]
        bars = self.bars(ends)
        self.assertEqual(bars[0].ts, "2026-11-18T14:30:00+00:00")
        self.assertEqual(bars[-1].ts, "2026-11-18T20:55:00+00:00")
        self.assertEqual(len(completed_session(bars, ends[-1])), 78)

    def test_forming_bar_is_not_treated_as_complete(self):
        first_end = datetime(2026, 11, 18, 14, 35, tzinfo=timezone.utc)
        ends = [first_end + timedelta(minutes=i * 5) for i in range(5)]
        bars = self.bars(ends)
        self.assertEqual(len(completed_session(bars, ends[-1] - timedelta(seconds=1))), 4)

    def test_period_end_labels_across_daylight_saving(self):
        for month, day, hour in ((10, 30, 13), (11, 2, 14)):
            with self.subTest(month=month, day=day):
                first_end = datetime(2026, month, day, hour, 35, tzinfo=timezone.utc)
                ends = [first_end + timedelta(minutes=i * 5) for i in range(4)]
                session = completed_session(self.bars(ends), ends[-1])
                self.assertEqual(session[0].ts[11:16], "09:30")
                self.assertEqual(session[-1].ts[11:16], "09:45")


class ScoutTests(unittest.TestCase):
    def setUp(self):
        self.policy = load_policy()
        self.start = datetime(2026, 11, 18, 14, 30, tzinfo=timezone.utc)
        self.bars = [Bar(ts=(self.start + timedelta(minutes=i*5)).isoformat(),
                         open=700, high=701, low=699, close=700, volume=1000)
                     for i in range(3)]
        self.bars.append(Bar(ts=(self.start + timedelta(minutes=15)).isoformat(),
                             open=700, high=703, low=700, close=702, volume=2000))
        self.now = self.start + timedelta(minutes=20)

    def test_exact_breakout_proposal(self):
        proposal = build_proposal(self.bars, self.policy, self.now)
        self.assertEqual(proposal["entry"], 702)
        self.assertEqual(proposal["stop"], 700.5)
        self.assertEqual(proposal["target"], 705.)
        self.assertTrue(proposal["evidence"]["source_bars_sha256"])

    def test_incomplete_signal_bar_not_used(self):
        with self.assertRaisesRegex(ValueError, "INCOMPLETE"):
            build_proposal(self.bars, self.policy, self.now - timedelta(seconds=1))

    def test_missing_opening_bar_rejected(self):
        with self.assertRaises(ValueError): build_proposal(self.bars[1:], self.policy, self.now)

    def test_configured_entry_window_is_not_hardcoded(self):
        self.policy["strategy"]["entry_end_et"] = "12:00"
        self.bars.extend(Bar(ts=(self.start + timedelta(minutes=i * 5)).isoformat(),
                             open=702, high=703, low=701, close=702, volume=2000)
                         for i in range(4, 20))
        self.now = self.start + timedelta(minutes=100)
        self.assertEqual(build_proposal(self.bars, self.policy, self.now)["entry"], 702)

    def test_opening_evidence_uses_configured_bar_count(self):
        self.policy["strategy"]["opening_bars"] = 4
        self.bars.append(Bar(ts=(self.start + timedelta(minutes=20)).isoformat(),
                             open=703, high=705, low=703, close=704, volume=3000))
        proposal = build_proposal(self.bars, self.policy, self.now + timedelta(minutes=5))
        self.assertEqual(proposal["opening_high"], 703)
        self.assertEqual(proposal["evidence"]["opening_mean_volume"], 1250)

    def test_outside_entry_window(self):
        with self.assertRaisesRegex(ValueError, "WINDOW"):
            build_proposal(self.bars, self.policy, self.now + timedelta(hours=2))

    def test_no_nan_market_data(self):
        from dataclasses import replace
        self.bars[-1] = replace(self.bars[-1], close=float('nan'))
        with self.assertRaisesRegex(ValueError, "BAD_BAR"):
            build_proposal(self.bars, self.policy, self.now)


if __name__ == "__main__":
    unittest.main()
