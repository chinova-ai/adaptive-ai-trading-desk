"""Judge-metric math: daily EOD NLV returns and Sharpe."""
from __future__ import annotations

import unittest

from tea import eod_nav


class TestEodNav(unittest.TestCase):
    def test_daily_returns_chain_from_baseline(self):
        rows = [{"session_date": "2026-11-18", "nlv": 100_013.86},
                {"session_date": "2026-11-19", "nlv": 99_881.50},
                {"session_date": "2026-11-20", "nlv": 100_400.00}]
        rets = eod_nav.daily_returns(rows)
        self.assertAlmostEqual(rets[0][1], 100_013.86 / 100_000 - 1, places=12)
        self.assertAlmostEqual(rets[1][1], 99_881.50 / 100_013.86 - 1, places=12)
        self.assertAlmostEqual(rets[2][1], 100_400.00 / 99_881.50 - 1, places=12)

    def test_sharpe_uses_sample_sd_and_annualizes(self):
        rets = [0.001, -0.002, 0.003, 0.0]
        got = eod_nav.sharpe(rets)
        mean = sum(rets) / 4
        sd = (sum((r - mean) ** 2 for r in rets) / 3) ** 0.5
        self.assertAlmostEqual(got["mean_daily"], mean, places=12)
        self.assertAlmostEqual(got["sd_daily"], sd, places=12)
        self.assertAlmostEqual(got["sharpe_annualized"], mean / sd * 252 ** 0.5, places=9)

    def test_sharpe_undefined_below_two_observations(self):
        self.assertIsNone(eod_nav.sharpe([0.001])["sharpe_annualized"])
        self.assertIsNone(eod_nav.sharpe([])["sharpe_annualized"])

    def test_zero_variance_is_not_a_division_error(self):
        got = eod_nav.sharpe([0.0, 0.0, 0.0])
        self.assertIsNone(got["sharpe_annualized"])
        self.assertEqual(got["n"], 3)


if __name__ == "__main__":
    unittest.main()
