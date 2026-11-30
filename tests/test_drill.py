import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from _helpers import make_config
from tea.drill import DrillError, DrillSession
from tea.models import ET

NOW = datetime(2026, 11, 17, 10, 30, tzinfo=ET)


class DrillTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.cfg = make_config()
        self.session = DrillSession.create(
            drill_id="test", account="paper_test", cash=100_000.0, path=self.dir / "session.json",
        )

    def tearDown(self):
        self.tmp.cleanup()

    def _propose(self, case, side="BUY", limit=717.01, last=731.64, now=NOW):
        return self.session.propose(self.cfg, case=case, side=side, qty=1,
                                    limit_price=limit, last_price=last,
                                    quote_age_s=3.0, now_et=now)

    def test_passive_submit_cancel_and_duplicate(self):
        out = self._propose("L1")
        self.assertTrue(out["approved"], out)
        self.assertNotIn("acc_id", out["mcp_arguments"])
        cid = out["client_order_id"]

        self.session.ack(client_order_id=cid, broker_order_id="B1", status="SUBMITTED",
                         cfg=self.cfg)
        self.assertEqual(self.session.summary()["records"][0]["status"], "SUBMITTED")

        dup = self._propose("L1")
        self.assertFalse(dup["approved"])
        self.assertIn("DUPLICATE_ORDER", dup["codes"])

        self.session.cancel_ack(client_order_id=cid, broker_order_id="B1", cfg=self.cfg)
        self.assertEqual(self.session.summary()["records"][0]["status"], "CANCELED")
        self.assertEqual(self.session.reconcile(positions={}, open_orders={}), [])

    def test_fill_and_flatten_reconcile(self):
        buy = self._propose("L4", limit=735.30)
        self.session.ack(client_order_id=buy["client_order_id"], broker_order_id="B2",
                         status="FILLED", filled_qty=1, avg_fill_price=735.30, cfg=self.cfg)
        self.assertEqual(self.session.summary()["positions"], {"SPY": 1})
        self.assertAlmostEqual(self.session.summary()["cash"], 99_264.70)
        self.assertEqual(self.session.reconcile(positions={"SPY": 1}, open_orders={}), [])
        self.assertNotEqual(self.session.reconcile(positions={"SPY": 0}, open_orders={}), [])

        sell = self._propose("L8", side="SELL", limit=724.32, last=731.50)
        self.assertTrue(sell["approved"], sell)
        self.session.ack(client_order_id=sell["client_order_id"], broker_order_id="B3",
                         status="FILLED", filled_qty=1, avg_fill_price=731.50, cfg=self.cfg)
        self.assertEqual(self.session.summary()["positions"], {})
        self.assertAlmostEqual(self.session.summary()["cash"], 99_996.20)
        self.assertEqual(self.session.reconcile(positions={}, open_orders={}), [])

    def test_order_cap(self):
        for i in range(5):
            out = self._propose(f"L1-{i}", limit=700.0 + i)
            self.assertTrue(out["approved"], out)
        with self.assertRaises(DrillError):
            self._propose("L1-over", limit=710.0)

    def test_guard_refusals_make_no_broker_call(self):
        l9 = self.session.refusal_check("L9", self.cfg)
        self.assertFalse(l9["approved"])
        self.assertIn("LIVE_ACCOUNT_DENIED", l9["codes"])
        l10 = self.session.refusal_check("L10", self.cfg)
        self.assertFalse(l10["approved"])
        self.assertIn("TRADING_DISABLED", l10["codes"])
        self.assertEqual(self.session.summary()["orders"], 0)

    def test_outside_drill_window_is_refused(self):
        with self.assertRaises(DrillError):
            self._propose("L1", now=datetime(2026, 11, 17, 9, 0, tzinfo=ET))

    def test_qty_other_than_one_is_refused(self):
        with self.assertRaises(DrillError):
            self.session.propose(self.cfg, case="L1", side="BUY", qty=2,
                                 limit_price=717.01, last_price=731.64, now_et=NOW)


if __name__ == "__main__":
    unittest.main()
