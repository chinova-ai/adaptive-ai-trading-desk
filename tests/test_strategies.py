import unittest
from unittest.mock import Mock, patch
from dataclasses import replace
from datetime import datetime, timedelta

from tea.practice import load_policy
from tea.scout import build_proposal
from tea.sizing import practice_position_size

from _helpers import make_config
from tea.backtest import BacktestResult, Trade, _close, run as run_backtest, run_mvp, synthetic_session
from tea.strategies import REGISTRY, build
from tea.strategies.base import Bar, EvalContext, Signal


def ctx(in_pos=False, entry=0.0, stop=0.0, target=0.0):
    return EvalContext(in_position=in_pos, entry=entry, stop=stop, target=target)


def first_signal(strategy, bars, action="ENTER_LONG"):
    """Scan every prefix; return (index, signal) of the first occurrence."""
    c = ctx()
    for i in range(1, len(bars) + 1):
        sig = strategy.evaluate(bars[:i], c)
        if sig.action == action:
            return i, sig
    return None, None


class ORBTests(unittest.TestCase):
    def test_breakout_fires_on_designed_tape(self):
        bars = synthetic_session(breakout=True)
        strat = build("orb")
        sig = strat.evaluate(bars[:4], ctx())
        self.assertEqual(sig.action, "ENTER_LONG")
        self.assertEqual(sig.reason, "ORB_BREAKOUT")
        self.assertLess(sig.stop, bars[3].close)
        self.assertGreater(sig.target, bars[3].close)

    def test_no_breakout_means_no_trade(self):
        bars = synthetic_session(breakout=False)
        i, _ = first_signal(build("orb"), bars)
        self.assertIsNone(i)

    def test_failed_breakout_exits(self):
        bars = synthetic_session(breakout=True)
        strat = build("orb")
        sig = strat.evaluate(bars[:4], ctx())
        entry = bars[3].close
        # price falls back inside the opening range
        c = ctx(in_pos=True, entry=entry, stop=sig.stop, target=sig.target)
        out = strat.evaluate(bars[:6], c)
        self.assertEqual(out.action, "EXIT")

    def test_entry_window_closed(self):
        bars = synthetic_session(breakout=True)
        c = ctx()
        c.no_entry_after_minutes = 9 * 60 + 30
        sig = build("orb").evaluate(bars[:6], c)
        self.assertEqual(sig.reason, "ENTRY_WINDOW_CLOSED")

    def test_stop_check_precedes_everything(self):
        bars = synthetic_session(breakout=True)
        c = ctx(in_pos=True, entry=bars[2].close, stop=bars[2].close + 1, target=0.0)
        sig = build("orb").evaluate(bars[:5], c)
        self.assertEqual(sig.action, "EXIT")
        self.assertEqual(sig.reason, "STOP_HIT")


class VWAPTests(unittest.TestCase):
    def _dip_tape(self):
        bars = []
        price = 100.0
        for i in range(20):
            bars.append(Bar(f"2026-11-16T{10 + i // 12:02d}:{(i % 12) * 5:02d}:00-05:00",
                            price, price + 0.05, price - 0.05, price, 1_000_000))
        # sharp washout, then a bullish reclaim bar
        bars.append(Bar("2026-11-16T11:40:00-05:00", 100.0, 100.0, 96.70, 96.80, 2_000_000))
        bars.append(Bar("2026-11-16T11:45:00-05:00", 96.90, 97.35, 96.85, 97.20, 2_000_000))
        return bars

    def test_reversion_fires_after_washout(self):
        bars = self._dip_tape()
        i, sig = first_signal(build("vwap_reversion"), bars)
        self.assertIsNotNone(i)
        self.assertEqual(sig.reason, "VWAP_STRETCH_REVERSION")
        self.assertLess(sig.stop, bars[i - 1].close)
        self.assertGreater(sig.target, bars[i - 1].close)  # target is VWAP above price

    def test_no_trade_without_turn(self):
        bars = self._dip_tape()[:-1]  # ends on the bearish washout bar
        i, _ = first_signal(build("vwap_reversion"), bars)
        self.assertIsNone(i)


