import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from tea.contracts import (AgentLock, ContractError, LockHeld, check_brief,
                           check_recon, check_signal, latest_brief,
                           load_schema, validate, write_json_atomic)


def brief(**over):
    base = {
        "schema_version": 1,
        "date": "2026-11-17",
        "generated_at_utc": "2026-11-17T14:36:00Z",
        "runtime": "qca-forward",
        "regime": "TREND",
        "ratio": 0.6,
        "atr14": 1.0,
        "opening_range": {"high": 100.6, "low": 100.0},
        "active": ["orb"],
        "universe": ["SPY", "QQQ"],
        "quote_age_max_s": 3.0,
        "verdict": "READY",
        "notes": "trend day",
    }
    base.update(over)
    return base


class BriefContractTests(unittest.TestCase):
    NOW = datetime(2026, 11, 17, 14, 40, tzinfo=timezone.utc)

    def test_valid_brief_passes(self):
        check_brief(brief(), now_utc=self.NOW, expected_date="2026-11-17")

    def test_schema_validation_direct(self):
        validate(brief(), load_schema("brief"))

    def test_missing_required_field(self):
        bad = brief()
        del bad["ratio"]
        with self.assertRaises(ContractError) as ctx:
            check_brief(bad, now_utc=self.NOW)
        self.assertIn("missing required property 'ratio'", str(ctx.exception))

    def test_bad_regime_enum(self):
        with self.assertRaises(ContractError):
            check_brief(brief(regime="SIDEWAYS"), now_utc=self.NOW)

    def test_unexpected_property_rejected(self):
        with self.assertRaises(ContractError) as ctx:
            check_brief(brief(sneaky=True), now_utc=self.NOW)
        self.assertIn("unexpected property", str(ctx.exception))

    def test_stale_brief_rejected(self):
        later = datetime(2026, 11, 17, 15, 0, tzinfo=timezone.utc)
        with self.assertRaises(ContractError) as ctx:
            check_brief(brief(), now_utc=later, max_age_minutes=10)
        self.assertIn("stale", str(ctx.exception))

    def test_future_brief_rejected(self):
        earlier = datetime(2026, 11, 17, 14, 30, tzinfo=timezone.utc)
        with self.assertRaises(ContractError):
            check_brief(brief(), now_utc=earlier)

    def test_wrong_date_rejected(self):
        with self.assertRaises(ContractError):
            check_brief(brief(date="2026-11-16"), now_utc=self.NOW, expected_date="2026-11-17")

    def test_regime_active_must_match(self):
        with self.assertRaises(ContractError) as ctx:
            check_brief(brief(regime="RANGE", active=["orb"]), now_utc=self.NOW)
        self.assertIn("requires active", str(ctx.exception))

    def test_ambiguous_must_be_blocked(self):
        with self.assertRaises(ContractError):
            check_brief(brief(regime="AMBIGUOUS", active=[], verdict="READY"), now_utc=self.NOW)
        check_brief(brief(regime="AMBIGUOUS", active=[], verdict="BLOCKED"), now_utc=self.NOW)

    def test_ready_requires_active_strategy(self):
        with self.assertRaises(ContractError):
            check_brief(brief(regime="AMBIGUOUS", active=[], verdict="READY"), now_utc=self.NOW)

    def test_opening_range_high_below_low(self):
        with self.assertRaises(ContractError):
            check_brief(brief(opening_range={"high": 99.0, "low": 100.0}),
                        now_utc=self.NOW)

    def test_ratio_must_match_range_and_atr(self):
        with self.assertRaises(ContractError) as ctx:
            check_brief(brief(ratio=0.9), now_utc=self.NOW)
        self.assertIn("ratio inconsistent", str(ctx.exception))


