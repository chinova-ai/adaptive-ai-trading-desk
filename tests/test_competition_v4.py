import copy
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from _helpers import make_config
from tea.practice import PracticeGuard, PracticeBlocked, fingerprint
from tea.scout import build_proposal, stamp
from tea.strategies.base import Bar

ET = timezone(timedelta(hours=-5), "ET")


def policy_v4():
    policy = json.loads((Path(__file__).resolve().parents[1] / "config" / "competition_v4.json").read_text())
    policy["kill_switch"] = False
    return policy


def session_bars(day, close=96.0):
    start = datetime(day.year, day.month, day.day, 9, 30, tzinfo=ET)
    bars = []
    for i in range(6):
        ts = start + timedelta(minutes=5 * i)
        bars.append(Bar(ts.isoformat(), close - .2, close + .1, close - .3, close, 1000 + i))
    return bars


def close_session_bars(day, close=96.0):
    """Contiguous 5-minute bars 09:30-15:40, the shape used by the 15:45 close-entry cycle."""
    start = datetime(day.year, day.month, day.day, 9, 30, tzinfo=ET)
    bars = []
    for i in range(75):
        ts = start + timedelta(minutes=5 * i)
        bars.append(Bar(ts.isoformat(), close - .2, close + .1, close - .3, close, 1000 + i))
    return bars


def daily_rows(last_day, closes):
    days, day = [], last_day
    while len(days) < len(closes):
        if day.weekday() < 5:
            days.append(day)
        day -= timedelta(days=1)
    rows = []
    for day, close in zip(reversed(days), closes):
        ts = datetime(day.year, day.month, day.day, tzinfo=ET)
        rows.append({"ts": ts.isoformat(), "open": close, "high": close + 1,
                     "low": close - 1, "close": close, "volume": 1_000_000})
    return rows


DIP_CLOSES = [110.0] * 40 + [110.0, 96.0, 96.0, 95.0, 95.0, 96.0, 96.0, 97.0, 97.0, 98.0,
                              98.0, 99.0, 99.0, 100.0, 100.0, 99.0, 98.0, 97.0, 96.0, 96.0, 96.0]


class DipScoutTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        (self.dir / "US_SPY_1d.jsonl").write_text("\n".join(json.dumps(r) for r in daily_rows(datetime(2026, 11, 17).date(), DIP_CLOSES)))
        import tea.scout as scout
        self.addCleanup(self.tmp.cleanup)
        self._saved = scout.DAILY_DIR
        scout.DAILY_DIR = self.dir
        self.addCleanup(setattr, scout, "DAILY_DIR", self._saved)
        self.policy = policy_v4()
        self.now = datetime(2026, 11, 18, 10, 5, tzinfo=ET)
        self.bars = session_bars(self.now.date())
        self.dip_now = datetime(2026, 11, 18, 15, 46, tzinfo=ET)
        self.dip_bars = close_session_bars(self.dip_now.date())

    def test_dip_proposal_is_deterministic_and_within_rails(self):
        first = build_proposal(self.dip_bars, self.policy, self.dip_now)
        second = build_proposal(self.dip_bars, self.policy, self.dip_now)
        self.assertEqual({k: v for k, v in first.items() if k != "generated_at_utc"},
                         {k: v for k, v in second.items() if k != "generated_at_utc"})
        self.assertEqual(first["strategy"], "dip_hold")
        self.assertEqual(first["symbol"], "SPY")
        self.assertEqual(first["opening_high"], 0.0)
        self.assertLessEqual((first["entry"] - first["stop"]) / first["entry"], 0.05)
        self.assertLess(first["entry"], first["target"])
        self.assertGreaterEqual(len(first["exit_rules"]), 4)
        self.assertEqual(first["evidence"]["last_daily_bar"], "2026-11-17")

    def test_proposal_id_is_stable_across_bars_in_one_session(self):
        first = build_proposal(self.dip_bars, self.policy, self.dip_now)
        later_bars = self.dip_bars + [Bar(datetime(2026, 11, 18, 15, 45, tzinfo=ET).isoformat(),
                                          96.1, 96.3, 96.0, 96.2, 900)]
        later = build_proposal(later_bars, self.policy, self.dip_now + timedelta(minutes=4))
        self.assertEqual(first["proposal_id"], later["proposal_id"])
        self.assertNotEqual(first["bar_ts"], later["bar_ts"])

    def test_not_in_dip_state(self):
        calm = [110.0] * 59 + [118.0]
        (self.dir / "US_SPY_1d.jsonl").write_text("\n".join(json.dumps(r) for r in daily_rows(datetime(2026, 11, 17).date(), calm)))
        with self.assertRaisesRegex(ValueError, "NOT_IN_DIP_STATE"):
            build_proposal(self.dip_bars, self.policy, self.dip_now)

    def test_today_partial_bar_is_excluded(self):
        rows = daily_rows(datetime(2026, 11, 17).date(), DIP_CLOSES)
        rows.append({"ts": datetime(2026, 11, 18, tzinfo=ET).isoformat(), "open": 200, "high": 200,
                     "low": 200, "close": 200, "volume": 10})
        (self.dir / "US_SPY_1d.jsonl").write_text("\n".join(json.dumps(r) for r in rows))
        proposal = build_proposal(self.dip_bars, self.policy, self.dip_now)
        self.assertEqual(proposal["evidence"]["last_daily_bar"], "2026-11-17")

    def test_stale_daily_history_rejected(self):
        (self.dir / "US_SPY_1d.jsonl").write_text("\n".join(json.dumps(r) for r in daily_rows(datetime(2026, 10, 1).date(), DIP_CLOSES)))
        with self.assertRaisesRegex(ValueError, "STALE_DAILY_BARS"):
            build_proposal(self.dip_bars, self.policy, self.dip_now)

    def test_orb_policy_still_dispatches_to_orb(self):
        orb = copy.deepcopy(self.policy)
        orb["strategy"].update(name="orb", opening_bars=3, breakout_buffer_bps=5, volume_mult=1.3,
                               stop_fraction_of_range=.75, r_multiple=2, entry_start_et="09:35", entry_end_et="15:30")
        with self.assertRaisesRegex(ValueError, "NO_BREAKOUT|WEAK_VOLUME"):
            build_proposal(self.bars, orb, self.now)


