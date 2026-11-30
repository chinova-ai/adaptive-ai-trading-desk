import unittest

from tea.regime import AMBIGUOUS, RANGE, TREND, active_strategies, classify


class RegimeTests(unittest.TestCase):
    def test_wide_opening_range_is_trend(self):
        self.assertEqual(classify(or_width=0.80, atr=1.00), TREND)

    def test_narrow_opening_range_is_range(self):
        self.assertEqual(classify(or_width=0.30, atr=1.00), RANGE)

    def test_middle_band_stands_aside(self):
        self.assertEqual(classify(or_width=0.45, atr=1.00), AMBIGUOUS)

    def test_boundaries_are_inclusive(self):
        self.assertEqual(classify(or_width=0.50, atr=1.00), TREND)
        self.assertEqual(classify(or_width=0.35, atr=1.00), RANGE)

    def test_degenerate_inputs_never_trade(self):
        self.assertEqual(classify(0.0, 1.0), AMBIGUOUS)
        self.assertEqual(classify(1.0, 0.0), AMBIGUOUS)
        self.assertEqual(classify(1.0, 1.0, wide=0.3, narrow=0.5), AMBIGUOUS)

    def test_strategy_gating_is_exclusive(self):
        self.assertEqual(active_strategies(TREND), ("orb",))
        self.assertEqual(active_strategies(RANGE), ("vwap_reversion",))
        self.assertEqual(active_strategies(AMBIGUOUS), ())
        self.assertEqual(active_strategies("unknown"), ())
        self.assertFalse(set(active_strategies(TREND)) & set(active_strategies(RANGE)))


if __name__ == "__main__":
    unittest.main()
