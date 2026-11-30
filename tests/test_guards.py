import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from _helpers import make_config
from tea.config import Config, ConfigError
from tea.guard import AccountGuard, GuardError, InstrumentGuard, PreTradeGuard
from tea.models import OrderIntent, PortfolioState

ET = ZoneInfo("America/New_York")
MATCH_TIME = datetime(2026, 11, 16, 10, 0, tzinfo=ET)   # Monday, inside entry window


class ConfigTests(unittest.TestCase):
    def test_repo_config_is_valid(self):
        cfg = Config.load()
        self.assertFalse(cfg.trading_enabled, "repo default must ship disabled")
        self.assertGreater(len(cfg.instruments["symbols"]), 0)

    def test_rejects_market_orders(self):
        cfg = make_config()
        bad = Config(risk={**cfg.risk, "orders": {**cfg.risk["orders"], "allow_market_orders": True}},
                     instruments=cfg.instruments, accounts=cfg.accounts, runtime=cfg.runtime)
        with self.assertRaises(ConfigError):
            bad.validate()

    def test_rejects_oversized_risk_per_trade(self):
        cfg = make_config()
        bad = Config(risk={**cfg.risk, "capital": {**cfg.risk["capital"], "risk_per_trade_pct": 5}},
                     instruments=cfg.instruments, accounts=cfg.accounts, runtime=cfg.runtime)
        with self.assertRaises(ConfigError):
            bad.validate()


class GuardTests(unittest.TestCase):
    def test_trading_disabled_blocks_everything(self):
        cfg = make_config(trading_enabled=False)
        g = PreTradeGuard(cfg)
        intent = OrderIntent("paper_test", "SPY", "BUY", 10, 500.0)
        with self.assertRaises(GuardError) as ctx:
            g.check(intent)
        self.assertEqual(ctx.exception.code, "TRADING_DISABLED")

    def test_live_account_denied(self):
        cfg = make_config()
        g = PreTradeGuard(cfg)
        with self.assertRaises(GuardError) as ctx:
            g.check(OrderIntent("live_do_not_touch", "SPY", "BUY", 10, 500.0))
        self.assertIn(ctx.exception.code, {"LIVE_ACCOUNT_DENIED", "FORBIDDEN_ACCOUNT", "NOT_SIMULATED"})

    def test_unresolved_account_blocked(self):
        cfg = make_config(resolve_accounts=False)
        g = AccountGuard(cfg)
        with self.assertRaises(GuardError) as ctx:
            g.resolve("paper_test")
        self.assertEqual(ctx.exception.code, "ACCOUNT_UNRESOLVED")

    def test_symbol_not_allowlisted(self):
        cfg = make_config()
        with self.assertRaises(GuardError) as ctx:
            InstrumentGuard(cfg).assert_allowed("GME")
        self.assertEqual(ctx.exception.code, "NOT_ALLOWLISTED")

    def test_leveraged_etf_hard_excluded(self):
        cfg = make_config()
        with self.assertRaises(GuardError) as ctx:
            InstrumentGuard(cfg).assert_allowed("TQQQ")
        self.assertEqual(ctx.exception.code, "HARD_EXCLUDED")

    def test_requires_limit_price(self):
        cfg = make_config()
        with self.assertRaises(GuardError) as ctx:
            PreTradeGuard(cfg).check(OrderIntent("paper_test", "SPY", "BUY", 10, 0.0))
        self.assertEqual(ctx.exception.code, "MISSING_LIMIT_PRICE")

    def test_market_order_rejected(self):
        cfg = make_config()
        with self.assertRaises(GuardError) as ctx:
            PreTradeGuard(cfg).check(OrderIntent("paper_test", "SPY", "BUY", 10, 500.0, order_type="MARKET"))
        self.assertEqual(ctx.exception.code, "ORDER_TYPE_DENIED")

    def test_happy_path_resolves_redacted(self):
        cfg = make_config()
        acct, meta = PreTradeGuard(cfg).check(OrderIntent("paper_test", "spy", "buy", 10, 500.0))
        self.assertTrue(acct.simulated)
        self.assertNotIn("PAPER-TEST-0001", acct.describe())
        self.assertIn("0001", acct.describe())
        self.assertEqual(meta["tier"], 1)


if __name__ == "__main__":
    unittest.main()
