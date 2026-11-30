import copy
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from _helpers import make_config
from tea.config import Config
from tea.practice import PracticeGuard, PracticeBlocked, fingerprint
from tea.scout import build_proposal, stamp
from tea.strategies.base import Bar

ET = timezone(timedelta(hours=-5), "ET")
TEMPLATES = Config.load().runtime["qca_forward"]["templates"]


def policy_v4():
    policy = json.loads((Path(__file__).resolve().parents[1] / "config" / "competition_v4.json").read_text())
    policy["kill_switch"] = False
    return policy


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


def session_bars(day, close=96.0):
    start = datetime(day.year, day.month, day.day, 9, 30, tzinfo=ET)
    return [Bar((start + timedelta(minutes=5 * i)).isoformat(), close - .2, close + .1,
                close - .3, close, 1000 + i) for i in range(75)]


class Broker:
    def __init__(self, cfg, now, bars):
        self.cfg, self.now, self.bars = cfg, now, bars
        self.submitted = []

    def snapshot(self):
        return {"account_alias": "competition", "account_fingerprint": fingerprint(self.cfg, "competition"),
                "simulated": True, "market_id": 100, "complete": True,
                "captured_at": stamp(self.now()), "cash": 100000., "free_cash": 100000.,
                "total_assets": 100000., "positions": {}, "orders": []}

    def quote(self, symbol="SPY"):
        return {"symbol": symbol, "bid": 96., "ask": 96.02, "captured_at": stamp(self.now())}

    def bars_for(self, symbol="SPY"):
        return self.bars

    def submit(self, intent, cid, before_send=None):
        if before_send:
            before_send()
        self.submitted.append(cid)
        return {"broker_order_id": "B-" + cid[:8]}


class QcaDecisionGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        (self.dir / "US_SPY_1d.jsonl").write_text("\n".join(
            json.dumps(r) for r in daily_rows(datetime(2026, 11, 18).date(), DIP_CLOSES)))
        import tea.scout as scout
        self._saved = scout.DAILY_DIR
        scout.DAILY_DIR = self.dir
        self.addCleanup(setattr, scout, "DAILY_DIR", self._saved)
        self.cfg = make_config(competition_id="PAPER-9977")
        self.policy = policy_v4()
        self.now = datetime(2026, 11, 19, 20, 46, tzinfo=timezone.utc)
        self.bars = session_bars(datetime(2026, 11, 19).date())
        self.proposal = build_proposal(self.bars, self.policy, self.now)
        self.approval = self.dir / "0019.json"
        self.approval.write_text(json.dumps({
            "kind": "competition_autonomous_probation_run", "status": "APPROVED", "approved_by": "human",
            "run_id": "test-v4", "account_alias": "competition",
            "account_fingerprint": fingerprint(self.cfg, "competition"),
            "symbols": ["SPY"], "sides": ["BUY", "SELL"], "max_qty_per_order": 400,
            "max_orders_per_run": 30, "allow_estimated_fees": True, "allow_overnight": True,
            "valid_from": stamp(self.now - timedelta(days=2)),
            "valid_until": stamp(self.now + timedelta(days=3))}))
        self.artifact_path = self.dir / "qca-decision.json"
        self.broker = Broker(self.cfg, lambda: self.now, self.bars)

    def artifact(self, **patch):
        data = {"version": 1, "source": "qca_forward_session",
                "session_id": "sess_testdecision000000000001",
                "guard_template_id": TEMPLATES["portfolio_guard"],
                "scout_template_id": TEMPLATES["scout"],
                "decision": "ENTER", "symbol": "SPY", "strategy": "dip_hold",
                "proposal": copy.deepcopy(self.proposal),
                "decided_at_utc": stamp(self.now - timedelta(minutes=5)),
                "event_ids": ["evt_testscout0000000000001", "evt_testguard0000000000001"]}
        data.update(patch)
        self.artifact_path.write_text(json.dumps(data))
        return data

    def open_guard(self, artifact=True):
        guard = PracticeGuard(self.dir / "practice.db", cfg=self.cfg, policy=copy.deepcopy(self.policy),
                              now=lambda: self.now, approval_dir=self.dir, account_alias="competition",
                              run_approval=self.approval,
                              qca_decision=self.artifact_path if artifact else None).__enter__()
        self.addCleanup(guard.__exit__, None, None, None)
        guard.initialize(self.broker.snapshot())
        return guard

    def test_missing_artifact_blocks_entry(self):
        guard = self.open_guard(artifact=False)
        with self.assertRaisesRegex(PracticeBlocked, "QCA_DECISION_REQUIRED"):
            guard.submit(self.broker, self.proposal, self.broker.quote(), bars=self.bars)
        self.assertEqual(self.broker.submitted, [])

    def test_no_trade_artifact_blocks_entry(self):
        self.artifact(decision="NO_TRADE", proposal=None)
        guard = self.open_guard()
        with self.assertRaisesRegex(PracticeBlocked, "QCA_DECISION_NO_TRADE"):
            guard.submit(self.broker, self.proposal, self.broker.quote(), bars=self.bars)

    def test_enter_artifact_authorizes_matching_entry(self):
        self.artifact()
        guard = self.open_guard()
        result = guard.submit(self.broker, self.proposal, self.broker.quote(), bars=self.bars)
        self.assertEqual(result["status"], "SUBMITTED")
        codes = [r["code"] for r in guard.db.execute("SELECT code FROM decisions ORDER BY seq")]
        self.assertIn("ENTRY_AUTHORIZED", codes)

    def test_proposal_mismatch_blocks_entry(self):
        self.artifact(proposal={**self.proposal, "entry": 95.5})
        guard = self.open_guard()
        with self.assertRaisesRegex(PracticeBlocked, "QCA_DECISION_PROPOSAL_MISMATCH"):
            guard.submit(self.broker, self.proposal, self.broker.quote(), bars=self.bars)

    def test_small_entry_drift_is_authorized(self):
        self.artifact(proposal={**self.proposal, "entry": 96.15})
        guard = self.open_guard()
        result = guard.submit(self.broker, self.proposal, self.broker.quote(), bars=self.bars)
        self.assertEqual(result["status"], "SUBMITTED")

    def test_target_mismatch_blocks_entry(self):
        self.artifact(proposal={**self.proposal, "target": round(self.proposal["target"] + 1, 2)})
        guard = self.open_guard()
        with self.assertRaisesRegex(PracticeBlocked, "QCA_DECISION_PROPOSAL_MISMATCH"):
            guard.submit(self.broker, self.proposal, self.broker.quote(), bars=self.bars)

    def test_foreign_template_blocks_entry(self):
        self.artifact(guard_template_id="tmpl_foreign000000000000")
        guard = self.open_guard()
        with self.assertRaisesRegex(PracticeBlocked, "QCA_DECISION_INVALID"):
            guard.submit(self.broker, self.proposal, self.broker.quote(), bars=self.bars)

    def test_stale_artifact_blocks_entry(self):
        self.artifact(decided_at_utc=stamp(self.now - timedelta(hours=8)))
        guard = self.open_guard()
        with self.assertRaisesRegex(PracticeBlocked, "QCA_DECISION_STALE"):
            guard.submit(self.broker, self.proposal, self.broker.quote(), bars=self.bars)

    def test_exit_does_not_require_artifact(self):
        guard = self.open_guard(artifact=False)
        with guard.db:
            guard.db.execute("INSERT INTO positions VALUES (?,?,?,?,?,?,?,?,?)",
                             ("SPY", 10, 96., 91.2, 99.4, 0.0, "2026-11-18T14:45:00Z", "entry-cid", "strategy"))
            guard.db.execute("INSERT INTO orders(cid,logical_key,created_at,day,side,symbol,qty,price,status,"
                             "filled_qty,approval_id,proposal) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                             ("entry-cid", "spy-entry", stamp(self.now), "2026-11-18", "BUY", "SPY", 10, 96.,
                              "FILLED", 10, "test-v4",
                              json.dumps({"symbol": "SPY", "strategy": "dip_hold",
                                          "bar_ts": "2026-11-18T14:45:00Z", "stop": 91.2, "target": 99.4})))
            guard._set("cash", 95000.)
            guard._set("broker_free_cash", 95000.)
            guard._set("reconciliation", {"verdict": "CLEAN", "problems": [], "captured_at": stamp(self.now)})
        result = guard.submit(self.broker, {"symbol": "SPY", "strategy": "dip_hold"}, self.broker.quote(),
                              side="SELL")
        self.assertEqual(result["status"], "SUBMITTED")

    def run_cli(self, now=None):
        from contextlib import redirect_stdout
        from io import StringIO
        from tea import qca_decision
        policy_path = self.dir / "policy.json"
        policy_path.write_text(json.dumps(self.policy))
        out = StringIO()
        with redirect_stdout(out):
            code = qca_decision.main(["--check", str(self.artifact_path), "--policy", str(policy_path),
                                      "--now", stamp(now or self.now)])
        return code, json.loads(out.getvalue())

    def test_cli_accepts_valid_artifact(self):
        self.artifact()
        code, out = self.run_cli()
        self.assertEqual(code, 0)
        self.assertEqual(out["status"], "ACCEPTED")
        self.assertEqual(out["decision"], "ENTER")
        self.assertEqual(out["event_ids"], 2)

    def test_cli_rejects_stale_artifact(self):
        self.artifact(decided_at_utc=stamp(self.now - timedelta(hours=8)))
        code, out = self.run_cli()
        self.assertEqual(code, 2)
        self.assertEqual(out["status"], "REJECTED")
        self.assertEqual(out["code"], "QCA_DECISION_STALE")

    def test_cli_rejects_unreadable_artifact(self):
        self.artifact_path.write_text("{}")
        code, out = self.run_cli()
        self.assertEqual(code, 2)
        self.assertEqual(out["code"], "QCA_DECISION_INVALID")


if __name__ == "__main__":
    unittest.main()
