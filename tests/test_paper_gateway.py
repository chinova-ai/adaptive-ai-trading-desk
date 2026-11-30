import tempfile
import unittest
from pathlib import Path

from _helpers import make_config
from tea.broker.paper_gateway import (GatewayError, build_cancel_arguments,
                                      build_submit_request)
from tea.execution import ExecutionDecision, OrderPipeline
from tea.guard import GuardError
from tea.ledger import AuditLog, IdempotencyStore
from tea.models import OrderIntent, PortfolioState


class GatewayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.cfg = make_config()
        self.pipe = OrderPipeline(
            self.cfg,
            idempotency=IdempotencyStore(d / "idem.json"),
            audit=AuditLog(d / "audit"),
        )
        self.state = PortfolioState(equity=100_000.0, cash=100_000.0, quote_age_s=1.0)
        self.intent = OrderIntent("paper_test", "SPY", "BUY", 1, 717.01,
                                  strategy="lifecycle_drill", bar_ts="2026-11-17T10:30")

    def tearDown(self):
        self.tmp.cleanup()

    def test_builds_connector_payload_for_approved_limit(self):
        decision = self.pipe.propose(self.intent, self.state)
        req = build_submit_request(self.cfg, decision)
        self.assertEqual(req.arguments["symbol"], "US.SPY")
        self.assertEqual(req.arguments["order_type"], 1)
        self.assertEqual(req.arguments["order_side"], 1)
        self.assertEqual(req.arguments["qty"], "1")
        self.assertEqual(req.arguments["price"], "717.01")
        self.assertEqual(req.arguments["order_trade_time_type"], 1)
        self.assertEqual(req.arguments["text"], decision.client_order_id)
        self.assertEqual(req.arguments["market"], 100)
        self.assertNotIn("acc_id", req.public())

    def test_sell_maps_to_side_2(self):
        decision = self.pipe.propose(self.intent, self.state)
        decision.intent = OrderIntent("paper_test", "SPY", "SELL", 1, 730.0,
                                      strategy="lifecycle_drill", bar_ts="2026-11-17T10:30")
        req = build_submit_request(self.cfg, decision)
        self.assertEqual(req.arguments["order_side"], 2)

    def test_market_order_is_refused(self):
        decision = ExecutionDecision(True, OrderIntent(
            "paper_test", "SPY", "BUY", 1, 717.01, order_type="MARKET",
            strategy="lifecycle_drill", bar_ts="2026-11-17T10:30"),
            client_order_id="coid_test")
        with self.assertRaises(GatewayError):
            build_submit_request(self.cfg, decision)

    def test_live_account_is_refused(self):
        decision = ExecutionDecision(True, OrderIntent(
            "live_do_not_touch", "SPY", "BUY", 1, 717.01,
            strategy="lifecycle_drill", bar_ts="2026-11-17T10:30"),
            client_order_id="coid_test")
        with self.assertRaises(GuardError) as ctx:
            build_submit_request(self.cfg, decision)
        self.assertEqual(ctx.exception.code, "LIVE_ACCOUNT_DENIED")

    def test_unapproved_decision_is_refused(self):
        decision = self.pipe.propose(
            OrderIntent("paper_test", "GME", "BUY", 1, 20.0,
                        strategy="lifecycle_drill", bar_ts="2026-11-17T10:30"),
            self.state,
        )
        with self.assertRaises(GatewayError):
            build_submit_request(self.cfg, decision)

    def test_cancel_arguments(self):
        args = build_cancel_arguments("1234567890", 100, "ORDER-1")
        self.assertEqual(args, {"acc_id": "1234567890", "market": 100, "order_id": "ORDER-1"})


if __name__ == "__main__":
    unittest.main()
