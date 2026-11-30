"""v2 multi-symbol probation execution (decision 0016): universe cycles, NVDA event rules,
aggregate stop-risk, per-symbol caps, release-flatten and activation gating."""
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from _helpers import make_config
from tea.config import ROOT
from tea.models import PortfolioState
from tea.practice import PracticeGuard, PracticeBlocked, fingerprint
from tea.practice_cli import main
from tea.scout import build_proposal, stamp
from tea.sizing import practice_position_size
from tea.strategies.base import Bar

NOW = datetime(2026, 11, 18, 14, 50, tzinfo=timezone.utc)


def session_bars(now, closes):
    start = now.replace(hour=14, minute=30, second=0, microsecond=0)
    bars = [Bar(ts=(start + timedelta(minutes=5 * i)).isoformat(),
                open=100., high=100.5, low=98.5, close=100., volume=1000) for i in range(3)]
    count = int((now - start).total_seconds() // 300)
    for i in range(3, count):
        close = closes[i - 3] if i - 3 < len(closes) else closes[-1]
        bars.append(Bar(ts=(start + timedelta(minutes=5 * i)).isoformat(),
                        open=100.6, high=max(100.6, close) + .1, low=99.9, close=close, volume=2000))
    return bars


class V2Broker:
    def __init__(self, cfg, clock):
        self.cfg, self.clock = cfg, clock
        self.snap = {"account_alias": "competition",
                     "account_fingerprint": fingerprint(cfg, "competition"),
                     "simulated": True, "market_id": 100, "complete": True,
                     "captured_at": stamp(clock()), "cash": 100000., "free_cash": 100000.,
                     "total_assets": 100000., "positions": {}, "orders": []}
        self.quotes = {}
        self.tapes = {}
        self.status = {}
        self.calls = 0

    def snapshot(self):
        self.snap["captured_at"] = stamp(self.clock())
        return json.loads(json.dumps(self.snap))

    def quote(self, symbol="SPY"):
        bid, ask = self.quotes.get(symbol, (100.8, 100.82))
        return {"symbol": symbol, "bid": bid, "ask": ask, "captured_at": stamp(self.clock())}

    def bars(self, symbol="SPY"):
        return self.tapes.get(symbol, session_bars(self.clock(), [100.8]))

    def security_status(self, symbol):
        return self.status.get(symbol, {"symbol": symbol, "sec_status": "NORMAL", "suspension": False})

    def submit(self, intent, cid, *, before_send):
        before_send()
        self.calls += 1
        self.snap["orders"].append({"cid": cid, "broker_order_id": str(self.calls),
                                    "symbol": intent.symbol, "side": intent.side, "qty": intent.qty,
                                    "price": intent.limit_price, "status": "SUBMITTED", "filled_qty": 0,
                                    "avg_fill_price": 0., "fee": 0., "created_at": stamp(self.clock())})
        return {"broker_order_id": str(self.calls)}

    def fill(self, index, qty, price, fee=0.):
        order = self.snap["orders"][index]
        sign = 1 if order["side"] == "BUY" else -1
        sym = order["symbol"]
        self.snap["positions"][sym] = self.snap["positions"].get(sym, 0) + sign * qty
        if not self.snap["positions"][sym]:
            del self.snap["positions"][sym]
        self.snap["cash"] -= sign * qty * price + fee
        self.snap["free_cash"] = self.snap["cash"]
        order.update(filled_qty=qty, avg_fill_price=price, fee=fee, status="FILLED")


class CompetitionV2Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name)
        self.now = NOW
        self.cfg = make_config(trading_enabled=True, competition_id="PAPER-COMP-9977")
        self.policy = json.loads((ROOT / "config" / "competition.json").read_text())
        self.broker = V2Broker(self.cfg, lambda: self.now)
        self.guard = PracticeGuard(self.path / "competition.db", cfg=self.cfg, policy=self.policy,
                                   now=lambda: self.now, approval_dir=self.path,
                                   assume_paper_fees=True, account_alias="competition").__enter__()
        self.guard.initialize(self.broker.snapshot())

    def tearDown(self):
        self.guard.__exit__(None, None, None)
        self.tmp.cleanup()

    def scout(self, symbol):
        return lambda bars, policy, now: build_proposal(bars, policy, now, symbol)

    def approval(self, proposal, symbol):
        path = self.path / f"approval-{symbol}.json"
        path.write_text(json.dumps({
            "status": "APPROVED", "approved_by": "human", "run_id": f"run-{symbol}",
            "account_alias": "competition",
            "account_fingerprint": fingerprint(self.cfg, "competition"),
            "symbol": symbol, "supervised": True, "purpose": "strategy",
            "valid_from": stamp(self.now - timedelta(minutes=1)),
            "valid_until": stamp(self.now + timedelta(hours=6)), "sides": ["BUY", "SELL"],
            "max_qty": 500, "max_entry_limit": proposal["entry"] + 1,
            "min_exit_limit": 1., "stop": proposal["stop"], "target": proposal["target"],
            "max_submissions": 2, "allow_estimated_fees": True}))
        return path

    def enter(self, symbol):
        bars = self.broker.bars(symbol)
        proposal = build_proposal(bars, self.policy, self.now, symbol)
        path = self.approval(proposal, symbol)
        result = self.guard.submit(self.broker, proposal, self.broker.quote(symbol),
                                   bars=bars, approval_path=path)
        row = self.guard.db.execute("SELECT qty, price, proposal FROM orders WHERE cid=?",
                                    (result["cid"],)).fetchone()
        fee = json.loads(row["proposal"])["paper_fee_assumption"]["per_order_usd"]
        self.broker.fill(self.broker.calls - 1, row["qty"], row["price"], fee)
        self.guard.reconcile(self.broker.snapshot())
        return proposal, row["qty"]

    def test_universe_shadow_cycle_proposes_per_symbol_without_writes(self):
        result = self.guard.cycle_universe(self.broker, self.scout)
        self.assertEqual(result["status"], "UNIVERSE_CYCLE")
        for symbol in ("SPY", "QQQ", "IWM"):
            self.assertEqual(result["results"][symbol]["status"], "SHADOW")
            self.assertEqual(result["results"][symbol]["proposal"]["symbol"], symbol)
        self.assertEqual(result["results"]["NVDA"]["reason"], "CONFIRMATION_PENDING")
        self.assertEqual(self.broker.calls, 0)

    def test_nvda_three_bar_confirmation(self):
        self.now = NOW + timedelta(minutes=10)
        self.broker.tapes["NVDA"] = session_bars(self.now, [100.8, 100.2, 100.9])
        pending = self.guard.cycle(self.broker, self.scout("NVDA"), symbol="NVDA")
        self.assertEqual(pending["reason"], "CONFIRMATION_PENDING")
        self.broker.tapes["NVDA"] = session_bars(self.now, [100.8, 101.0, 101.2])
        confirmed = self.guard.cycle(self.broker, self.scout("NVDA"), symbol="NVDA")
        self.assertEqual(confirmed["status"], "SHADOW")
        self.assertEqual(confirmed["proposal"]["symbol"], "NVDA")

    def test_nvda_sec_status_skip_never_calls_scout(self):
        self.broker.status["NVDA"] = {"symbol": "NVDA", "sec_status": "HALTED", "suspension": False}
        def forbidden(*args):
            raise AssertionError("scout must not run on abnormal sec_status")
        result = self.guard.cycle(self.broker, forbidden, symbol="NVDA")
        self.assertEqual(result["reason"], "SEC_STATUS_ABNORMAL")
        self.assertEqual(self.broker.calls, 0)

    def test_aggregate_open_stop_risk_caps_second_entry(self):
        _, qty = self.enter("SPY")
        self.assertGreater(qty, 0)
        self.policy["risk"]["portfolio_stop_risk_usd"] = 150
        bars = self.broker.bars("QQQ")
        proposal = build_proposal(bars, self.policy, self.now, "QQQ")
        with self.assertRaisesRegex(PracticeBlocked, "RISK_SIZING_REJECTED"):
            self.guard.submit(self.broker, proposal, self.broker.quote("QQQ"),
                              bars=bars, approval_path=self.approval(proposal, "QQQ"))
        self.assertEqual(self.broker.calls, 1)

    def test_one_entry_per_symbol_per_day(self):
        self.enter("SPY")
        bars = self.broker.bars("SPY")
        proposal = build_proposal(bars, self.policy, self.now, "SPY")
        with self.assertRaisesRegex(PracticeBlocked, "MAX_ENTRIES_PER_SYMBOL"):
            self.guard.submit(self.broker, proposal, self.broker.quote("SPY"),
                              bars=bars, approval_path=self.approval(proposal, "SPY"))

    def test_release_flatten_cutoff(self):
        self.enter("SPY")
        self.now = NOW.replace(hour=18, minute=55)
        self.guard.reconcile(self.broker.snapshot())
        self.assertEqual(self.guard.exit_reason(self.broker.quote("SPY"), symbol="SPY"), "SESSION_FLATTEN")

    def test_approval_symbol_must_match_proposal(self):
        bars = self.broker.bars("QQQ")
        proposal = build_proposal(bars, self.policy, self.now, "QQQ")
        spy_approval = self.approval(build_proposal(self.broker.bars("SPY"), self.policy, self.now, "SPY"), "SPY")
        with self.assertRaisesRegex(PracticeBlocked, "APPROVAL_SCOPE_MISMATCH"):
            self.guard.submit(self.broker, proposal, self.broker.quote("QQQ"),
                              bars=bars, approval_path=spy_approval)
        self.assertEqual(self.broker.calls, 0)

    def test_nvda_half_size(self):
        state = PortfolioState(equity=100000., cash=100000., positions={}, day_start_equity=100000.,
                               peak_equity=100000., orders_today=0, entries_today_by_symbol={},
                               quote_age_s=0, consecutive_losses=0, now_et=self.now)
        spy = practice_position_size(self.policy, state, entry=100., stop=98., symbol="SPY")
        nvda = practice_position_size(self.policy, state, entry=100., stop=98., symbol="NVDA")
        self.assertEqual(spy, 100)
        self.assertEqual(nvda, 73)

    def run_approval(self, **over):
        path = self.path / "run-approval.json"
        doc = {"kind": "competition_autonomous_probation_run", "status": "APPROVED", "approved_by": "human",
               "run_id": "auto-test", "account_alias": "competition",
               "account_fingerprint": fingerprint(self.cfg, "competition"),
               "symbols": ["SPY", "QQQ", "IWM", "NVDA"], "sides": ["BUY", "SELL"],
               "max_qty_per_order": 500, "max_orders_per_run": 20, "allow_estimated_fees": True,
               "valid_from": stamp(self.now - timedelta(minutes=1)),
               "valid_until": stamp(self.now + timedelta(hours=6))}
        doc.update(over)
        path.write_text(json.dumps(doc))
        self.guard.run_approval_path = path.resolve()
        return path

    def test_autonomous_run_executes_without_per_order_approval(self):
        self.run_approval()
        result = self.guard.cycle(self.broker, self.scout("SPY"), symbol="SPY", execute=True)
        self.assertEqual(result["status"], "SUBMITTED")
        self.assertEqual(self.broker.calls, 1)

    def test_run_approval_symbol_scope(self):
        self.run_approval(symbols=["SPY"])
        result = self.guard.cycle(self.broker, self.scout("QQQ"), symbol="QQQ", execute=True)
        self.assertEqual(result["reason"], "RUN_APPROVAL_SCOPE_MISMATCH")
        self.assertEqual(self.broker.calls, 0)

    def test_run_approval_expired_window(self):
        self.run_approval(valid_until=stamp(self.now - timedelta(minutes=1)))
        result = self.guard.cycle(self.broker, self.scout("SPY"), symbol="SPY", execute=True)
        self.assertEqual(result["reason"], "RUN_APPROVAL_SCOPE_MISMATCH")
        self.assertEqual(self.broker.calls, 0)

    def test_probation_runner_requires_human_activation(self):
        bad = self.path / "bad-activation.json"
        bad.write_text(json.dumps({"kind": "competition_probation_activation_not_blanket_order_approval",
                                   "status": "PROPOSED", "approved_by": "human"}))
        with patch("tea.practice_cli.PracticeBroker") as broker_type, patch("builtins.print") as out:
            code = main(["probation-cycle", "--activation", str(bad)])
        self.assertEqual(code, 2)
        broker_type.assert_not_called()
        self.assertIn("ACTIVATION_APPROVAL_REQUIRED", out.call_args[0][0])


if __name__ == "__main__":
    unittest.main()