class MomentumTests(unittest.TestCase):
    @staticmethod
    def _ts(i):
        minutes = 9 * 60 + 35 + i * 5
        hh, mm = divmod(minutes, 60)
        return f"2026-11-16T{hh:02d}:{mm:02d}:00-05:00"

    def _trend_pullback_tape(self):
        bars = []
        price = 100.0
        for i in range(30):
            price = round(price + 0.12, 4)
            bars.append(Bar(self._ts(i), price - 0.03, price + 0.05, price - 0.05, price, 1_000_000))
        # three-bar pullback into the fast EMA
        for drop in (0.45, 0.55, 0.40):
            price = round(price - drop, 4)
            bars.append(Bar(self._ts(len(bars)), price + 0.20, price + 0.22, price - 0.05, price, 1_100_000))
        # reclaim bar closing decisively back above the fast EMA
        price = round(price + 0.90, 4)
        bars.append(Bar(self._ts(len(bars)), price - 0.75, price + 0.08, price - 0.80, price, 1_400_000))
        return bars

    def test_pullback_can_fire_somewhere_on_trend_tape(self):
        i, sig = first_signal(build("momentum_pullback"), self._trend_pullback_tape())
        self.assertIsNotNone(i, "rule never fired on a designed trend-pullback tape")
        self.assertEqual(sig.reason, "MOMENTUM_PULLBACK_RECLAIM")
        self.assertLess(sig.stop, sig.target)

    def test_no_uptrend_no_trade(self):
        bars = []
        price = 120.0
        for i in range(35):
            price = round(price - 0.15, 4)
            bars.append(Bar(f"2026-11-16T{10 + i // 12:02d}:{(i % 12) * 5:02d}:00-05:00",
                            price + 0.05, price + 0.07, price - 0.07, price, 1_000_000))
        i, _ = first_signal(build("momentum_pullback"), bars)
        self.assertIsNone(i)


