import unittest

from tea.audit import build_recon


def snap(orders=None, positions=None):
    acct = {
        "alias": "competition",
        "account_id_redacted": "***9977",
        "orders": orders or [],
    }
    if positions is not None:
        acct["positions"] = positions
    return {"captured_at_utc": "2026-11-17T17:00:00Z", "accounts": [acct]}


def order(cid, status=2, filled=0, side="BUY", symbol="US.SPY"):
    return {"client_order_id": cid, "status_code": status, "filled_qty": filled,
            "side": side, "symbol": symbol}


class ReconTests(unittest.TestCase):
    def test_clean_when_open_order_matches(self):
        r = build_recon(snap([order("coid_a")], positions={}), account="competition",
                        date="2026-11-17", expect_open=["coid_a"])
        self.assertEqual(r["problems"], [])
        self.assertEqual(r["verdict"], "CLEAN")
        self.assertEqual(r["open_orders_count"], 1)

    def test_expected_order_missing_is_mismatch(self):
        r = build_recon(snap([order("coid_a", status=5)], positions={}),
                        account="competition", date="2026-11-17", expect_open=["coid_a"])
        self.assertEqual(r["verdict"], "MISMATCH")
        self.assertTrue(any("EXPECTED_OPEN_ORDER_MISSING" in p for p in r["problems"]))

    def test_untracked_order_is_mismatch(self):
        r = build_recon(snap([order("coid_x")], positions={}), account="competition",
                        date="2026-11-17", expect_open=[])
        self.assertTrue(any("UNTRACKED_OPEN_ORDER" in p for p in r["problems"]))

    def test_position_mismatch(self):
        r = build_recon(snap([order("coid_a")], positions={"SPY": 5}),
                        account="competition", date="2026-11-17", expect_open=["coid_a"])
        self.assertEqual(r["verdict"], "MISMATCH")
        self.assertTrue(any("POSITION_MISMATCH SPY" in p for p in r["problems"]))

    def test_missing_position_data_is_unverified(self):
        r = build_recon(snap([order("coid_a")]), account="competition",
                        date="2026-11-17", expect_open=["coid_a"])
        self.assertEqual(r["verdict"], "UNVERIFIED")
        self.assertIn("POSITIONS_NOT_IN_SNAPSHOT", r["problems"])


if __name__ == "__main__":
    unittest.main()
