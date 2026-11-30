import json
import tempfile
import unittest
from pathlib import Path

from tea.ledger import (AuditLog, DuplicateOrderError, IdempotencyStore, Order,
                        OrderBook, TransitionError, make_client_order_id, reconcile)


class ClientOrderIdTests(unittest.TestCase):
    def test_deterministic(self):
        a = make_client_order_id(account="paper_test", symbol="SPY", side="BUY", qty=10,
                                 limit_price=500.1234, strategy="orb", bar_ts="2026-11-16T10:00")
        b = make_client_order_id(account="paper_test", symbol="spy", side="buy", qty=10,
                                 limit_price=500.1234, strategy="orb", bar_ts="2026-11-16T10:00")
        self.assertEqual(a, b)
        self.assertTrue(a.startswith("coid_"))

    def test_changes_with_price(self):
        base = dict(account="paper_test", symbol="SPY", side="BUY", qty=10,
                    strategy="orb", bar_ts="2026-11-16T10:00")
        self.assertNotEqual(
            make_client_order_id(limit_price=500.0, **base),
            make_client_order_id(limit_price=500.01, **base),
        )


class IdempotencyTests(unittest.TestCase):
    def test_reserve_is_idempotent_and_durable(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "idem.json"
            store = IdempotencyStore(path, clock=lambda: 1000.0)
            first = store.reserve("coid_abc", {"symbol": "SPY"})
            second = store.reserve("coid_abc", {"symbol": "SPY"})
            self.assertEqual(first["created_ts"], second["created_ts"])
            self.assertEqual(len(json.loads(path.read_text())), 1)

            reopened = IdempotencyStore(path)
            self.assertIsNotNone(reopened.get("coid_abc"))
            reopened.mark("coid_abc", "SUBMITTED")
            self.assertEqual(IdempotencyStore(path).get("coid_abc")["status"], "SUBMITTED")

    def test_mark_unknown_raises(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(KeyError):
                IdempotencyStore(Path(d) / "idem.json").mark("nope", "X")


class OrderStateMachineTests(unittest.TestCase):
    def _order(self):
        return Order(client_order_id="coid_1", symbol="SPY", side="BUY", qty=100, limit_price=100.0)

    def test_partial_then_filled(self):
        o = self._order()
        o.transition("SUBMITTED")
        o.transition("PARTIAL", filled_qty=40, avg_fill_price=100.0)
        self.assertEqual(o.remaining, 60)
        o.transition("FILLED", filled_qty=100, avg_fill_price=100.0)
        self.assertFalse(o.is_open)
        with self.assertRaises(TransitionError):
            o.transition("CANCELED")

    def test_illegal_jump_rejected(self):
        with self.assertRaises(TransitionError):
            self._order().transition("FILLED", filled_qty=100)

    def test_overfill_rejected(self):
        o = self._order()
        o.transition("SUBMITTED")
        with self.assertRaises(TransitionError):
            o.transition("PARTIAL", filled_qty=150)

    def test_book_rejects_duplicate(self):
        book = OrderBook()
        book.add(self._order())
        with self.assertRaises(DuplicateOrderError):
            book.add(self._order())


class ReconcileTests(unittest.TestCase):
    def _filled(self, cid, qty=10):
        o = Order(client_order_id=cid, symbol="SPY", side="BUY", qty=qty, limit_price=100.0)
        o.transition("SUBMITTED")
        o.transition("FILLED", filled_qty=qty, avg_fill_price=100.0)
        return o

    def test_clean(self):
        book = OrderBook()
        book.add(self._filled("coid_a"))
        self.assertEqual(reconcile(book, {"SPY": 10}, {}), [])

    def test_position_mismatch(self):
        book = OrderBook()
        book.add(self._filled("coid_a"))
        problems = reconcile(book, {"SPY": 5}, {})
        self.assertTrue(any("POSITION_MISMATCH" in p for p in problems))

    def test_untracked_broker_order(self):
        book = OrderBook()
        problems = reconcile(book, {}, {"coid_ghost": {"status": "NEW", "filled_qty": 0, "qty": 10}})
        self.assertTrue(any("UNTRACKED_BROKER_ORDER" in p for p in problems))

    def test_open_order_missing_at_broker(self):
        book = OrderBook()
        o = Order(client_order_id="coid_open", symbol="SPY", side="BUY", qty=10, limit_price=100.0)
        book.add(o)
        o.transition("SUBMITTED")
        problems = reconcile(book, {}, {})
        self.assertTrue(any("OPEN_ORDER_MISSING_AT_BROKER" in p for p in problems))


class AuditLogTests(unittest.TestCase):
    def test_writes_jsonl_with_sequence(self):
        with tempfile.TemporaryDirectory() as d:
            log = AuditLog(d, clock=lambda: "2026-11-16T15:00:00.000000Z")
            log.write("DECISION", symbol="SPY", reason="ORB_BREAKOUT", qty=10)
            log.write("REJECT", code="MAX_POSITION_PCT")
            lines = (Path(d) / "2026-11-16.jsonl").read_text().strip().splitlines()
            self.assertEqual(len(lines), 2)
            self.assertEqual(json.loads(lines[1])["seq"], 2)
            self.assertEqual(json.loads(lines[0])["reason"], "ORB_BREAKOUT")


if __name__ == "__main__":
    unittest.main()
