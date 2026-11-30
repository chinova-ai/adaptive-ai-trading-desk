"""v3 competition momentum mode (decision 0018): top-2 momentum ranking, ATR trailing
stop ratchet, overnight holds, 1.5%-style risk sizing."""
import json
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from _helpers import make_config
from tea.config import ROOT
from tea.models import PortfolioState
from tea.practice import PracticeGuard, atr, fingerprint
from tea.scout import build_proposal, completed_session, stamp
from tea.sizing import practice_position_size
from test_competition_v2 import NOW, V2Broker, session_bars


class CompetitionV3Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name)
        self.now = NOW
        self.cfg = make_config(trading_enabled=True, competition_id="PAPER-COMP-9977")
        self.policy = json.loads((ROOT / "config" / "competition_v3.json").read_text())
        self.broker = V2Broker(self.cfg, lambda: self.now)
        self.broker.tapes = {"SPY": session_bars(self.now, [100.9]), "QQQ": session_bars(self.now, [100.6]),
                             "IWM": session_bars(self.now, [100.3]), "NVDA": session_bars(self.now, [100.1])}
        self.guard = PracticeGuard(self.path / "competition.db", cfg=self.cfg, policy=self.policy,
                                   now=lambda: self.now, approval_dir=self.path,
                                   assume_paper_fees=True, account_alias="competition").__enter__()
        self.guard.initialize(self.broker.snapshot())
        self.run_approval()

    def tearDown(self):
        self.guard.__exit__(None, None, None)
        self.tmp.cleanup()

    def scout(self, symbol):
        return lambda bars, policy, now: build_proposal(bars, policy, now, symbol)

    def run_approval(self):
        path = self.path / "run-approval.json"
        path.write_text(json.dumps({
            "kind": "competition_autonomous_probation_run", "status": "APPROVED", "approved_by": "human",
            "run_id": "auto-v3-test", "account_alias": "competition",
            "account_fingerprint": fingerprint(self.cfg, "competition"),
            "symbols": ["SPY", "QQQ", "IWM", "NVDA"], "sides": ["BUY", "SELL"],
            "max_qty_per_order": 400, "max_orders_per_run": 40, "allow_estimated_fees": True,
            "valid_from": stamp(self.now - timedelta(minutes=1)),
            "valid_until": stamp(self.now + timedelta(hours=6))}))
        self.guard.run_approval_path = path.resolve()

    def enter(self, symbol):
        result = self.guard.cycle(self.broker, self.scout(symbol), symbol=symbol, execute=True)
        self.assertEqual(result["status"], "SUBMITTED")
        row = self.guard.db.execute("SELECT qty, price, proposal FROM orders WHERE cid=?",
                                    (result["cid"],)).fetchone()
        fee = json.loads(row["proposal"])["paper_fee_assumption"]["per_order_usd"]
        self.broker.fill(self.broker.calls - 1, row["qty"], row["price"], fee)
        self.guard.reconcile(self.broker.snapshot())
        return row

    def position(self, symbol):
        return self.guard.db.execute("SELECT * FROM positions WHERE symbol=?", (symbol,)).fetchone()

    def test_ranking_restricts_entries_to_top_two(self):
        result = self.guard.cycle_universe(self.broker, self.scout)
        self.assertEqual(result["status"], "UNIVERSE_CYCLE")
        self.assertEqual(result["results"]["SPY"]["status"], "SHADOW")
        self.assertEqual(result["results"]["QQQ"]["status"], "SHADOW")
        self.assertEqual(result["results"]["IWM"]["reason"], "NOT_TOP_MOMENTUM")
        self.assertEqual(result["results"]["NVDA"]["reason"], "NOT_TOP_MOMENTUM")
        self.assertEqual(self.broker.calls, 0)

    def test_trailing_stop_ratchets_then_exits(self):
        entry = self.enter("SPY")
        original_stop = self.position("SPY")["stop"]
        self.now = NOW + timedelta(minutes=40)
        self.broker.tapes["SPY"] = session_bars(self.now, [100.8, 101.5, 102.2, 102.9, 103.4, 103.9])
        self.broker.quotes["SPY"] = (103.0, 103.02)
        hold = self.guard.cycle(self.broker, self.scout("SPY"), symbol="SPY")
        self.assertEqual(hold["status"], "HOLD")
        session = completed_session(self.broker.bars("SPY"), self.now)
        expected = round(max(b.close for b in session) - atr(session, 14), 2)
        stop = self.position("SPY")["stop"]
        self.assertAlmostEqual(stop, expected, places=2)
        self.assertGreater(stop, original_stop)
        self.assertGreater(stop, entry["price"] - 3)
        self.broker.quotes["SPY"] = (100.4, 100.42)
        exit_ = self.guard.cycle(self.broker, self.scout("SPY"), symbol="SPY")
        self.assertEqual(exit_["status"], "SHADOW_EXIT")
        self.assertEqual(exit_["reason"], "STOP")

    def test_overnight_hold_skips_session_flatten(self):
        self.enter("SPY")
        self.now = self.now.replace(hour=20, minute=55)
        self.broker.tapes["SPY"] = session_bars(self.now, [101.0])
        self.broker.quotes["SPY"] = (101.0, 101.02)
        result = self.guard.cycle(self.broker, self.scout("SPY"), symbol="SPY")
        self.assertEqual(result["status"], "HOLD")
        self.assertEqual(self.broker.calls, 1)

    def test_sizing_risk_then_notional_caps(self):
        state = PortfolioState(equity=100000., cash=100000., positions={})
        tight_spy = practice_position_size(self.policy, state, entry=100., stop=98., symbol="SPY")
        tight_nvda = practice_position_size(self.policy, state, entry=100., stop=98., symbol="NVDA")
        self.assertEqual((tight_spy, tight_nvda), (350, 350))  # 35% notional ceiling binds
        wide_spy = practice_position_size(self.policy, state, entry=100., stop=90., symbol="SPY")
        wide_nvda = practice_position_size(self.policy, state, entry=100., stop=90., symbol="NVDA")
        self.assertEqual((wide_spy, wide_nvda), (149, 74))  # $1500 vs $750 risk, after fee reserve

    def test_entry_notional_stays_under_pipeline_cap(self):
        row = self.enter("SPY")
        self.assertLessEqual(row["qty"] * row["price"], 35000.)

    def test_sizing_honors_instrument_cap(self):
        state = PortfolioState(equity=100000., cash=100000., positions={})
        qty = practice_position_size(self.policy, state, entry=270., stop=267., symbol="IWM",
                                     notional_cap_usd=17500.)
        self.assertEqual(qty, 64)

    def test_iwm_entry_fits_symbol_notional_cap(self):
        self.broker.tapes["IWM"] = session_bars(self.now, [100.8])
        row = self.enter("IWM")
        self.assertLessEqual(row["qty"] * row["price"], 30000.)


if __name__ == "__main__":
    unittest.main()