"""Outbound-only Forward transport; credentials and server errors stay private."""
from __future__ import annotations

import http.client
import json
import math
import os
import re
import stat
import urllib.error
import urllib.parse
import urllib.request

ORIGIN = "https://api.qoder.com"
MAX_BYTES = 2 * 1024 * 1024


class ForwardError(RuntimeError):
    def __init__(self, code, *, uncertain=False):
        super().__init__(code)
        self.uncertain = uncertain


def identifier(value, prefix):
    if not isinstance(value, str) or not re.fullmatch(prefix + r"_[A-Za-z0-9_-]{1,120}", value):
        raise ForwardError("FORWARD_IDENTIFIER_INVALID")
    return value


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError()
        result[key] = value
    return result


def _invalid_number(value):
    raise ValueError()


def private_token(path=None):
    try:
        if path is None:
            values = {os.environ[key] for key in ("QODER_ACCESS_TOKEN", "QODER_PAT") if os.environ.get(key)}
            if len(values) != 1:
                raise ForwardError("FORWARD_CREDENTIAL_REQUIRED")
            token = values.pop()
        else:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as source:
                info = os.fstat(source.fileno())
                if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                        or info.st_mode & 0o077 or info.st_size > 8192):
                    raise ForwardError("FORWARD_CREDENTIAL_FILE_UNSAFE")
                token = source.read(8193).decode("ascii").strip()
        if not re.fullmatch(r"[A-Za-z0-9._~+-]{16,8192}", token):
            raise ForwardError("FORWARD_CREDENTIAL_INVALID")
        return token
    except (OSError, UnicodeError):
        raise ForwardError("FORWARD_CREDENTIAL_FILE_UNSAFE") from None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class ForwardClient:
    def __init__(self, *, token_file=None, timeout=10):
        if not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or not 0 < timeout <= 25:
            raise ForwardError("FORWARD_TIMEOUT_INVALID")
        self._token = private_token(token_file)
        self.timeout = timeout
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())

    def _request(self, method, path, body=None, key=None):
        headers = {"Authorization": "Bearer " + self._token, "Accept": "application/json"}
        data = None
        if method == "POST":
            if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{8,128}", key):
                raise ForwardError("FORWARD_IDEMPOTENCY_KEY_REQUIRED")
            headers.update({"Content-Type": "application/json", "Idempotency-Key": key})
            data = canonical(body).encode()
            if len(data) > MAX_BYTES:
                raise ForwardError("FORWARD_REQUEST_TOO_LARGE")
        req = urllib.request.Request(ORIGIN + "/api/v1/forward/" + path,
                                     data=data, headers=headers, method=method)
        write = method == "POST"
        try:
            with self._opener.open(req, timeout=self.timeout) as response:
                if response.status != 200 and not (write and response.status == 201):
                    raise ForwardError("FORWARD_HTTP_UNEXPECTED", uncertain=write)
                raw = response.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                raise ForwardError("FORWARD_RESPONSE_TOO_LARGE", uncertain=write)
            result = json.loads(raw, object_pairs_hook=_object, parse_constant=_invalid_number)
            if not isinstance(result, dict):
                raise ValueError()
            return result
        except urllib.error.HTTPError as exc:
            code = exc.code
            exc.close()
            if code in (401, 403):
                raise ForwardError("FORWARD_PERMISSION_DENIED") from None
            if 300 <= code < 400:
                raise ForwardError("FORWARD_REDIRECT_DENIED", uncertain=write) from None
            raise ForwardError("FORWARD_HTTP_REJECTED" if 400 <= code < 500 and code != 408
                               else "FORWARD_HTTP_UNCERTAIN", uncertain=write and (code == 408 or code >= 500)) from None
        except (OSError, urllib.error.URLError, http.client.HTTPException):
            raise ForwardError("FORWARD_TRANSPORT_UNCERTAIN", uncertain=write) from None
        except (ValueError, UnicodeError, RecursionError):
            raise ForwardError("FORWARD_RESPONSE_INVALID", uncertain=write) from None

    @staticmethod
    def _session(raw):
        try:
            return {"id": identifier(raw["id"], "sess"),
                    "identity_id": identifier(raw["identity_id"], "idn"),
                    "template": {"id": identifier(raw["template"]["id"], "tmpl")},
                    "status": raw["status"], "archived_at": raw.get("archived_at")}
        except (KeyError, TypeError):
            raise ForwardError("FORWARD_SESSION_INVALID") from None

    def get_session(self, session_id):
        sid = identifier(session_id, "sess")
        result = self._session(self._request("GET", "sessions/" + sid))
        if result["id"] != sid:
            raise ForwardError("FORWARD_SESSION_BINDING_MISMATCH")
        return result

    def create_session(self, identity_id, template_id, *, key, title, credit_limit):
        identifier(identity_id, "idn")
        identifier(template_id, "tmpl")
        if (not isinstance(credit_limit, str) or not re.fullmatch(r"\d{1,12}(\.\d{1,2})?", credit_limit)
                or float(credit_limit) <= 0 or not isinstance(title, str) or not 1 <= len(title) <= 120):
            raise ForwardError("FORWARD_SESSION_REQUEST_INVALID")
        raw = self._request("POST", "sessions", {"identity_id": identity_id, "template_id": template_id,
                            "title": title, "budget": {"type": "limit", "max_credit_cost": credit_limit}}, key)
        try:
            result = self._session(raw)
            if result["identity_id"] != identity_id or result["template"]["id"] != template_id:
                raise ForwardError("FORWARD_SESSION_BINDING_MISMATCH")
            return result
        except ForwardError:
            raise ForwardError("FORWARD_SESSION_ACK_UNCERTAIN", uncertain=True) from None

    def list_events(self, session_id, *, after_id=None):
        sid = identifier(session_id, "sess")
        query = {"limit": 100, "order": "asc", "include_tool_calls": "true"}
        if after_id:
            query["after_id"] = identifier(after_id, "evt")
        result = self._request("GET", "sessions/" + sid + "/events?" + urllib.parse.urlencode(query))
        try:
            rows = result["data"]
            if not isinstance(rows, list) or len(rows) > 100 or not isinstance(result["has_more"], bool):
                raise ValueError()
            ids = []
            for event in rows:
                ids.append(identifier(event["id"], "evt"))
                if event["session_id"] != sid or not isinstance(event["type"], str):
                    raise ValueError()
            if (len(set(ids)) != len(ids) or after_id in ids
                    or result.get("last_id") != (ids[-1] if ids else None)
                    or result.get("first_id") != (ids[0] if ids else None)
                    or (result["has_more"] and not ids)):
                raise ValueError()
            return result
        except (KeyError, TypeError, ValueError):
            raise ForwardError("FORWARD_EVENT_PAGE_INVALID") from None

    def monitor_session(self, session_id, *, identity_id, template_id):
        sid = identifier(session_id, "sess")
        identifier(identity_id, "idn")
        identifier(template_id, "tmpl")
        session = self._request("GET", "sessions/" + sid)
        verified = self._session(session)
        if (verified["id"] != sid or verified["identity_id"] != identity_id
                or verified["template"]["id"] != template_id):
            raise ForwardError("FORWARD_SESSION_BINDING_MISMATCH")
        query = urllib.parse.urlencode({"limit": 30, "order": "desc",
                                       "include_thinking": "false", "include_tool_calls": "true"})
        events = self._request("GET", "sessions/" + sid + "/events?" + query)
        return session, events

    def monitor_schedules(self, identity_id):
        identity = identifier(identity_id, "idn")
        query = urllib.parse.urlencode({"identity_id": identity, "limit": 100})
        return self._request("GET", "schedules?" + query)

    def send_events(self, session_id, events, *, key):
        sid = identifier(session_id, "sess")
        if not isinstance(events, list) or len(events) != 1:
            raise ForwardError("FORWARD_EVENT_WRITE_INVALID")
        event = events[0]
        if not isinstance(event, dict) or event.get("type") not in {"user.message", "user.custom_tool_result"}:
            raise ForwardError("FORWARD_EVENT_WRITE_INVALID")
        if event["type"] == "user.custom_tool_result":
            identifier(event.get("custom_tool_use_id"), "evt")
        result = self._request("POST", "sessions/" + sid + "/events", {"events": events}, key)
        try:
            rows = result["data"]
            if not isinstance(rows, list) or len(rows) != 1:
                raise ValueError()
            ack = rows[0]
            identifier(ack["id"], "evt")
            if ack["session_id"] != sid or any(ack.get(k) != v for k, v in event.items()):
                raise ValueError()
            return ack["id"]
        except (ForwardError, KeyError, ValueError, TypeError):
            raise ForwardError("FORWARD_EVENT_ACK_UNCERTAIN", uncertain=True) from None
