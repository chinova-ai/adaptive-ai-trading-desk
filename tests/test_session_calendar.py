import unittest
from datetime import date, datetime

from _helpers import make_config
from tea.backtest import run as run_backtest, synthetic_session
from tea.config import Config, ConfigError
from tea.guard import PreTradeGuard
from tea.strategies import build


class SessionCalendarTests(unittest.TestCase):
    def test_normal_session_unchanged(self):
        cfg = make_config()
        t = cfg.session_times("2026-11-24")
        self.assertEqual((t.entry_start, t.entry_end, t.flat_by),
                         (9 * 60 + 45, 15 * 60 + 30, 15 * 60 + 55))
        self.assertFalse(t.early_close)

    def test_nov27_early_close(self):
        cfg = make_config()
        t = cfg.session_times(date(2026, 11, 27))
        self.assertEqual((t.entry_start, t.entry_end, t.flat_by),
                         (9 * 60 + 45, 12 * 60 + 30, 12 * 60 + 50))
        self.assertTrue(t.early_close)

    def test_datetime_input_uses_et_date(self):
        cfg = make_config()
        t = cfg.session_times(datetime(2026, 11, 27, 10, 0))
        self.assertEqual(t.flat_by, 12 * 60 + 50)

    def test_guard_applies_date(self):
        cfg = make_config()
        cfg = Config(
            risk={**cfg.risk, "session": {**cfg.risk["session"],
                                          "early_closes": {**cfg.risk["session"]["early_closes"],
                                                           "2026-12-24": "13:00"}}},
            instruments=cfg.instruments, accounts=cfg.accounts, runtime=cfg.runtime)
        g = PreTradeGuard(cfg)
        early = date(2026, 12, 24)
        self.assertTrue(g.in_entry_window(12 * 60 + 30, early))
        self.assertFalse(g.in_entry_window(12 * 60 + 31, early))
        self.assertFalse(g.must_be_flat(12 * 60 + 49, early))
        self.assertTrue(g.must_be_flat(12 * 60 + 50, early))

    def test_guard_normal_day_after_early_close_time(self):
        cfg = make_config()
        g = PreTradeGuard(cfg)
        nov24 = date(2026, 11, 24)
        self.assertTrue(g.in_entry_window(15 * 60 + 30, nov24))
        self.assertFalse(g.must_be_flat(15 * 60 + 50, nov24))

    def test_repo_config_ships_early_close(self):
        cfg = Config.load()
        self.assertEqual(cfg.risk["session"]["early_closes"]["2026-11-27"], "13:00")

    def test_nov27_blocks_new_entries(self):
        cfg = make_config()
        t = cfg.session_times(date(2026, 11, 27))
        self.assertFalse(t.entries_allowed)
        g = PreTradeGuard(cfg)
        self.assertFalse(g.in_entry_window(10 * 60, date(2026, 11, 27)))
        self.assertTrue(g.must_be_flat(12 * 60 + 50, date(2026, 11, 27)))

    def test_normal_day_allows_entries(self):
        cfg = make_config()
        self.assertTrue(cfg.session_times("2026-11-25").entries_allowed)

    def test_backtest_places_no_entries_on_blocked_day(self):
        cfg = make_config()
        res = run_backtest(cfg, build("orb"),
                           synthetic_session(day="2026-11-27", breakout=True), symbol="SPY")
        self.assertEqual(len(res.trades), 0)

    def test_rejects_malformed_no_new_entries_on(self):
        cfg = make_config()
        bad = Config(
            risk={**cfg.risk, "session": {**cfg.risk["session"],
                                          "no_new_entries_on": ["27/11/2026"]}},
            instruments=cfg.instruments, accounts=cfg.accounts, runtime=cfg.runtime)
        with self.assertRaises(ConfigError):
            bad.validate()

    def test_rejects_early_close_before_entry_window(self):
        cfg = make_config()
        bad = Config(
            risk={**cfg.risk, "session": {**cfg.risk["session"],
                                          "early_closes": {"2026-11-27": "09:40"}}},
            instruments=cfg.instruments, accounts=cfg.accounts, runtime=cfg.runtime)
        with self.assertRaises(ConfigError):
            bad.validate()

    def test_rejects_malformed_early_close_date(self):
        cfg = make_config()
        bad = Config(
            risk={**cfg.risk, "session": {**cfg.risk["session"],
                                          "early_closes": {"27-11-2026": "13:00"}}},
            instruments=cfg.instruments, accounts=cfg.accounts, runtime=cfg.runtime)
        with self.assertRaises(ConfigError):
            bad.validate()


if __name__ == "__main__":
    unittest.main()
