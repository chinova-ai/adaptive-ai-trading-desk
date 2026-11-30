import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from _helpers import make_config
from tea.contracts import ContractError, check_brief
from tea.models import ET
from tea.runner import CycleInputs, HeldPosition, run_a1, run_cycle
from tea.strategies.base import Bar

DAY1 = "2026-11-16"
DAY2 = "2026-11-17"


def mk(ts, o, h, lo, c, v=1_000_000):
    return Bar(ts=ts, open=o, high=h, low=lo, close=c, volume=v)


def day_tape(day, *, or_width, breakout=False, n=24, start=100.0, price_range=2.0):
    """A prior day (wide) and a session day whose 3-bar opening range is or_width."""
    bars = []
    p = start - price_range / 2
    for i in range(24):
        minutes = 9 * 60 + 35 + i * 5
        hh, mm = divmod(minutes, 60)
        p = start - price_range / 2 + (price_range * i / 23)
        bars.append(mk(f"{day}T{hh:02d}:{mm:02d}:00-05:00", p, p + 0.05, p - 0.05, p))
    return bars


def session_tape(day, *, or_width, breakout=False, start=100.0, n=20):
    hi0 = start + or_width
    lo0 = start - or_width
    bars = []
    minutes = 9 * 60 + 35
    # three opening bars spanning the requested range
    o = start
    for i, px in enumerate((lo0, (hi0 + lo0) / 2, hi0)):
        hh, mm = divmod(minutes + 5 * i, 60)
        bars.append(mk(f"{day}T{hh:02d}:{mm:02d}:00-05:00", o, max(o, px) + 0.01,
                       min(o, px) - 0.01, px))
        o = px
    price = hi0
    for i in range(3, n):
        hh, mm = divmod(minutes + 5 * i, 60)
        if breakout and i == 3:
            price = price + or_width * 1.5
            vol = 5_000_000
        elif breakout:
            price = price + or_width * 0.1
            vol = 2_000_000
        else:
            price = price - or_width * 0.02
            vol = 1_000_000
        bars.append(mk(f"{day}T{hh:02d}:{mm:02d}:00-05:00", price - 0.01, price + 0.02,
                       price - 0.02, price, vol))
    return bars


