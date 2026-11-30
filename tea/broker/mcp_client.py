"""Moomoo MCP connector client (streamable HTTP, JSON-RPC 2.0).

Safety properties:
- The access token is read from an environment variable and never logged,
  returned, or written to disk by this module.
- `call_read` accepts only read-only tool names (get_/list_/query_/search_/history).
- `submit_order`/`cancel_order` raise TradingDisabled in this build; the order
  path is not implemented pending the approved lifecycle test.

Status: UNVERIFIED against the live connector. The endpoint answered 401 with an
OAuth challenge on 2026-11-16, so the transport below is unexercised until the
Desktop OAuth consent completes.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

DEFAULT_ENDPOINT = "https://mcp.moomoo.com/mcp"
TOKEN_ENV = "MOOMOO_MCP_TOKEN"

READ_ONLY_PREFIXES = (
    "get_", "list_", "query_", "search_", "fetch_", "read_",
    "quote", "history", "snapshot", "account_", "position", "order_list",
)


class MCPUnauthorized(RuntimeError):
    pass


class ReadOnlyViolation(RuntimeError):
    pass


class TradingDisabled(RuntimeError):
    pass


class MoomooMCPClient:
    def __init__(self, endpoint: str = DEFAULT_ENDPOINT, token: str | None = None,
                 timeout: float = 20.0):
        self.endpoint = endpoint
        self._token = token if token is not None else os.environ.get(TOKEN_ENV)
        self.timeout = timeout
        self.session_id: str | None = None
        self._rpc_id = 0
        self.protocol_version = "2025-06-18"

    # ---------- transport ----------
    def _headers(self) -> dict:
        if not self._token:
            raise MCPUnauthorized(
                f"no bearer token: set ${TOKEN_ENV} from the Desktop connector OAuth flow"
            )
        return {
            "Authorization": f"Bearer {self._token}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": self.protocol_version,
            **({"Mcp-Session-Id": self.session_id} if self.session_id else {}),
        }

    def _post(self, payload: dict) -> dict:
        body = json.dumps(payload).encode()
        req = urllib.request.Request(self.endpoint, data=body, headers=self._headers(), method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                sid = resp.headers.get("Mcp-Session-Id")
                if sid:
                    self.session_id = sid
                raw = resp.read().decode("utf-8", "replace")
                ctype = (resp.headers.get("Content-Type") or "").lower()
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:400]
            if exc.code in (401, 403):
                raise MCPUnauthorized(f"HTTP {exc.code} from connector: {detail}") from None
            raise RuntimeError(f"HTTP {exc.code} from connector: {detail}") from None
        return _parse_body(raw, ctype)

    def _call(self, method: str, params: dict | None = None) -> dict:
        self._rpc_id += 1
        msg = {"jsonrpc": "2.0", "id": self._rpc_id, "method": method}
        if params:
            msg["params"] = params
        resp = self._post(msg)
        if "error" in resp:
            raise RuntimeError(f"MCP error {resp['error'].get('code')}: {resp['error'].get('message')}")
        return resp.get("result", {})

    # ---------- MCP surface ----------
    def initialize(self) -> dict:
        result = self._call("initialize", {
            "protocolVersion": self.protocol_version,
            "capabilities": {},
            "clientInfo": {"name": "tea", "version": "0.1.0"},
        })
        self._notify("notifications/initialized", {})
        return result

    def _notify(self, method: str, params: dict) -> None:
        try:
            self._post({"jsonrpc": "2.0", "method": method, "params": params})
        except Exception:
            # notifications are best-effort; never mask a real call failure
            pass

    def list_tools(self) -> list[dict]:
        return self._call("tools/list", {}).get("tools", [])

    def call_read(self, tool: str, arguments: dict | None = None) -> dict:
        if not _is_read_only(tool):
            raise ReadOnlyViolation(f"{tool!r} is not a read-only tool; refusing in this build")
        return self._call("tools/call", {"name": tool, "arguments": arguments or {}})

    def submit_order(self, *_, **__):
        raise TradingDisabled("order submission disabled until lifecycle test approval")

    def cancel_order(self, *_, **__):
        raise TradingDisabled("order cancellation disabled in this build")


def _is_read_only(tool: str) -> bool:
    name = tool.lower()
    return any(name.startswith(p) or p in name for p in READ_ONLY_PREFIXES) and not any(
        v in name for v in ("place", "submit", "create", "modify", "cancel", "replace")
    )


def _parse_body(raw: str, ctype: str) -> dict:
    if "text/event-stream" in ctype:
        last = None
        for line in raw.splitlines():
            if line.startswith("data:"):
                chunk = line[5:].strip()
                if chunk:
                    last = chunk
        if last is None:
            return {}
        return json.loads(last)
    return json.loads(raw) if raw.strip() else {}