class ReconContractTests(unittest.TestCase):
    def base(self, **over):
        obj = {
            "schema_version": 1,
            "date": "2026-11-17",
            "generated_at_utc": "2026-11-17T21:10:00Z",
            "account_alias": "paper_test",
            "account_id_last4": "0001",
            "problems": [],
            "positions": {},
            "open_orders_count": 0,
            "verdict": "CLEAN",
        }
        obj.update(over)
        return obj

    def test_clean_passes(self):
        check_recon(self.base())

    def test_clean_with_problems_rejected(self):
        with self.assertRaises(ContractError):
            check_recon(self.base(problems=["POSITION_MISMATCH SPY: 0 vs 5"]))

    def test_mismatch_without_problems_rejected(self):
        with self.assertRaises(ContractError):
            check_recon(self.base(verdict="MISMATCH"))

    def test_last4_length_enforced(self):
        with self.assertRaises(ContractError):
            check_recon(self.base(account_id_last4="00010"))

    def test_negative_open_orders_rejected(self):
        with self.assertRaises(ContractError):
            check_recon(self.base(open_orders_count=-1))


class SignalContractTests(unittest.TestCase):
    def base(self, **over):
        obj = {
            "schema_version": 1,
            "ts_utc": "2026-11-17T14:45:00Z",
            "agent": "portfolio_guard",
            "event": "NO_TRADE",
            "symbol": "SPY",
            "regime": "TREND",
            "strategy": "orb",
            "codes": ["NO_BREAKOUT"],
        }
        obj.update(over)
        return obj

    def test_no_trade_passes(self):
        check_signal(self.base())

    def test_submitted_requires_client_order_id(self):
        with self.assertRaises(ContractError) as ctx:
            check_signal(self.base(event="ORDER_SUBMITTED", qty=3, limit_price=100.0))
        self.assertIn("client_order_id", str(ctx.exception))

    def test_submitted_requires_positive_qty(self):
        with self.assertRaises(ContractError):
            check_signal(self.base(event="ORDER_SUBMITTED", qty=0, limit_price=100.0,
                                   client_order_id="coid_" + "a" * 24))

    def test_ambiguous_cannot_submit(self):
        with self.assertRaises(ContractError):
            check_signal(self.base(regime="AMBIGUOUS", event="ORDER_SUBMITTED", qty=1,
                                   limit_price=100.0, client_order_id="coid_" + "a" * 24))

    def test_bad_code_shape(self):
        with self.assertRaises(ContractError):
            check_signal(self.base(codes=["lower case"]))

    def test_empty_codes_rejected(self):
        with self.assertRaises(ContractError):
            check_signal(self.base(codes=[]))


class FileAndLockTests(unittest.TestCase):
    def test_write_json_atomic_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "sub" / "x.json"
            write_json_atomic(path, brief())
            self.assertEqual(json.loads(path.read_text())["regime"], "TREND")
            self.assertEqual(list(Path(d).rglob("*.tmp")), [])

    def test_latest_brief_conflict_is_an_error(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            with self.assertRaises(ContractError):
                latest_brief(d, "2026-11-17")
            write_json_atomic(d / "2026-11-17-brief.json", brief())
            self.assertEqual(latest_brief(d, "2026-11-17").name, "2026-11-17-brief.json")
            write_json_atomic(d / "2026-11-17-brief-2.json", brief())
            with self.assertRaises(ContractError) as ctx:
                latest_brief(d, "2026-11-17")
            self.assertIn("conflicting briefs", str(ctx.exception))

    def test_lock_excludes_and_releases(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "a2.lock"
            with AgentLock(path, clock=lambda: 100.0):
                with self.assertRaises(LockHeld):
                    with AgentLock(path, clock=lambda: 110.0):
                        pass
            with AgentLock(path):
                pass
            self.assertFalse(path.exists())

    def test_lock_does_not_steal_stale_lock(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "a2.lock"
            path.write_text("999 0\n")
            with self.assertRaises(LockHeld):
                with AgentLock(path, ttl_seconds=1, clock=lambda: 10_000.0):
                    pass


if __name__ == "__main__":
    unittest.main()
