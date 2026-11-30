from __future__ import annotations

import json
import math
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from .forward_client import ForwardError, identifier

EVENT_TYPES = {
    "agent.message", "agent.tool_use", "agent.tool_result", "agent.mcp_tool_use",
    "agent.mcp_tool_result", "agent.custom_tool_use", "agent.thread_message_received",
    "user.message", "user.custom_tool_result", "session.error", "session.status_changed",
}
TOOL_NAMES = {
    "Read", "quote_stock_quote", "quote_market_state", "quote_cur_kline",
    "quote_order_book", "news_search", "create_agent", "list_agents",
    "send_message", "wait_agent", "practice_market_context", "practice_guard_status",
    "practice_guard_cycle",
}
SESSION_STATES = {"idle", "running", "paused", "pause", "terminated", "failed", "canceled", "pending"}


def instant(value):
    if not isinstance(value, str) or len(value) > 40:
        raise ValueError("QCA_TIMESTAMP_INVALID")
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.tzinfo is None:
        raise ValueError("QCA_TIMESTAMP_INVALID")
    return result


def timestamp(value):
    return instant(value).astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def credits(value):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ValueError("QCA_USAGE_INVALID")
    result = float(value)
    if not math.isfinite(result) or result < 0:
        raise ValueError("QCA_USAGE_INVALID")
    return round(result, 4)


def event_view(raw, session_id):
    if raw["session_id"] != session_id:
        raise ValueError("QCA_EVENT_BINDING_MISMATCH")
    result = {"id": identifier(raw["id"], "evt"),
              "type": raw["type"] if raw["type"] in EVENT_TYPES else "other",
              "processed_at": timestamp(raw["processed_at"])}
    if raw.get("name") in TOOL_NAMES:
        result["tool"] = raw["name"]
    if type(raw.get("is_error")) is bool:
        result["is_error"] = raw["is_error"]
    if raw.get("evaluated_permission") in {"allow", "deny", "ask"}:
        result["permission"] = raw["evaluated_permission"]
    for field in ("mcp_tool_use_id", "tool_use_id"):
        if raw.get(field):
            result["tool_use_id"] = identifier(raw[field], "evt")
    if raw.get("from_session_thread_id"):
        result["from_thread"] = identifier(raw["from_session_thread_id"], "sthr")
    return result


def session_view(raw, page, role, binding):
    expected = binding["templates"]["portfolio_guard" if role == "coordination" else role]
    if raw["identity_id"] != binding["identity_id"] or raw["template"]["id"] != expected:
        raise ValueError("QCA_SESSION_BINDING_MISMATCH")
    sid = identifier(raw["id"], "sess")
    tracked = (binding["native_coordination"]["session_id"] if role == "coordination"
               else binding["cloud_skill_catalog"]["runtime_sessions"][role])
    if sid != tracked:
        raise ValueError("QCA_SESSION_NOT_TRACKED")
    version = raw["template"].get("version")
    if type(version) is not int or version < 1:
        raise ValueError("QCA_VERSION_INVALID")
    if raw["status"] not in SESSION_STATES:
        raise ValueError("QCA_STATUS_INVALID")
    if not isinstance(page["data"], list) or len(page["data"]) > 100 or type(page["has_more"]) is not bool:
        raise ValueError("QCA_EVENT_PAGE_INVALID")
    events = [event_view(event, sid) for event in page["data"]]
    if len({e["id"] for e in events}) != len(events):
        raise ValueError("QCA_EVENT_DUPLICATE")
    events.sort(key=lambda event: instant(event["processed_at"]), reverse=True)
    usage = raw.get("usage") or {}
    return {"role": role, "id": sid, "template_id": expected, "template_version": version,
            "status": raw["status"], "created_at": timestamp(raw["created_at"]),
            "last_event_at": events[0]["processed_at"] if events else None,
            "usage": {key: credits(usage.get(key)) for key in
                      ("total_credits", "model_credits", "sandbox_runtime_credits")},
            "events": events, "events_truncated": page["has_more"]}


def schedule_view(raw, binding):
    if raw["identity_id"] != binding["identity_id"] or raw["template_id"] != binding["templates"]["portfolio_guard"]:
        raise ValueError("QCA_SCHEDULE_BINDING_MISMATCH")
    if raw["status"] not in {"active", "paused", "archived"}:
        raise ValueError("QCA_SCHEDULE_STATUS_INVALID")
    trigger = raw["trigger_policy"]
    if trigger["type"] not in {"manual", "once", "cron", "interval"}:
        raise ValueError("QCA_TRIGGER_INVALID")
    upcoming = trigger.get("upcoming_runs_at", [])
    if not isinstance(upcoming, list) or len(upcoming) > 100:
        raise ValueError("QCA_TRIGGER_INVALID")
    return {"id": identifier(raw["id"], "sched"), "status": raw["status"],
            "trigger": trigger["type"], "upcoming_runs_at": [timestamp(t) for t in upcoming],
            "automatic": raw["status"] == "active" and trigger["type"] != "manual"}


