"""Loopback-only, read-only practice dashboard."""
from __future__ import annotations

import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


def create_server(provider, host="127.0.0.1", port=8765, cloud_provider=None, portfolio_provider=None):
    if host != "127.0.0.1":
        raise ValueError("monitor must bind to loopback")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            allowed = {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}
            if self.headers.get("Host") not in allowed:
                self.send_error(403)
                return
            disposition = None
            if self.path == "/":
                content = Path(__file__).with_name("dashboard.html").read_bytes()
                mime = "text/html; charset=utf-8"
            elif self.path in {"/api/status", "/api/qca", "/api/portfolio"}:
                try:
                    selected = {"/api/status": provider, "/api/qca": cloud_provider,
                                "/api/portfolio": portfolio_provider}[self.path]
                    state = selected() if selected else {"status": "NOT_CONFIGURED"}
                    content = json.dumps(state, allow_nan=False).encode()
                except Exception:
                    self.send_error(503, "Monitoring state unavailable")
                    return
                mime = "application/json"
            elif self.path in {"/export/orders.csv", "/export/decisions.csv"}:
                if not portfolio_provider:
                    self.send_error(404)
                    return
                try:
                    from .portfolio import decisions_csv, orders_csv
                    payload = portfolio_provider()
                    text = orders_csv(payload) if self.path == "/export/orders.csv" else decisions_csv(payload)
                except Exception:
                    self.send_error(503, "Export unavailable")
                    return
                content = text.encode()
                mime = "text/csv; charset=utf-8"
                disposition = 'attachment; filename="' + self.path.rsplit("/", 1)[-1] + '"'
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            if disposition:
                self.send_header("Content-Disposition", disposition)
            self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(content)

    return ThreadingHTTPServer((host, port), Handler)


def main():
    from .config import ROOT
    from .forward_client import ForwardClient, ForwardError
    from .portfolio import portfolio_snapshot
    from .practice import DEFAULT_DB, monitor_snapshot
    from .qca_monitor import QCAMonitor
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--qca-snapshot", type=Path, default=ROOT / "logs/session/qca-monitor.json")
    parser.add_argument("--portfolio-snapshot", type=Path, default=ROOT / "logs/session/portfolio-snapshot.json")
    parser.add_argument("--qca-live", action="store_true", help="Read cloud metadata with a privately supplied credential; never starts agents")
    parser.add_argument("--qca-token-file", type=Path)
    args = parser.parse_args()
    if args.qca_token_file and not args.qca_live:
        parser.error("--qca-token-file requires --qca-live")
    try:
        client = ForwardClient(token_file=args.qca_token_file) if args.qca_live else None
    except ForwardError as exc:
        parser.exit(2, str(exc) + "\n")
    runtime = json.loads((ROOT / "config/runtime.json").read_text())
    cloud = QCAMonitor(args.qca_snapshot, runtime["qca_forward"], client=client)
    server = create_server(lambda: monitor_snapshot(args.db), port=args.port, cloud_provider=cloud,
                           portfolio_provider=lambda: portfolio_snapshot(args.db, args.portfolio_snapshot))
    print(f"Read-only dashboard: http://127.0.0.1:{server.server_port}", flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