class BacktestTests(unittest.TestCase):
    def test_r_multiple_includes_both_fees(self):
        trade = Trade("SPY", "entry", 100., 10, 95., 110., fees=3.)
        result = BacktestResult("test", "SPY", 2000., 2000.)
        bar = Bar("2026-11-18T10:00:00-05:00", 100.5, 101., 100., 100.5, 1000.)
        _close(trade, bar, 100.5, "TEST", result, 997., 3.)
        self.assertEqual(trade.fees, 6.)
        self.assertEqual(trade.pnl, -1.)
        self.assertEqual(trade.r_multiple, -.02)
        self.assertEqual(result.end_equity, 1999.)

    def test_r_multiple_without_fees_matches_price_r(self):
        trade = Trade("SPY", "entry", 100., 10, 95., 110.)
        result = BacktestResult("test", "SPY", 2000., 2000.)
        bar = Bar("2026-11-18T10:00:00-05:00", 110., 110., 110., 110., 1000.)
        _close(trade, bar, 110., "TARGET", result, 1000.)
        self.assertEqual(trade.r_multiple, 2.)

    def test_equity_curve_includes_entry_and_exit_costs(self):
        for exit_action in ("EXIT", "HOLD"):
            with self.subTest(exit_action=exit_action):
                strategy = Mock()
                strategy.name = "test"
                strategy.evaluate.side_effect = [
                    Signal("ENTER_LONG", "TEST", stop=90., target=110.),
                    Signal(exit_action, "TEST"),
                ]
                bars = [Bar(f"2026-11-18T10:{minute:02d}:00-05:00",
                            100., 100., 100., 100., 1000.) for minute in (0, 5)]
                with patch("tea.backtest.position_size", return_value=(1, {})):
                    result = run_backtest(make_config(), strategy, bars, start_equity=1000.,
                                          slippage_bps=10., commission_per_order=2.)
                self.assertEqual(result.equity_curve, [997.9, 995.8])
                self.assertEqual(result.equity_curve[-1], result.end_equity)
                self.assertAlmostEqual(result.max_drawdown_pct, .42)
                self.assertEqual(result.trades[0].pnl, -4.2)

    def test_empty_tape_keeps_equity(self):
        result = run_backtest(make_config(), build("orb"), [], commission_per_order=2.)
        self.assertEqual(result.equity_curve, [])
        self.assertEqual(result.end_equity, result.start_equity)

    def test_every_strategy_runs_and_reports_finite_metrics(self):
        cfg = make_config()
        bars = synthetic_session(breakout=True)
        for name in REGISTRY:
            res = run_backtest(cfg, build(name), bars, symbol="SPY")
            summary = res.summary()
            self.assertEqual(summary["strategy"], name)
            self.assertLessEqual(summary["max_drawdown_pct"], 100)
            self.assertGreater(summary["end_equity"], 0)

    def test_orb_produces_at_least_one_trade_on_breakout_tape(self):
        cfg = make_config()
        res = run_backtest(cfg, build("orb"), synthetic_session(breakout=True), symbol="SPY")
        self.assertGreaterEqual(len(res.trades), 1)
        self.assertTrue(all(t.qty > 0 for t in res.trades))

    def test_no_trades_without_breakout(self):
        cfg = make_config()
        res = run_backtest(cfg, build("orb"), synthetic_session(breakout=False), symbol="SPY")
        self.assertEqual(len(res.trades), 0)
        self.assertAlmostEqual(res.total_return_pct, 0.0, places=6)

    def test_equity_equals_realized_pnl_across_sessions(self):
        """A signal exit must close the position exactly once; equity = start + sum(pnl)."""
        cfg = make_config()
        bars = (synthetic_session(day="2026-11-16")
                + synthetic_session(day="2026-11-17")
                + synthetic_session(day="2026-11-18"))
        res = run_backtest(cfg, build("orb"), bars, symbol="SPY")
        realized = sum(t.pnl for t in res.trades)
        self.assertAlmostEqual(res.end_equity - res.start_equity, realized, delta=1.0)
        self.assertEqual(len({t.entry_ts for t in res.trades}), len(res.trades))