class QCAMonitor:
    def __init__(self, snapshot_path, binding, *, client=None, clock=None, monotonic=None):
        self.path, self.binding, self.client = Path(snapshot_path), binding, client
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.monotonic = monotonic or time.monotonic
        self.lock = threading.Lock()
        self.cached = None
        self.next_refresh = 0
        self.halted = False

    def _snapshot(self):
        with self.path.open("rb") as source:
            content = source.read(2 * 1024 * 1024 + 1)
        if len(content) > 2 * 1024 * 1024:
            raise ValueError("QCA_SNAPSHOT_TOO_LARGE")
        raw = json.loads(content)
        if type(raw["schema_version"]) is not int or raw["schema_version"] != 1 or raw["identity_id"] != self.binding["identity_id"]:
            raise ValueError("QCA_SNAPSHOT_BINDING_MISMATCH")
        rows = raw["sessions"]
        if not isinstance(rows, list) or not 1 <= len(rows) <= 10:
            raise ValueError("QCA_SNAPSHOT_INVALID")
        if len({row["session"]["id"] for row in rows}) != len(rows):
            raise ValueError("QCA_SESSION_DUPLICATE")
        if any(row["role"] not in {"scout", "portfolio_guard", "coordination"} for row in rows):
            raise ValueError("QCA_ROLE_INVALID")
        return raw

    def _view(self, raw, mode):
        sessions = [session_view(row["session"], row["events"], row["role"], self.binding)
                    for row in raw["sessions"]]
        schedules = raw["schedules"]
        if not isinstance(schedules["data"], list) or len(schedules["data"]) > 100 or type(schedules["has_more"]) is not bool:
            raise ValueError("QCA_SCHEDULE_PAGE_INVALID")
        plans = [schedule_view(row, self.binding) for row in schedules["data"]]
        if len({plan["id"] for plan in plans}) != len(plans):
            raise ValueError("QCA_SCHEDULE_DUPLICATE")
        captured = timestamp(raw["captured_at"])
        age = (self.clock() - instant(captured)).total_seconds()
        known = [s["usage"]["total_credits"] for s in sessions]
        return {"status": "AVAILABLE", "mode": mode, "captured_at": captured,
                "source_age_seconds": round(age, 1),
                "source_freshness": "RECENT" if 0 <= age <= 120 else "STALE",
                "sessions": sessions, "schedules": plans,
                "schedules_truncated": schedules["has_more"],
                "tracked_session_credits": credits(sum(v for v in known if v is not None)),
                "usage_complete": all(v is not None for v in known),
                "usage_scope": "TRACKED_SESSIONS_ONLY_NOT_ACCOUNT_TOTAL",
                "execution_readiness": "NOT_VERIFIED", "slack": "DEFERRED",
                "broker_data_source": "LOCAL_PRACTICE_LEDGER_NOT_COMPETITION",
                "auto_refresh_halted": False}

    def __call__(self):
        with self.lock:
            mode = "LIVE_READ_ONLY_API" if self.client else "DESKTOP_CAPTURED_SNAPSHOT"
            if self.client and self.cached is not None and (self.halted or self.monotonic() < self.next_refresh):
                result = dict(self.cached)
                if result.get("captured_at"):
                    age = (self.clock() - instant(result["captured_at"])).total_seconds()
                    result["source_age_seconds"] = round(age, 1)
                    result["source_freshness"] = "RECENT" if 0 <= age <= 120 and not self.halted else "STALE"
                return result
            try:
                raw = self._snapshot()
                result = self._view(raw, mode)
                if self.client:
                    for row in raw["sessions"]:
                        row["session"], row["events"] = self.client.monitor_session(
                            row["session"]["id"], identity_id=self.binding["identity_id"],
                            template_id=row["session"]["template"]["id"])
                        session_view(row["session"], row["events"], row["role"], self.binding)
                    raw["schedules"] = self.client.monitor_schedules(self.binding["identity_id"])
                    raw["captured_at"] = self.clock().isoformat()
                    result = self._view(raw, mode)
                self.cached = result
                self.next_refresh = self.monotonic() + 60
                return result
            except (OSError, ValueError, KeyError, TypeError, AttributeError, ForwardError, OverflowError):
                self.halted = self.client is not None
                result = {"status": "UNAVAILABLE", "mode": mode, "source_freshness": "STALE",
                          "sessions": [], "schedules": [], "execution_readiness": "NOT_VERIFIED",
                          "auto_refresh_halted": self.halted,
                          "reason": "QCA_READ_FAILED_RESTART_AFTER_REVIEW" if self.halted else "QCA_SNAPSHOT_MISSING_OR_INVALID"}
                self.cached = result
                return result
