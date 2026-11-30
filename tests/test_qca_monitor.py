import copy
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from tea.forward_client import ForwardClient, ForwardError
from tea.qca_monitor import QCAMonitor

ROOT = Path(__file__).resolve().parent.parent
BINDING = json.loads((ROOT / "config/runtime.json").read_text())["qca_forward"]
SNAPSHOT = json.loads((ROOT / "logs/session/qca-monitor.json").read_text())


class QCAMonitorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "snapshot.json"
        self.raw = copy.deepcopy(SNAPSHOT)
        self.now = datetime(2026, 11, 18, 8, 0, tzinfo=timezone.utc)
        self.tick = 100.0
        self.raw["captured_at"] = self.now.isoformat()
        self.save()

    def save(self):
        self.path.write_text(json.dumps(self.raw))

    def monitor(self, client=None):
        return QCAMonitor(self.path, BINDING, client=client,
                          clock=lambda: self.now, monotonic=lambda: self.tick)

    def client(self):
        client = Mock(spec=["monitor_session", "monitor_schedules"])
        by_id = {row["session"]["id"]: row for row in self.raw["sessions"]}
        client.monitor_session.side_effect = lambda sid, **kwargs: (
            copy.deepcopy(by_id[sid]["session"]), copy.deepcopy(by_id[sid]["events"]))
        client.monitor_schedules.return_value = copy.deepcopy(self.raw["schedules"])
        return client

    def test_snapshot_projects_known_evidence(self):
        result = self.monitor()()
        self.assertEqual(result["status"], "AVAILABLE")
        self.assertEqual(result["source_freshness"], "RECENT")
        self.assertEqual(result["mode"], "DESKTOP_CAPTURED_SNAPSHOT")
        self.assertEqual(result["tracked_session_credits"], 2.09)
        self.assertTrue(result["usage_complete"])
        self.assertEqual(result["execution_readiness"], "NOT_VERIFIED")
        self.assertEqual(result["schedules"][0]["status"], "paused")
        self.assertFalse(result["schedules"][0]["automatic"])
        self.assertTrue(all(row["events_truncated"] for row in result["sessions"]))
        self.assertLess(result["sessions"][0]["last_event_at"], result["captured_at"])

    def test_sensitive_and_unknown_fields_never_projected(self):
        marker = "PRIVATE_TEST_MARKER"
        row = self.raw["sessions"][0]
        row["session"]["title"] = marker
        row["session"]["credentials"] = marker
        row["session"]["template"]["system"] = marker
        event = row["events"]["data"][0]
        event.update(content=marker, input=marker, name=marker, type=marker,
                     evaluation=marker, from_template_name=marker)
        self.raw["schedules"]["data"][0].update(name=marker, metadata=marker, sinks=marker)
        self.save()
        result = self.monitor()()
        self.assertEqual(result["status"], "AVAILABLE")
        self.assertNotIn(marker, json.dumps(result))
        self.assertEqual(result["sessions"][0]["events"][0]["type"], "other")

    def test_stale_and_future_capture_are_not_recent(self):
        monitor = self.monitor()
        for delta in (121, -1):
            with self.subTest(delta=delta):
                self.now += timedelta(seconds=delta)
                self.assertEqual(monitor()["source_freshness"], "STALE")
                self.now -= timedelta(seconds=delta)

    def test_missing_snapshot_does_not_expose_path(self):
        self.path = self.path.with_name("PRIVATE_TEST_MARKER.json")
        result = self.monitor()()
        self.assertEqual(result["status"], "UNAVAILABLE")
        self.assertNotIn("PRIVATE_TEST_MARKER", json.dumps(result))

    def test_bad_snapshot_can_recover_without_live_client(self):
        monitor = self.monitor()
        self.path.write_text("not json")
        self.assertEqual(monitor()["status"], "UNAVAILABLE")
        self.save()
        self.assertEqual(monitor()["status"], "AVAILABLE")

    def test_schema_boolean_is_invalid(self):
        self.raw["schema_version"] = True
        self.save()
        self.assertEqual(self.monitor()()["status"], "UNAVAILABLE")

    def test_invalid_bindings_rejected_before_network(self):
        original = copy.deepcopy(self.raw)
        mutations = [
            lambda r: r.update(identity_id="idn_wrong"),
            lambda r: r["sessions"][0]["session"].update(id="sess_untracked"),
            lambda r: r["sessions"][0]["session"].update(identity_id="idn_wrong"),
            lambda r: r["sessions"][0]["session"]["template"].update(id="tmpl_wrong"),
            lambda r: r["sessions"][0].update(role="coordination"),
            lambda r: r["sessions"][0].update(role="unknown"),
            lambda r: r["sessions"].append(r["sessions"][0]),
            lambda r: r["sessions"][0]["events"]["data"][0].update(session_id="sess_wrong"),
            lambda r: r["sessions"][0]["session"]["template"].update(version=True),
            lambda r: r.update(captured_at="2026-11-18T08:00:00"),
        ]
        for mutate in mutations:
            with self.subTest(mutation=mutations.index(mutate)):
                self.raw = copy.deepcopy(original)
                mutate(self.raw)
                self.save()
                client = self.client()
                result = self.monitor(client)()
                self.assertEqual(result["status"], "UNAVAILABLE")
                client.monitor_session.assert_not_called()
                client.monitor_schedules.assert_not_called()

    def test_duplicate_events_and_schedules_rejected(self):
        original = copy.deepcopy(self.raw)
        for field in ("events", "schedules"):
            with self.subTest(field=field):
                self.raw = copy.deepcopy(original)
                rows = (self.raw["sessions"][0]["events"]["data"] if field == "events"
                        else self.raw["schedules"]["data"])
                rows.append(rows[0])
                self.save()
                self.assertEqual(self.monitor()()["status"], "UNAVAILABLE")

    def test_invalid_usage_rejected(self):
        for value in (float("nan"), float("inf"), -1, True, "secret-not-a-number"):
            with self.subTest(value=value):
                self.raw["sessions"][0]["session"]["usage"]["total_credits"] = value
                self.save()
                self.assertEqual(self.monitor()()["status"], "UNAVAILABLE")

    def test_usage_sum_overflow_rejected(self):
        for row in self.raw["sessions"]:
            row["session"]["usage"]["total_credits"] = 1e308
        self.save()
        self.assertEqual(self.monitor()()["status"], "UNAVAILABLE")

    def test_missing_usage_is_explicitly_incomplete(self):
        self.raw["sessions"][0]["session"].pop("usage")
        self.save()
        result = self.monitor()()
        self.assertFalse(result["usage_complete"])
        self.assertEqual(result["tracked_session_credits"], 1.43)

    def test_invalid_page_and_timestamp_rejected(self):
        original = copy.deepcopy(self.raw)
        for value in ("has_more", "processed_at"):
            self.raw = copy.deepcopy(original)
            page = self.raw["sessions"][0]["events"]
            if value == "has_more":
                page["has_more"] = 1
            else:
                page["data"][0]["processed_at"] = "not-a-timestamp"
            self.save()
            self.assertEqual(self.monitor()()["status"], "UNAVAILABLE")

    def test_snapshot_size_bounded(self):
        self.path.write_bytes(b" " * (2 * 1024 * 1024 + 1))
        self.assertEqual(self.monitor()()["status"], "UNAVAILABLE")

    def test_live_reads_cached_for_sixty_seconds(self):
        client = self.client()
        monitor = self.monitor(client)
        first = monitor()
        self.assertEqual(first["mode"], "LIVE_READ_ONLY_API")
        self.assertEqual(client.monitor_session.call_count, 3)
        self.tick += 59
        self.now += timedelta(seconds=59)
        self.assertEqual(monitor()["source_age_seconds"], 59)
        self.assertEqual(client.monitor_session.call_count, 3)
        self.tick += 1
        self.now += timedelta(seconds=1)
        self.assertEqual(monitor()["source_age_seconds"], 0)
        self.assertEqual(client.monitor_session.call_count, 6)
        self.assertEqual(client.monitor_schedules.call_count, 2)

    def test_concurrent_requests_share_one_read(self):
        client = self.client()
        monitor = self.monitor(client)
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda _: monitor(), range(8)))
        self.assertTrue(all(result["status"] == "AVAILABLE" for result in results))
        self.assertEqual(client.monitor_session.call_count, 3)
        client.monitor_schedules.assert_called_once()

    def test_failed_live_read_clears_and_halts_without_retry(self):
        client = self.client()
        monitor = self.monitor(client)
        self.assertEqual(monitor()["status"], "AVAILABLE")
        client.monitor_session.side_effect = ForwardError("PRIVATE_TEST_MARKER")
        self.tick += 60
        failed = monitor()
        self.assertEqual(failed["status"], "UNAVAILABLE")
        self.assertEqual(failed["sessions"], [])
        self.assertTrue(failed["auto_refresh_halted"])
        self.assertNotIn("PRIVATE_TEST_MARKER", json.dumps(failed))
        count = client.monitor_session.call_count
        self.tick += 600
        self.assertEqual(monitor(), failed)
        self.assertEqual(client.monitor_session.call_count, count)

    def test_bad_live_binding_stops_subsequent_session_reads(self):
        client = self.client()
        bad = copy.deepcopy(self.raw["sessions"][0])
        bad["session"]["identity_id"] = "idn_wrong"
        client.monitor_session.side_effect = None
        client.monitor_session.return_value = (bad["session"], bad["events"])
        result = self.monitor(client)()
        self.assertEqual(result["status"], "UNAVAILABLE")
        client.monitor_session.assert_called_once()
        client.monitor_schedules.assert_not_called()

    def test_active_automatic_trigger_is_visible(self):
        plan = self.raw["schedules"]["data"][0]
        plan.update(status="active", trigger_policy={"type":"cron", "upcoming_runs_at":[]})
        self.raw["schedules"]["has_more"] = True
        self.save()
        result = self.monitor()()
        self.assertTrue(result["schedules"][0]["automatic"])
        self.assertTrue(result["schedules_truncated"])