class MVPReplayTests(unittest.TestCase):
    def setUp(self):
        self.cfg = make_config(trading_enabled=False)
        self.policy = load_policy()
        self.start = datetime.fromisoformat("2026-11-18T09:30:00-05:00")
        self.bars = [Bar((self.start + timedelta(minutes=5 * i)).isoformat(),
                         700., 701., 699., 700., 1000.) for i in range(78)]
        for i in range(3, 78):
            self.bars[i] = replace(self.bars[i], open=702., high=702.2, low=701.8,
                                   close=702., volume=2000.)

    def replay(self, **kwargs):
        return run_mvp(self.cfg, self.policy, self.bars, commission_per_order=1.,
                       slippage_bps=0., **kwargs)

    def test_signal_time_sizing_and_flatten_match_mvp(self):
        result = self.replay()
        self.assertEqual(len(result.trades), 1)
        trade = result.trades[0]
        now = self.start + timedelta(minutes=20)
        proposal = build_proposal(self.bars[:4], self.policy, now)
        self.assertEqual(trade.entry_ts, now.isoformat())
        self.assertEqual(trade.stop, proposal["stop"])
        self.assertEqual(trade.target, proposal["target"])
        from tea.models import PortfolioState
        size = practice_position_size(self.policy, PortfolioState(equity=100000., cash=100000.),
                                      entry=proposal["entry"], stop=proposal["stop"])
        self.assertEqual(trade.qty, size)
        self.assertEqual(trade.exit_ts[11:16], "15:50")
        self.assertEqual(trade.reason, "SESSION_FLATTEN")
        self.assertEqual(result.end_equity, 99998.)
        self.assertEqual(result.equity_curve[-1], result.end_equity)
        self.assertAlmostEqual(trade.r_multiple, -2 / (size * (trade.entry - trade.stop)), delta=.0005)
        self.assertFalse(self.cfg.trading_enabled)
        self.assertTrue(self.policy["kill_switch"])

    def test_no_entries_after_mvp_window(self):
        for i in range(3, 19):
            self.bars[i] = replace(self.bars[i], open=700., high=701., low=699., close=700., volume=1000.)
        self.assertEqual(self.replay().trades, [])

    def test_configured_flatten_time(self):
        self.policy["strategy"]["flat_by_et"] = "10:30"
        self.assertEqual(self.replay().trades[0].exit_ts[11:16], "10:30")

    def test_gap_stop_does_not_assume_fill_at_stop(self):
        self.bars[4] = replace(self.bars[4], open=699., high=699.5, low=698., close=699.)
        trade = self.replay().trades[0]
        self.assertEqual(trade.reason, "STOP")
        self.assertEqual(trade.exit, 699.)
        self.assertLess(trade.exit, trade.stop)

    def test_incomplete_or_shifted_sessions_rejected(self):
        for bars in (self.bars[:-1], self.bars[1:],
                     [replace(b, ts=(datetime.fromisoformat(b.ts) + timedelta(minutes=5)).isoformat())
                      for b in self.bars]):
            with self.subTest(count=len(bars)), self.assertRaises(ValueError):
                run_mvp(self.cfg, self.policy, bars, commission_per_order=1.)

    def test_bad_bar_rejected_before_replay(self):
        self.bars[3] = replace(self.bars[3], close=float("nan"))
        with self.assertRaisesRegex(ValueError, "BAD_BAR"):
            self.replay()

    def test_wrong_symbol_rejected(self):
        with self.assertRaisesRegex(ValueError, "SYMBOL_NOT_ELIGIBLE"):
            self.replay(symbol="NVDA")

    def test_costs_must_be_explicit_valid_and_reserved(self):
        for cost in (-1., float("nan"), 3.):
            with self.subTest(cost=cost), self.assertRaises(ValueError):
                run_mvp(self.cfg, self.policy, self.bars, commission_per_order=cost)

    def test_cli_requires_cost_and_timestamp_assumptions(self):
        import contextlib
        import io
        from tea.cli import main
        for args in (["mvp-replay", "--bars", "unused", "--timestamp-label", "start"],
                     ["mvp-replay", "--bars", "unused", "--commission", "1"]):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                main(args)
            self.assertEqual(error.exception.code, 2)

    def test_cli_start_and_end_labels_give_same_replay(self):
        import contextlib
        import io
        import json
        import tempfile
        from pathlib import Path
        from tea.cli import main
        results = []
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bars.jsonl"
            for label in ("start", "end"):
                bars = self.bars if label == "start" else [
                    replace(b, ts=(datetime.fromisoformat(b.ts) + timedelta(minutes=5)).isoformat())
                    for b in self.bars]
                path.write_text("".join(json.dumps(vars(b)) + "\n" for b in bars))
                out = io.StringIO()
                with patch("tea.cli.Config.load", return_value=self.cfg), contextlib.redirect_stdout(out):
                    self.assertEqual(main(["mvp-replay", "--bars", str(path), "--timestamp-label", label,
                                           "--commission", "1"]), 0)
                results.append(json.loads(out.getvalue()))
        self.assertEqual(results[0]["end_equity"], results[1]["end_equity"])
        self.assertEqual(results[0]["trades"], 1)
        self.assertEqual(results[0]["broker_writes"], 0)
        self.assertFalse(results[0]["activation_gates_evaluated"])

    def test_early_close_and_no_entry_day(self):
        start = datetime.fromisoformat("2026-11-27T09:30:00-05:00")
        self.bars = [replace(b, ts=(start + timedelta(minutes=5*i)).isoformat())
                     for i, b in enumerate(self.bars[:42])]
        self.assertEqual(self.replay().trades, [])


if __name__ == "__main__":
    unittest.main()