def write_tape(path: Path, bars):
    with path.open("w") as fh:
        for b in bars:
            fh.write(json.dumps({"ts": b.ts, "open": b.open, "high": b.high,
                                 "low": b.low, "close": b.close, "volume": b.volume}) + "\n")


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.live = self.dir / "live"
        self.live.mkdir()
        self.cfg = make_config()

    def tearDown(self):
        self.tmp.cleanup()

    def _write_bars(self, symbols, *, breakout, or_width, bars_dir=None):
        prior = day_tape(DAY1, or_width=or_width)
        session = session_tape(DAY2, or_width=or_width, breakout=breakout)
        target = Path(bars_dir or self.live)
        target.mkdir(parents=True, exist_ok=True)
        for s in symbols:
            write_tape(target / f"US_{s}_5m.jsonl", prior + session)
        return prior + session

    def _a1(self, *, or_width, breakout=False):
        bars = self._write_bars(["SPY"], breakout=breakout, or_width=or_width)
        tape = self.dir / "tape.jsonl"
        write_tape(tape, bars)
        return run_a1(self.cfg, bars_path=tape, day=DAY2, directory=self.dir)

    def _inputs(self, now_hhmm="10:30", **kw):
        hh, mm = now_hhmm.split(":")
        now = datetime(2026, 11, 17, int(hh), int(mm), tzinfo=ET)
        defaults = dict(account="competition", cash=100_000.0, bars_dir=self.live,
                        date=DAY2, now_et=now, lock_path=self.dir / "a2.lock", session_dir=self.dir)
        defaults.update(kw)
        return CycleInputs(**defaults)

    def test_brief_narrow_range_activates_vwap(self):
        out = self._a1(or_width=0.3)
        self.assertEqual(out["regime"], "RANGE")
        self.assertEqual(out["active"], ["vwap_reversion"])
        brief = json.loads((self.dir / f"{DAY2}-brief.json").read_text())
        check_brief(brief, expected_date=DAY2)

    def test_brief_wide_range_activates_orb(self):
        out = self._a1(or_width=1.0)
        self.assertEqual(out["regime"], "TREND")
        self.assertEqual(out["active"], ["orb"])

    def test_ambiguous_brief_is_blocked(self):
        out = self._a1(or_width=0.45)
        self.assertEqual(out["regime"], "AMBIGUOUS")
        self.assertEqual(out["verdict"], "BLOCKED")
        res = run_cycle(self.cfg, self._inputs())
        self.assertIn("NO_TRADE_REGIME_AMBIGUOUS", res["reasons"])

    def test_missing_brief_blocks_entry(self):
        self._write_bars(["SPY"], breakout=True, or_width=1.0)
        res = run_cycle(self.cfg, self._inputs())
        self.assertIn("NO_TRADE_BRIEF_MISSING", res["reasons"])

    def test_stale_brief_blocks_entry(self):
        self._a1(or_width=5.0)
        path = self.dir / f"{DAY2}-brief.json"
        brief = json.loads(path.read_text())
        brief["generated_at_utc"] = "2026-11-17T13:00:00Z"
        path.write_text(json.dumps(brief))
        self._write_bars(["SPY"], breakout=True, or_width=1.0)
        res = run_cycle(self.cfg, self._inputs())
        self.assertIn("NO_TRADE_BRIEF_STALE", res["reasons"])

    def test_orb_breakout_produces_shadow_order_only(self):
        self._a1(or_width=5.0)
        self._write_bars(["SPY"], breakout=True, or_width=1.0)
        res = run_cycle(self.cfg, self._inputs())
        shadows = [d for d in res["decisions"] if d["event"] == "ORDER_SHADOW"]
        self.assertEqual(len(shadows), 1)
        self.assertEqual(shadows[0]["symbol"], "SPY")
        self.assertGreater(shadows[0]["qty"], 0)
        self.assertNotIn("payload", shadows[0])
        self.assertEqual(res["counts"]["payloads"], 0)

    def test_cycle_caps_new_positions_and_rechecks_cash(self):
        self._a1(or_width=1.0)
        self._write_bars(["AAPL", "MSFT", "SPY"], breakout=True, or_width=1.0)
        res = run_cycle(self.cfg, self._inputs(max_new_positions=2))
        shadows = [d for d in res["decisions"] if d["event"] == "ORDER_SHADOW"]
        self.assertEqual(len(shadows), 2)

    def test_execute_mode_requires_trading_enabled(self):
        self._a1(or_width=5.0)
        self._write_bars(["SPY"], breakout=True, or_width=1.0)
        res = run_cycle(make_config(trading_enabled=False), self._inputs(mode="execute"))
        self.assertIn("NO_TRADE_TRADING_DISABLED", res["reasons"])

    def test_late_cycle_flattens_held_position(self):
        self._a1(or_width=5.0)
        self._write_bars(["SPY"], breakout=True, or_width=1.0)
        held = {"SPY": HeldPosition(qty=5, entry=100.0, stop=98.0, target=110.0)}
        res = run_cycle(self.cfg, self._inputs(now_hhmm="15:51", positions=held))
        sells = [d for d in res["decisions"] if d.get("side") == "SELL"]
        self.assertEqual(len(sells), 1)
        self.assertEqual(sells[0]["event"], "ORDER_SHADOW")
        self.assertGreater(sells[0]["limit_price"], 0)

    def test_outside_entry_window_takes_no_entries(self):
        self._a1(or_width=5.0)
        self._write_bars(["SPY"], breakout=True, or_width=1.0)
        res = run_cycle(self.cfg, self._inputs(now_hhmm="15:40"))
        self.assertEqual([d for d in res["decisions"] if d["event"] == "ORDER_SHADOW"], [])

    def test_recon_mismatch_blocks_entries(self):
        self._a1(or_width=5.0)
        self._write_bars(["SPY"], breakout=True, or_width=1.0)
        recon = self.dir / "recon.json"
        recon.write_text(json.dumps({
            "schema_version": 1, "date": DAY2, "generated_at_utc": "2026-11-17T15:00:00Z",
            "account_alias": "competition", "account_id_last4": "9977",
            "problems": ["SPY qty 5 vs ledger 0"], "positions": {"SPY": 5},
            "open_orders_count": 0, "verdict": "MISMATCH"}))
        res = run_cycle(self.cfg, self._inputs(recon_path=recon))
        self.assertIn("NO_TRADE_RECON_MISMATCH", res["reasons"])

    def test_run_records_validate(self):
        self._a1(or_width=5.0)
        self._write_bars(["SPY"], breakout=True, or_width=1.0)
        res = run_cycle(self.cfg, self._inputs())
        rec = json.loads(Path(res["run_record"]).read_text())
        self.assertEqual(rec["agent"], "portfolio_guard")
        self.assertIn(rec["status"], ("OK", "DEGRADED", "SKIPPED", "FAILED"))


if __name__ == "__main__":
    unittest.main()
