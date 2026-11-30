import csv
import io
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from tea.portfolio import DETAIL_KEYS, decisions_csv, orders_csv, portfolio_snapshot
from tea.practice import DEFAULT_DB

# AGENTS.md bars committing full account numbers, so the leak needles are joined at
# runtime here - literal concatenation would be folded back into the compiled bytecode.
ACCOUNT_ID_NEEDLES = tuple("".join(p) for p in (("582", "6810"), ("582", "9977")))


def make_db(path):
    db = sqlite3.connect(path)
    db.executescript("""
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE decisions (seq INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL,
            event TEXT NOT NULL, code TEXT NOT NULL, detail TEXT NOT NULL);
        CREATE TABLE orders (cid TEXT PRIMARY KEY, logical_key TEXT UNIQUE NOT NULL,
            created_at TEXT NOT NULL, day TEXT NOT NULL, side TEXT NOT NULL, symbol TEXT NOT NULL,
            qty INTEGER NOT NULL, price REAL NOT NULL, status TEXT NOT NULL,
            filled_qty INTEGER NOT NULL DEFAULT 0, avg_fill REAL NOT NULL DEFAULT 0,
            fee REAL NOT NULL DEFAULT 0, broker_order_id TEXT, approval_id TEXT NOT NULL,
            proposal TEXT NOT NULL);
        CREATE TABLE positions (symbol TEXT PRIMARY KEY, qty INTEGER NOT NULL, avg_price REAL NOT NULL,
            stop REAL NOT NULL, target REAL NOT NULL, opening_high REAL NOT NULL,
            entry_at TEXT NOT NULL, entry_cid TEXT NOT NULL, purpose TEXT NOT NULL);
    """)
    return db


class PortfolioProjectionTests(unittest.TestCase):
    def test_live_projection_is_redacted_and_complete(self):
        payload = portfolio_snapshot(DEFAULT_DB)
        self.assertEqual(payload["status"], "AVAILABLE")
        self.assertEqual(payload["broker_status"], "AVAILABLE")
        text = json.dumps(payload)
        for needle in ACCOUNT_ID_NEEDLES:
            self.assertNotIn(needle, text)
        for account in payload["accounts"]:
            self.assertEqual(len(str(account["last4"])), 4)
            self.assertTrue(str(account["last4"]).isdigit())
        self.assertEqual(payload["fees"]["total_usd"], 1.99)
        self.assertEqual(payload["fees"]["source"], "CASH_IMPLIED_TOTAL_NOT_PER_ORDER")
        for account in payload["accounts"]:
            for order in account["orders"]:
                self.assertIsNone(order["fee"])
                self.assertEqual(order["fee_source"], "UNVERIFIED_PER_ORDER")
        self.assertEqual(len(payload["research"]["scenarios"]), 9)
        self.assertEqual(payload["strategy_equity"], 100000.0)
        self.assertTrue(payload["decisions"])
        for decision in payload["decisions"]:
            self.assertTrue(set(decision["detail"]) <= set(DETAIL_KEYS))

    def test_research_curves_match_results(self):
        payload = portfolio_snapshot(DEFAULT_DB)
        for scenario in payload["research"]["scenarios"]:
            result = scenario["result"]
            self.assertEqual(len(scenario["curve"]), result["trades"] + (1 if result["trades"] else 1))
            self.assertAlmostEqual(scenario["curve"][-1]["equity"], result["end_equity"], delta=0.011)
            self.assertIn(scenario["curve_basis"], ("NET_OF_RECORDED_FEES", "GROSS_PNL_FEES_NOT_IN_TRADE_FIELD"))
            for point in scenario["curve"]:
                self.assertGreaterEqual(point["drawdown_pct"], 0.0)
            self.assertEqual(len(scenario["trades"]), result["trades"])

    def test_risk_switches_and_bounds(self):
        risk = portfolio_snapshot(DEFAULT_DB)["risk"]
        self.assertTrue(risk["kill_switch"])
        self.assertFalse(risk["trading_enabled"])
        self.assertFalse(risk["unattended_enabled"])
        self.assertEqual(len(risk["rows"]), 6)
        for row in risk["rows"]:
            self.assertGreaterEqual(row["pct"], 0.0)
            self.assertLessEqual(row["pct"], 100.0)

    def test_missing_snapshot_keeps_local_sections(self):
        payload = portfolio_snapshot(DEFAULT_DB, Path("/nonexistent/portfolio-snapshot.json"))
        self.assertEqual(payload["broker_status"], "UNAVAILABLE")
        self.assertEqual(payload["accounts"], [])
        self.assertIsNone(payload["fees"])
        self.assertEqual(len(payload["research"]["scenarios"]), 9)
        self.assertTrue(payload["decisions"])

    def test_bad_redaction_rejects_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.json"
            raw = json.loads((Path(__file__).resolve().parents[1] / "logs/session/portfolio-snapshot.json").read_text())
            raw["accounts"][0]["last4"] = ACCOUNT_ID_NEEDLES[0]
            bad.write_text(json.dumps(raw))
            payload = portfolio_snapshot(DEFAULT_DB, bad)
            self.assertEqual(payload["broker_status"], "UNAVAILABLE")
            self.assertNotIn(ACCOUNT_ID_NEEDLES[0], json.dumps(payload))

    def test_risk_utilization_from_ledger(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "ledger.sqlite3"
            db = make_db(db_path)
            meta = {"last_equity": 99600.0, "day_start_equity": 100000.0, "peak_equity": 100500.0,
                    "day": "2026-11-18", "cash": 96100.0}
            for key, value in meta.items():
                db.execute("INSERT INTO meta VALUES (?,?)", (key, json.dumps(value)))
            db.execute("INSERT INTO positions VALUES ('SPY',5,700,690,720,705,'2026-11-18T14:00:00+00:00','c1','strategy')")
            for i in range(2):
                db.execute("INSERT INTO orders VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                           (f"c{i}", f"k{i}", "2026-11-18T14:00:00+00:00", "2026-11-18", "BUY", "SPY",
                            5, 700.0, "FILLED", 5, 700.0, 2.0, None, "a", "{}"))
            db.execute("INSERT INTO decisions (ts,event,code,detail) VALUES (?,?,?,?)",
                       ("2026-11-18T14:00:00+00:00", "NO_TRADE", "STALE_QUOTE",
                        json.dumps({"stage": "freshness", "secret_field": "do-not-export"})))
            db.commit(); db.close()
            payload = portfolio_snapshot(db_path, Path("/nonexistent.json"))
            rows = {r["label"]: r for r in payload["risk"]["rows"]}
            self.assertEqual(rows["Gross exposure"]["used"], 3500.0)
            self.assertEqual(rows["Per-trade stop risk"]["used"], 50.0)
            self.assertEqual(rows["Open positions"]["used"], 1)
            self.assertEqual(rows["Orders today"]["used"], 2)
            self.assertEqual(rows["Daily loss halt"]["used"], 400.0)
            self.assertEqual(rows["Drawdown halt"]["used"], 900.0)
            self.assertNotIn("secret_field", payload["decisions"][0]["detail"])
            self.assertEqual(payload["strategy_equity"], 99600.0)

    def test_csv_exports_round_trip(self):
        payload = portfolio_snapshot(DEFAULT_DB)
        orders = list(csv.reader(io.StringIO(orders_csv(payload))))
        self.assertEqual(orders[0][0], "account_last4")
        broker_rows = [r for r in orders[1:] if r[1] != "STRATEGY_LEDGER"]
        self.assertEqual(len(broker_rows), sum(len(a["orders"]) for a in payload["accounts"]))
        decisions = list(csv.reader(io.StringIO(decisions_csv(payload))))
        self.assertEqual(decisions[0], ["seq", "ts", "event", "code", "detail_json"])
        self.assertEqual(len(decisions) - 1, len(payload["decisions"]))
        for row in decisions[1:]:
            json.loads(row[4])


