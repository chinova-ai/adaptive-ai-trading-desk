import http.client
import threading
import unittest
from tea.monitor import create_server


class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.server = create_server(lambda: {"status": "NOT_INITIALIZED", "strategy_budget": 100000}, port=0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def request(self, path, method="GET", headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port)
        connection.request(method, path, headers=headers or {})
        response = connection.getresponse()
        body = response.read()
        connection.close()
        return response, body

    def test_page_and_status(self):
        response, page = self.request("/")
        self.assertEqual(response.status, 200)
        self.assertIn(b"No continuous stop protection", page)
        self.assertIn(b"textContent", page)
        self.assertNotIn(b"innerHTML", page)
        response, body = self.request("/api/status")
        self.assertEqual(response.status, 200)
        self.assertEqual(response.getheader("Cache-Control"), "no-store")
        self.assertIn(b"100000", body)

    def test_no_write_endpoint(self):
        for path in ("/api/status", "/api/qca"):
            response, _ = self.request(path, "POST")
            self.assertEqual(response.status, 501)

    def test_cloud_unconfigured_is_explicit(self):
        response, body = self.request("/api/qca")
        self.assertEqual(response.status, 200)
        self.assertIn(b"NOT_CONFIGURED", body)
        self.assertEqual(response.getheader("Cache-Control"), "no-store")

    def test_cloud_route_and_practice_failure_are_independent(self):
        self.server.shutdown(); self.server.server_close(); self.thread.join()
        def unavailable(): raise RuntimeError("PRIVATE_TEST_MARKER")
        self.server = create_server(unavailable, port=0, cloud_provider=lambda: {"status":"AVAILABLE"})
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        response, body = self.request("/api/qca")
        self.assertEqual(response.status, 200)
        self.assertIn(b"AVAILABLE", body)
        response, body = self.request("/api/status")
        self.assertEqual(response.status, 503)
        self.assertNotIn(b"PRIVATE_TEST_MARKER", body)

    def test_cloud_failure_is_redacted(self):
        self.server.shutdown(); self.server.server_close(); self.thread.join()
        def unavailable(): raise RuntimeError("PRIVATE_TEST_MARKER")
        self.server = create_server(lambda: {}, port=0, cloud_provider=unavailable)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        response, body = self.request("/api/qca")
        self.assertEqual(response.status, 503)
        self.assertNotIn(b"PRIVATE_TEST_MARKER", body)
        response, _ = self.request("/api/status")
        self.assertEqual(response.status, 200)

    def test_portfolio_unconfigured_and_exports_absent(self):
        response, body = self.request("/api/portfolio")
        self.assertEqual(response.status, 200)
        self.assertIn(b"NOT_CONFIGURED", body)
        for path in ("/export/orders.csv", "/export/decisions.csv"):
            response, _ = self.request(path)
            self.assertEqual(response.status, 404)
        response, _ = self.request("/api/portfolio", "POST")
        self.assertEqual(response.status, 501)

    def test_no_file_traversal(self):
        response, _ = self.request("/../config/accounts.json")
        self.assertEqual(response.status, 404)

    def test_dns_rebinding_host_denied(self):
        response, _ = self.request("/api/status", headers={"Host": "untrusted.example"})
        self.assertEqual(response.status, 403)

    def test_nonloopback_binding_denied(self):
        with self.assertRaises(ValueError):
            create_server(lambda: {}, host="0.0.0.0")

    def test_provider_failure_shows_unavailable(self):
        self.server.shutdown(); self.server.server_close(); self.thread.join()
        def unavailable(): raise RuntimeError("do not reveal this detail")
        self.server = create_server(unavailable, port=0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        response, body = self.request("/api/status")
        self.assertEqual(response.status, 503)
        self.assertNotIn(b"do not reveal", body)