class Broker:
    def __init__(self, cfg, now, alias="competition"):
        self.now, self.cfg, self.alias = now, cfg, alias

    def snapshot(self):
        return {"account_alias": self.alias, "account_fingerprint": fingerprint(self.cfg, self.alias),
                "simulated": True, "market_id": 100, "complete": True,
                "captured_at": stamp(self.now()), "cash": 100000., "free_cash": 100000.,
                "total_assets": 100000., "positions": {}, "orders": []}

    def quote(self, symbol="SPY"):
        return {"symbol": symbol, "bid": 96., "ask": 96.02, "captured_at": stamp(self.now())}


class OvernightGuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.cfg = make_config(competition_id="PAPER-9977")
        self.policy = policy_v4()
        self.now = datetime(2026, 11, 19, 15, 0, tzinfo=timezone.utc)
        self.approval = self.dir / "0019.json"
        self.approval.write_text(json.dumps({
            "kind": "competition_autonomous_probation_run", "status": "APPROVED", "approved_by": "human",
            "run_id": "test-v4", "account_alias": "competition", "account_fingerprint": fingerprint(self.cfg, "competition"),
            "symbols": ["SPY"], "sides": ["BUY", "SELL"], "max_qty_per_order": 60,
            "max_orders_per_run": 30, "allow_estimated_fees": True, "allow_overnight": True,
            "valid_from": stamp(self.now - timedelta(days=2)),
            "valid_until": stamp(self.now + timedelta(days=3))}))
        self.broker = Broker(self.cfg, lambda: self.now)

    def tearDown(self):
        self.tmp.cleanup()

    def open_guard(self, approval=True):
        guard = PracticeGuard(self.dir / "practice.db", cfg=self.cfg, policy=copy.deepcopy(self.policy),
                              now=lambda: self.now, approval_dir=self.dir, account_alias="competition",
                              run_approval=self.approval if approval else None).__enter__()
        self.addCleanup(guard.__exit__, None, None, None)
        return guard

    def seed_position(self, guard, entry_at, opening_high=0.0, stop=91.2, target=99.4):
        guard.initialize(self.broker.snapshot())
        with guard.db:
            guard.db.execute("INSERT INTO positions VALUES (?,?,?,?,?,?,?,?,?)",
                             ("SPY", 10, 96., stop, target, opening_high, entry_at, "entry-cid", "strategy"))
            guard._set("cash", 95000.)
            guard._set("broker_free_cash", 95000.)
            guard._set("day", datetime.fromisoformat(entry_at.replace("Z", "+00:00")).astimezone(ET).date().isoformat())
            guard._set("day_start_equity", 100000.)
            guard._set("peak_equity", 100000.)
            guard._set("last_quotes", {"SPY": {"bid": 96., "ask": 96.02, "captured_at": stamp(self.now)}})
            guard._set("reconciliation", {"verdict": "CLEAN", "problems": [], "captured_at": stamp(self.now)})

    def test_overnight_requires_run_flag(self):
        guard = self.open_guard()
        self.assertTrue(guard._overnight_allowed())
        self.approval.write_text(json.dumps({**json.loads(self.approval.read_text()), "allow_overnight": False}))
        self.assertFalse(guard._overnight_allowed())

    def test_overnight_rollover_carries_position(self):
        guard = self.open_guard()
        self.seed_position(guard, "2026-11-18T14:45:00Z")
        state = guard._state(self.broker.quote(), "SPY")
        self.assertEqual(guard._get("day"), "2026-11-19")
        self.assertEqual(state.day_start_equity, state.equity)
        codes = [r["code"] for r in guard.db.execute("SELECT code FROM decisions ORDER BY seq")]
        self.assertIn("POSITION_CARRIED_FORWARD", codes)

    def test_rollover_blocks_without_approval(self):
        guard = self.open_guard(approval=False)
        self.seed_position(guard, "2026-11-18T14:45:00Z")
        with self.assertRaisesRegex(PracticeBlocked, "OVERNIGHT_STATE_REQUIRES_REVIEW"):
            guard._state(self.broker.quote(), "SPY")

    def test_max_hold_sessions_exit(self):
        self.now = datetime(2026, 11, 19, 15, 0, tzinfo=timezone.utc)
        guard = self.open_guard()
        self.seed_position(guard, "2026-11-12T14:45:00Z")
        self.assertEqual(guard.exit_reason(self.broker.quote()), "MAX_HOLD_SESSIONS")

    def test_pre_close_flatten_on_half_day(self):
        self.now = datetime(2026, 11, 27, 17, 50, tzinfo=timezone.utc)
        guard = self.open_guard()
        self.seed_position(guard, "2026-11-25T14:45:00Z")
        self.assertEqual(guard.exit_reason(self.broker.quote()), "PRE_CLOSE_FLATTEN")

    def test_failed_breakout_not_applied_to_dip_position(self):
        guard = self.open_guard()
        self.seed_position(guard, "2026-11-18T14:45:00Z")
        self.assertIsNone(guard.exit_reason(self.broker.quote(), completed_close=50.))


if __name__ == "__main__":
    unittest.main()
