"""Local handler for authenticated Forward events; never sends cloud messages."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from datetime import datetime, timedelta

from .models import ET
from .contracts import ContractError, load_schema, validate
from .practice import PracticeBlocked
from .scout import completed_session, stamp


TOOLS = [
    {"type": "custom", "name": "practice_market_context",
     "description": "Read completed SPY bars and frozen strategy rules from the local host; no accounts or orders.",
     "input_schema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"type": "custom", "name": "practice_guard_status",
     "description": "Reconcile the bound practice account through Guard; no orders and no credentials returned.",
     "input_schema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"type": "custom", "name": "practice_guard_cycle",
     "description": "Request one shadow-only Guard cycle; no orders or execution authority.",
     "input_schema": {"type": "object", "properties": {"proposal": load_schema("proposal")},
                      "additionalProperties": False}},
]


class ForwardBridge:
    def __init__(self, guard, broker, *, session_id, execute=False, approval_path=None):
        self.guard, self.broker = guard, broker
        self.session_id = session_id
        self.execute, self.approval_path = execute, approval_path
        with guard.db:
            guard.db.execute("""CREATE TABLE IF NOT EXISTS forward_calls (
                session_id TEXT NOT NULL, event_id TEXT NOT NULL, request_hash TEXT NOT NULL,
                created_at TEXT NOT NULL, status TEXT NOT NULL, response TEXT,
                PRIMARY KEY(session_id,event_id))""")

    def handle(self, session, event):
        guard = self.guard
        try:
            binding = guard.cfg.runtime["qca_forward"]
            if not binding.get("identity_id"):
                guard.block("FORWARD_IDENTITY_REQUIRED")
            if (not re.fullmatch(r"sess_[A-Za-z0-9_-]{1,120}", self.session_id)
                    or session["id"] != self.session_id or event["session_id"] != self.session_id
                    or session["identity_id"] != binding["identity_id"]):
                guard.block("FORWARD_SESSION_BINDING_MISMATCH")
            roles = [role for role, tid in binding["templates"].items() if tid == session["template"]["id"]]
            if len(roles) != 1:
                guard.block("FORWARD_TEMPLATE_MISMATCH")
            if session.get("archived_at") or session["status"] != "idle":
                guard.block("FORWARD_SESSION_NOT_WAITING")
            if (event["type"] != "agent.custom_tool_use"
                    or not re.fullmatch(r"evt_[A-Za-z0-9_-]{1,120}", event["id"])):
                guard.block("FORWARD_EVENT_INVALID")
            if "processed_at" not in event:
                guard.block("FORWARD_EVENT_TIMESTAMP_REQUIRED")
            try:
                guard._fresh(event["processed_at"], guard.policy["risk"]["max_proposal_age_seconds"])
            except PracticeBlocked:
                guard.event("NO_TRADE", "STALE_OR_FUTURE_DATA", stage="forward_event_freshness",
                            broker_reads=0, broker_writes=0)
                raise
            schemas = {tool["name"]: tool["input_schema"] for tool in TOOLS}
            name = event["name"]
            if name not in schemas or (roles[0] != "portfolio_guard" and name != "practice_market_context"):
                guard.block("FORWARD_TOOL_DENIED")
            validate(event["input"], schemas[name])
            request_hash = hashlib.sha256(json.dumps(
                {"template_id": session["template"]["id"], "identity_id": session["identity_id"],
                 "event": {key: event[key] for key in ("id", "name", "input", "processed_at")}},
                sort_keys=True, allow_nan=False).encode()).hexdigest()
            previous = guard.db.execute("SELECT * FROM forward_calls WHERE session_id=? AND event_id=?",
                                        (self.session_id, event["id"])).fetchone()
            if previous:
                if previous["request_hash"] != request_hash:
                    guard.block("FORWARD_HANDOFF_CHANGED")
                guard.block("FORWARD_HANDOFF_OUTCOME_UNRESOLVED" if previous["status"] == "PREPARED"
                            else "DUPLICATE_FORWARD_HANDOFF")
            if self.execute:
                guard.block("FORWARD_SHADOW_ONLY")
            with guard.db:
                guard.db.execute("INSERT INTO forward_calls VALUES (?,?,?,?,?,NULL)",
                                 (self.session_id, event["id"], request_hash, stamp(guard.clock()), "PREPARED"))
            guard.event("HANDOFF", "FORWARD_CALL_RESERVED", event_id=event["id"], tool=name)
        except PracticeBlocked:
            raise
        except (ContractError, ValueError, TypeError, KeyError, sqlite3.IntegrityError):
            guard.block("FORWARD_HANDOFF_INVALID")
        try:
            if name == "practice_market_context":
                source_bars = self.broker.bars()
                captured_at = guard.clock()
                bars = completed_session(source_bars, captured_at)
                local_time = captured_at.astimezone(ET)
                last_start = datetime.fromisoformat(bars[-1].ts)
                last_end = last_start + timedelta(minutes=5)
                result = {"status": "MARKET_CONTEXT", "symbol": "SPY", "timestamp_label": "start",
                          "captured_at": stamp(captured_at), "bars": [vars(bar) for bar in bars],
                          "time_evidence": {"computed_by": "host", "timezone": "America/New_York",
                              "captured_at_et": local_time.isoformat(),
                              "session_date_et": local_time.date().isoformat(),
                              "last_bar_start_et": last_start.isoformat(),
                              "last_bar_end_et": last_end.isoformat(),
                              "last_bar_age_seconds": (captured_at - last_end).total_seconds()},
                          "strategy_rules": guard.policy["strategy"], "broker_writes": 0}
            elif name == "practice_guard_status":
                recon = guard.initialize(self.broker.snapshot())
                status = "RECONCILED" if recon["verdict"] == "CLEAN" else "RECONCILED_ESTIMATED_FEES"
                result = {"status": status if guard.reconciliation_ok(recon) else "BLOCKED",
                          "account_alias": guard.account_alias, "account_last4": guard.policy["account_last4"],
                          "strategy_budget": guard.policy["strategy_budget_usd"], "reconciliation": recon,
                          "trading_enabled": guard.cfg.trading_enabled, "broker_writes": 0}
            else:
                def scout(*args):
                    if "proposal" not in event["input"]:
                        raise PracticeBlocked("SCOUT_PROPOSAL_REQUIRED")
                    return event["input"]["proposal"]
                result = guard.cycle(self.broker, scout, approval_path=self.approval_path, execute=self.execute)
        except (PracticeBlocked, OSError, ValueError, TypeError, KeyError) as exc:
            data_codes = {"TIMEZONE_REQUIRED", "BARS_NOT_MONOTONIC", "BAD_BAR", "BAD_OHLC",
                          "OPENING_RANGE_INCOMPLETE", "BAR_GAP", "STALE_BARS"}
            code = str(exc) if isinstance(exc, ValueError) and str(exc) in data_codes else "FORWARD_HOST_CALL_FAILED"
            guard.event("HALT", code)
            result = {"status": "BLOCKED", "reason": code}
        result["execution_location"] = "desktop-local"
        result["continuous_protection_verified"] = False
        response = {"session_id": self.session_id,
                    "idempotency_key": hashlib.sha256(f"{self.session_id}|{event['id']}".encode()).hexdigest(),
                    "events": [{"type": "user.custom_tool_result", "custom_tool_use_id": event["id"],
                                "is_error": result["status"] in {"BLOCKED", "UNKNOWN"},
                                "content": [{"type": "text", "text": json.dumps(result, allow_nan=False)}]}]}
        with guard.db:
            guard.db.execute("UPDATE forward_calls SET status='COMPLETED',response=? WHERE session_id=? AND event_id=?",
                             (json.dumps(response, allow_nan=False), self.session_id, event["id"]))
        guard.event("HANDOFF", "FORWARD_RESULT_PREPARED", event_id=event["id"])
        return response
