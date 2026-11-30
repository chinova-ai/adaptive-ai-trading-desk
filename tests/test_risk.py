import unittest

from _helpers import make_config
from tea.models import OrderIntent, PortfolioState, Position
from tea.risk import RiskEngine
from tea.sizing import position_size


def flat_state(**kw) -> PortfolioState:
    base = dict(equity=100_000.0, cash=100_000.0, orders_today=0,
                consecutive_losses=0, quote_age_s=1.0)
    base.update(kw)
    return PortfolioState(**base)


class RiskTests(unittest.TestCase):
    def setUp(self):
        self.cfg = make_config()
        self.engine = RiskEngine(self.cfg)

    def test_clean_order_passes(self):
        d = self.engine.pre_trade(OrderIntent("paper_test", "SPY", "BUY", 20, 100.0), flat_state())
        self.assertTrue(d.ok, d.codes)
        self.assertEqual(d.codes, [])

    def test_daily_loss_halt(self):
        st = flat_state(equity=96_900.0, cash=96_900.0, day_start_equity=100_000.0)
        d = self.engine.pre_trade(OrderIntent("paper_test", "SPY", "BUY", 5, 100.0), st)
        self.assertIn("HALT_DAILY_LOSS", d.codes)
        self.assertFalse(d.ok)

    def test_drawdown_halt(self):
        st = flat_state(equity=91_000.0, cash=91_000.0, peak_equity=100_000.0)
        d = self.engine.pre_trade(OrderIntent("paper_test", "SPY", "BUY", 5, 100.0), st)
        self.assertIn("HALT_DRAWDOWN", d.codes)

    def test_consecutive_loss_halt(self):
        st = flat_state(consecutive_losses=3)
        d = self.engine.pre_trade(OrderIntent("paper_test", "SPY", "BUY", 5, 100.0), st)
        self.assertIn("HALT_CONSECUTIVE_LOSSES", d.codes)

    def test_stale_data_halt(self):
        st = flat_state(quote_age_s=500.0)
        d = self.engine.pre_trade(OrderIntent("paper_test", "SPY", "BUY", 5, 100.0), st)
        self.assertIn("HALT_STALE_DATA", d.codes)

    def test_max_orders_per_day(self):
        st = flat_state(orders_today=20)
        d = self.engine.pre_trade(OrderIntent("paper_test", "SPY", "BUY", 5, 100.0), st)
        self.assertIn("MAX_ORDERS_PER_DAY", d.codes)

    def test_max_position_pct(self):
        st = flat_state(cash=0.0, positions={"SPY": Position("SPY", 340, 100.0, 100.0)})
        # existing 34,000 + new 2,000 = 36,000 > 35% of 100k
        d = self.engine.pre_trade(OrderIntent("paper_test", "SPY", "BUY", 20, 100.0), st)
        self.assertIn("MAX_POSITION_PCT", d.codes)

    def test_max_gross_exposure(self):
        positions = {f"S{i}": Position(f"S{i}", 142, 100.0, 100.0) for i in range(5)}
        st = flat_state(cash=40_000.0, positions=positions)  # gross 71k already
        d = self.engine.pre_trade(OrderIntent("paper_test", "SPY", "BUY", 5, 100.0), st)
        self.assertIn("MAX_GROSS_EXPOSURE", d.codes)

    def test_max_open_positions(self):
        positions = {f"S{i}": Position(f"S{i}", 10, 100.0, 100.0) for i in range(5)}
        st = flat_state(cash=95_000.0, positions=positions)
        d = self.engine.pre_trade(OrderIntent("paper_test", "SPY", "BUY", 5, 100.0), st)
        self.assertIn("MAX_OPEN_POSITIONS", d.codes)

    def test_no_short_without_position(self):
        d = self.engine.pre_trade(OrderIntent("paper_test", "SPY", "SELL", 10, 100.0), flat_state())
        self.assertIn("NO_SHORT_SELL", d.codes)
        self.assertIn("NO_POSITION_TO_SELL", d.codes)

    def test_reducing_sell_allowed(self):
        st = flat_state(cash=0.0, positions={"SPY": Position("SPY", 10, 100.0, 100.0)})
        d = self.engine.pre_trade(OrderIntent("paper_test", "SPY", "SELL", 10, 100.0), st)
        self.assertTrue(d.ok, d.codes)

    def test_max_entries_per_symbol_per_day(self):
        st = flat_state(entries_today_by_symbol={"SPY": 1})
        d = self.engine.pre_trade(OrderIntent("paper_test", "SPY", "BUY", 5, 100.0), st)
        self.assertIn("MAX_ENTRIES_PER_SYMBOL", d.codes)

    def test_symbol_notional_cap(self):
        cfg = make_config()
        engine = RiskEngine(cfg)
        # Decision 0023: flat 30,000 per-symbol cap; 320 x 100 = 32,000
        d = engine.pre_trade(OrderIntent("paper_test", "NVDA", "BUY", 320, 100.0), flat_state())
        self.assertIn("ABOVE_SYMBOL_NOTIONAL", d.codes)

    def test_tier_caps_scale_with_equity(self):
        # Decision 0023 replaces the tiered caps with a flat 30,000 cap.
        for sym, price in (("SPY", 100.0), ("QQQ", 100.0), ("AAPL", 100.0),
                           ("NVDA", 100.0), ("TSLA", 50.0)):
            qty = self.engine.max_qty_for(sym, price, flat_state())
            self.assertEqual(qty * price, 30_000, sym)

    def test_order_above_global_notional_cap(self):
        d = self.engine.pre_trade(OrderIntent("paper_test", "SPY", "BUY", 400, 100.0), flat_state())
        self.assertIn("ABOVE_MAX_ORDER_NOTIONAL", d.codes)

    def test_live_calibration(self):
        # Human-approved values (decision 0018 competition momentum mode): 100k competition account.
        orders = self.cfg.risk["orders"]
        self.assertEqual(float(orders["max_order_notional_usd"]), 35_000.0)
        self.assertEqual(float(orders["min_order_notional_usd"]), 500.0)
        self.assertEqual(int(self.cfg.risk["exposure"]["max_open_positions"]), 2)

    def test_exits_allowed_during_loss_halt(self):
        st = flat_state(equity=98_900.0, day_start_equity=100_000.0)
        self.assertTrue(self.engine.exit_allowed(st).ok)

    def test_exits_blocked_on_stale_data(self):
        st = flat_state(quote_age_s=500.0)
        self.assertFalse(self.engine.exit_allowed(st).ok)