class ForwardMonitorTransportTests(unittest.TestCase):
    def setUp(self):
        with patch("tea.forward_client.private_token", return_value="dummy-test-only-token"):
            self.client = ForwardClient()
        self.row = copy.deepcopy(SNAPSHOT["sessions"][0])

    def read_session(self):
        session = self.row["session"]
        return self.client.monitor_session(session["id"], identity_id=session["identity_id"],
                                           template_id=session["template"]["id"])

    def test_monitor_methods_only_send_get(self):
        responses = [self.row["session"], self.row["events"], SNAPSHOT["schedules"]]
        requests = []
        def opened(request, **kwargs):
            requests.append(request)
            response = Mock()
            response.status = 200
            response.read.return_value = json.dumps(responses.pop(0)).encode()
            context = Mock()
            context.__enter__ = Mock(return_value=response)
            context.__exit__ = Mock(return_value=False)
            return context
        self.client._opener.open = opened
        self.read_session()
        self.client.monitor_schedules(BINDING["identity_id"])
        self.assertTrue(all(req.method == "GET" and req.data is None for req in requests))
        self.assertTrue(all(urlsplit(req.full_url).hostname == "api.qoder.com" for req in requests))
        query = parse_qs(urlsplit(requests[1].full_url).query)
        self.assertEqual(query["include_thinking"], ["false"])
        self.assertEqual(query["limit"], ["30"])
        self.assertEqual(query["order"], ["desc"])

    def test_response_binding_checked_before_event_read(self):
        for field in ("id", "identity_id", "template"):
            bad = copy.deepcopy(self.row["session"])
            bad[field] = {"id":"tmpl_wrong"} if field == "template" else field.split('_')[0] + "_wrong"
            with patch.object(self.client, "_request", return_value=bad) as request:
                with self.assertRaises(ForwardError):
                    self.read_session()
                request.assert_called_once()

    def test_identifier_rejected_before_network(self):
        with patch.object(self.client, "_request") as request:
            with self.assertRaises(ForwardError):
                self.client.monitor_session("../secrets", identity_id=BINDING["identity_id"],
                                            template_id=BINDING["templates"]["scout"])
            request.assert_not_called()


if __name__ == "__main__":
    unittest.main()