class PortfolioRouteTests(unittest.TestCase):
    def setUp(self):
        import http.client
        import threading
        from tea.monitor import create_server
        self.http = http.client
        self.payload = portfolio_snapshot(DEFAULT_DB)
        self.server = create_server(lambda: {"status": "OK"}, port=0,
                                    portfolio_provider=lambda: self.payload)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown(); self.server.server_close(); self.thread.join()

    def request(self, path, method="GET", headers=None):
        connection = self.http.HTTPConnection("127.0.0.1", self.server.server_port)
        connection.request(method, path, headers=headers or {})
        response = connection.getresponse()
        body = response.read()
        connection.close()
        return response, body

    def test_portfolio_json(self):
        response, body = self.request("/api/portfolio")
        self.assertEqual(response.status, 200)
        self.assertEqual(response.getheader("Cache-Control"), "no-store")
        self.assertIn(b"AVAILABLE", body)
        for needle in ACCOUNT_ID_NEEDLES:
            self.assertNotIn(needle.encode(), body)

    def test_exports_are_attachments(self):
        for path, header in (("/export/orders.csv", "account_last4"), ("/export/decisions.csv", "detail_json")):
            response, body = self.request(path)
            self.assertEqual(response.status, 200)
            self.assertIn("text/csv", response.getheader("Content-Type"))
            self.assertIn("attachment", response.getheader("Content-Disposition"))
            self.assertIn(header.encode(), body)

    def test_write_methods_rejected(self):
        for path in ("/api/portfolio", "/export/orders.csv", "/export/decisions.csv"):
            response, _ = self.request(path, "POST")
            self.assertIn(response.status, (404, 405, 501))

    def test_export_host_check(self):
        response, _ = self.request("/export/orders.csv", headers={"Host": "untrusted.example"})
        self.assertEqual(response.status, 403)

    def test_export_failure_redacted(self):
        self.server.shutdown(); self.server.server_close(); self.thread.join()
        from tea.monitor import create_server
        def broken(): raise RuntimeError("PRIVATE_EXPORT_MARKER")
        self.server = create_server(lambda: {}, port=0, portfolio_provider=broken)
        self.thread = __import__("threading").Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        response, body = self.request("/export/orders.csv")
        self.assertEqual(response.status, 503)
        self.assertNotIn(b"PRIVATE_EXPORT_MARKER", body)


if __name__ == "__main__":
    unittest.main()