class SizingTests(unittest.TestCase):
    def setUp(self):
        self.cfg = make_config()

    def test_risk_budget_caps_size(self):
        qty, detail = position_size(self.cfg, flat_state(), symbol="SPY", entry=100.0, stop=99.0)
        # risk budget 1500 / 1.00 per share = 1500 sh, capped by decision 0023's
        # flat 30,000 per-symbol notional -> 300 sh
        self.assertEqual(qty, 300)
        self.assertLessEqual(qty * 100.0, 30_000.0)
        self.assertEqual(detail["why"], "OK")

    def test_stop_above_entry_rejected(self):
        qty, detail = position_size(self.cfg, flat_state(), symbol="SPY", entry=100.0, stop=101.0)
        self.assertEqual(qty, 0)
        self.assertEqual(detail["why"], "STOP_ABOVE_ENTRY")

    def test_wide_stop_rejected(self):
        qty, detail = position_size(self.cfg, flat_state(), symbol="SPY", entry=100.0, stop=90.0)
        self.assertEqual(qty, 0)
        self.assertEqual(detail["why"], "STOP_TOO_WIDE_GT_5PCT")

    def test_insufficient_cash(self):
        st = flat_state(equity=100_000.0, cash=500.0)
        qty, detail = position_size(self.cfg, st, symbol="SPY", entry=100.0, stop=99.5)
        # per-share risk 0.5 → raw 500 → notional 50k capped to 20sh, but cash only 500
        self.assertEqual(qty, 5)
        self.assertLessEqual(qty * 100.0, 500.0)


if __name__ == "__main__":
    unittest.main()
