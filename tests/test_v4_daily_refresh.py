import argparse
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import tea.practice_cli as cli
from test_competition_v4 import daily_rows


class FakeNow(datetime):
    fixed = None

    @classmethod
    def now(cls, tz=None):
        return cls.fixed.astimezone(tz) if tz else cls.fixed


class FakeBroker:
    rows = []

    def __init__(self, **kwargs):
        pass

    def daily_bars(self, symbol="SPY", num=120):
        return list(self.rows)


class DailyRefreshTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "data" / "daily").mkdir(parents=True)
        self.path = self.root / "data" / "daily" / "US_SPY_1d.jsonl"
        patches = [mock.patch.object(cli, "ROOT", self.root),
                   mock.patch.object(cli, "PracticeBroker", FakeBroker),
                   mock.patch.object(cli, "datetime", FakeNow)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.rows = daily_rows(datetime(2026, 11, 17).date(), [700.0 + i for i in range(60)])
        self.rows.append({"ts": "2026-11-18T00:00:00-05:00", "open": 722.0, "high": 723.0,
                          "low": 719.0, "close": 720.0, "volume": 5_000_000})
        FakeBroker.rows = self.rows
        self.path.write_text("\n".join(json.dumps(r) for r in self.rows[:-1]) + "\n"
                             + json.dumps({**self.rows[-1], "close": 721.5}) + "\n")

    def refresh(self, at):
        FakeNow.fixed = at
        with mock.patch("builtins.print"):
            return cli.v4_refresh_daily(argparse.Namespace(days=120))

    def days(self):
        return [json.loads(line)["ts"][:10] for line in self.path.read_text().splitlines()]

    def test_open_session_is_withheld_and_stale_partial_removed(self):
        self.assertEqual(self.refresh(datetime(2026, 11, 18, 16, 36, tzinfo=timezone.utc)), 0)
        self.assertNotIn("2026-11-18", self.days())
        self.assertEqual(self.days()[-1], "2026-11-17")

    def test_closed_session_is_persisted(self):
        self.assertEqual(self.refresh(datetime(2026, 11, 18, 21, 30, tzinfo=timezone.utc)), 0)
        last = json.loads(self.path.read_text().splitlines()[-1])
        self.assertEqual(last["ts"][:10], "2026-11-18")
        self.assertEqual(last["close"], 720.0)


if __name__ == "__main__":
    unittest.main()
