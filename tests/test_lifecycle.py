"""Paper-trade lifecycle drill, run entirely against the local simulator.

This is the rehearsal for docs/04-paper-lifecycle-test.md. It proves the state
machine and safeguards work before anything touches the real connector.
"""
import json
import tempfile
import unittest
from pathlib import Path

from _helpers import make_config
from tea.broker.paper_broker import PaperBroker
from tea.execution import OrderPipeline
from tea.ledger import AuditLog, IdempotencyStore, OrderBook, reconcile
from tea.models import OrderIntent, PortfolioState


class LifecycleTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.cfg = make_config()
        self.broker = PaperBroker(cash=100_000.0)
        self.book = OrderBook()
        self.pipeline = OrderPipeline(
            self.cfg,
            idempotency=IdempotencyStore(self.dir / "idem.json", clock=lambda: 0.0),
            audit=AuditLog(self.dir / "audit", clock=lambda: "2026-11-16T15:00:00.000000Z"),
            book=self.book,
        )
        self.state = PortfolioState(equity=100_000.0, cash=100_000.0, quote_age_s=1.0)
        self.intent = OrderIntent("paper_test", "SPY", "BUY", 20, 100.0,
                                  strategy="orb", bar_ts="2026-11-16T10:00")

    def tearDown(self):
        self.tmp.cleanup()

    def test_full_fill_lifecycle_and_reconcile(self):
        d = self.pipeline.propose(self.intent, self.state)
        self.assertTrue(d.approved, d.codes)
        status = self.pipeline.execute(d, self.broker)
        self.assertEqual(status["status"], "SUBMITTED")

        self.broker.fill(d.client_order_id, 20, 100.0)
        synced = self.pipeline.announce_fill(d.client_order_id, self.broker)
        self.assertEqual(synced["status"], "FILLED")
        self.assertEqual(synced["filled_qty"], 20)

        problems = reconcile(self.book, self.broker.positions(), self.broker.open_orders())
        self.assertEqual(problems, [])
        self.assertEqual(self.pipeline.idem.get(d.client_order_id)["status"], "FILLED")

    def test_partial_then_complete(self):
        d = self.pipeline.propose(self.intent, self.state)
        self.pipeline.execute(d, self.broker)

        self.broker.fill(d.client_order_id, 5, 100.0)
        self.assertEqual(self.pipeline.announce_fill(d.client_order_id, self.broker)["status"], "PARTIAL")
        self.assertEqual(self.book.get(d.client_order_id).remaining, 15)

        self.broker.fill(d.client_order_id, 15, 100.0)
        self.assertEqual(self.pipeline.announce_fill(d.client_order_id, self.broker)["status"], "FILLED")
        self.assertEqual(reconcile(self.book, self.broker.positions(), self.broker.open_orders()), [])

    def test_cancel_after_partial_leaves_residual_position_and_is_visible(self):
        d = self.pipeline.propose(self.intent, self.state)
        self.pipeline.execute(d, self.broker)
        self.broker.fill(d.client_order_id, 5, 100.0)
        self.pipeline.announce_fill(d.client_order_id, self.broker)
        self.broker.cancel(d.client_order_id)
        self.pipeline.announce_fill(d.client_order_id, self.broker)

        self.assertEqual(self.book.get(d.client_order_id).status, "CANCELED")
        # residual 5-share long must still reconcile; nothing hidden
        self.assertEqual(reconcile(self.book, self.broker.positions(), self.broker.open_orders()), [])
        self.assertEqual(self.broker.positions(), {"SPY": 5})

    def test_duplicate_intent_is_blocked(self):
        d1 = self.pipeline.propose(self.intent, self.state)
        self.assertTrue(d1.approved)
        self.pipeline.execute(d1, self.broker)

        d2 = self.pipeline.propose(self.intent, self.state)
        self.assertFalse(d2.approved)
        self.assertIn("DUPLICATE_ORDER", d2.codes)
        self.assertEqual(d2.client_order_id, d1.client_order_id)

    def test_duplicate_survives_restart(self):
        d1 = self.pipeline.propose(self.intent, self.state)
        self.pipeline.execute(d1, self.broker)

        restarted = OrderPipeline(
            self.cfg,
            idempotency=IdempotencyStore(self.dir / "idem.json", clock=lambda: 0.0),
            audit=AuditLog(self.dir / "audit", clock=lambda: "2026-11-16T15:05:00.000000Z"),
        )
        d2 = restarted.propose(self.intent, self.state)
        self.assertFalse(d2.approved)
        self.assertIn("DUPLICATE_ORDER", d2.codes)

    def test_wrong_account_cannot_execute(self):
        bad = OrderIntent("live_do_not_touch", "SPY", "BUY", 10, 100.0,
                          strategy="orb", bar_ts="2026-11-16T10:00")
        d = self.pipeline.propose(bad, self.state)
        self.assertFalse(d.approved)
        self.assertIn("LIVE_ACCOUNT_DENIED", d.codes)
        with self.assertRaises(PermissionError):
            self.pipeline.execute(d, self.broker)

    def test_unapproved_decision_cannot_execute(self):
        d = self.pipeline.propose(OrderIntent("paper_test", "GME", "BUY", 5, 20.0), self.state)
        self.assertFalse(d.approved)
        with self.assertRaises(PermissionError):
            self.pipeline.execute(d, self.broker)

    def test_trading_disabled_refuses(self):
        cfg = make_config(trading_enabled=False)
        pipe = OrderPipeline(cfg,
                             idempotency=IdempotencyStore(self.dir / "idem2.json"),
                             audit=AuditLog(self.dir / "audit2"))
        d = pipe.propose(self.intent, self.state)
        self.assertFalse(d.approved)
        self.assertIn("TRADING_DISABLED", d.codes)

    def test_audit_trail_has_submit_and_state_records(self):
        d = self.pipeline.propose(self.intent, self.state)
        self.pipeline.execute(d, self.broker)
        self.broker.fill(d.client_order_id, 20, 100.0)
        self.pipeline.announce_fill(d.client_order_id, self.broker)
        events = [json.loads(line)["event"]
                  for line in (self.dir / "audit" / "2026-11-16.jsonl").read_text().splitlines()]
        self.assertIn("ORDER_SUBMITTED", events)
        self.assertIn("ORDER_STATE", events)


if __name__ == "__main__":
    unittest.main()
