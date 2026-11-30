"""Durable authenticated dispatch; no schedules, raw broker writes, or order authority."""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import math
import os
import re
import signal
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .config import Config, ROOT
from .contracts import load_schema, validate, write_json_atomic
from .forward_client import ForwardClient, ForwardError, canonical, identifier
from .scout import stamp

DEFAULT_DB = ROOT / "logs" / "forward-worker.sqlite3"


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def instant(value):
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError()
        return parsed
    except (AttributeError, ValueError, TypeError):
        raise ForwardError("FORWARD_TIMESTAMP_INVALID") from None


class WorkerScope:
    SHADOW = "forward_worker_scope_not_order_approval"
    COMPETITION = "forward_competition_execution_scope"

    def __init__(self, path, binding, sessions, *, approval_dir=None, clock=None, cfg=None):
        self.path = Path(path).resolve()
        self.directory = Path(approval_dir or ROOT / "logs" / "decisions").resolve()
        self.binding, self.sessions = binding, sessions
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.cfg = cfg
        self.initial_hash = None
        self.kind = None
        self.account_alias = None
        self.check()

    def _decision(self, name, kind):
        try:
            record = json.loads((self.directory / (name + ".json")).read_text())
        except (OSError, ValueError):
            return None
        if not isinstance(record, dict) or record.get("kind") != kind:
            return None
        if record.get("status") != "APPROVED" or record.get("approved_by") != "human":
            return None
        return record

    def _competition_gates(self, scope, raw):
        if self.cfg is None:
            raise ForwardError("FORWARD_WORKER_SCOPE_REQUIRED")
        if self._decision(scope["qualification_decision_id"], "strategy_qualification_record") is None:
            raise ForwardError("FORWARD_QUALIFICATION_REQUIRED")
        activation = self._decision(scope["activation_decision_id"], "competition_activation_record")
        if activation is None or not isinstance(activation.get("schedule_id"), str) or not activation["schedule_id"]:
            raise ForwardError("FORWARD_ACTIVATION_REQUIRED")
        budget = activation.get("credit_budget")
        if (isinstance(budget, bool) or not isinstance(budget, (int, float))
                or not math.isfinite(budget) or not 0 < budget <= 120):
            raise ForwardError("FORWARD_ACTIVATION_SCOPE_MISMATCH")
        if activation.get("scope_sha256") != hashlib.sha256(raw).hexdigest():
            raise ForwardError("FORWARD_ACTIVATION_SCOPE_MISMATCH")
        if not self.cfg.trading_enabled:
            raise ForwardError("FORWARD_TRADING_DISABLED")
        for key, filename in (("policy_sha256", "mvp.json"), ("risk_limits_sha256", "risk_limits.json"),
                              ("instruments_sha256", "instruments.json")):
            if hashlib.sha256((ROOT / "config" / filename).read_bytes()).hexdigest() != scope[key]:
                raise ForwardError("FORWARD_POLICY_HASH_MISMATCH")
        account = self.cfg.accounts["accounts"]["competition"]
        if account.get("simulated") is not True or account.get("env") != "paper":
            raise ForwardError("FORWARD_ACCOUNT_NOT_SIMULATED")

    def check(self):
        try:
            if self.path.suffix != ".json" or not self.path.is_relative_to(self.directory):
                raise ValueError()
            raw = self.path.read_bytes()
            if len(raw) > 65536:
                raise ValueError()
            scope = json.loads(raw)
            kind = scope["kind"]
            if kind == self.SHADOW:
                if (scope["mode"] != "shadow_only" or scope["order_authority"] is not False
                        or scope["competition_authority"] is not False or scope["account_alias"] != "paper_test"):
                    raise ValueError()
            elif kind == self.COMPETITION:
                if (scope["mode"] != "execute_bounded" or scope["order_authority"] is not True
                        or scope["competition_authority"] is not True or scope["account_alias"] != "competition"):
                    raise ValueError()
                for key in ("policy_sha256", "risk_limits_sha256", "instruments_sha256"):
                    if not isinstance(scope[key], str) or not re.fullmatch(r"[0-9a-f]{64}", scope[key]):
                        raise ValueError()
                for key in ("qualification_decision_id", "activation_decision_id"):
                    if not isinstance(scope[key], str) or not 1 <= len(scope[key]) <= 120:
                        raise ValueError()
            else:
                raise ValueError()
            if (scope["status"] != "APPROVED" or scope["approved_by"] != "human"
                    or scope["persistent_dispatch"] is not True or scope["schedule_authority"] is not False
                    or scope["identity_id"] != self.binding["identity_id"]
                    or scope["templates"] != self.binding["templates"] or scope["sessions"] != self.sessions
                    or not isinstance(scope["run_id"], str) or not 8 <= len(scope["run_id"]) <= 128):
                raise ValueError()
            start, end = instant(scope["valid_from"]), instant(scope["valid_until"])
            if not start <= self.clock() <= end or not 0 < (end - start).total_seconds() <= 43200:
                raise ForwardError("FORWARD_WORKER_SCOPE_EXPIRED")
            current_hash = hashlib.sha256(raw).hexdigest()
            if self.initial_hash is not None and current_hash != self.initial_hash:
                raise ForwardError("FORWARD_WORKER_SCOPE_CHANGED")
            self.initial_hash = current_hash
            self.kind, self.account_alias = kind, scope["account_alias"]
            if kind == self.COMPETITION:
                self._competition_gates(scope, raw)
            return scope
        except (OSError, ValueError, KeyError, TypeError):
            raise ForwardError("FORWARD_WORKER_SCOPE_REQUIRED") from None


class ForwardWorker:
    def __init__(self, path, client, binding, sessions, dispatch, scope, *, clock=None):
        self.path = Path(path)
        self.client, self.dispatch, self.scope = client, dispatch, scope
        self.binding = json.loads(canonical(binding))
        self.sessions = dict(sessions)
        if set(self.sessions) != {"scout", "portfolio_guard"} or len(set(self.sessions.values())) != 2:
            raise ForwardError("FORWARD_WORKER_BINDING_INVALID")
        identifier(self.binding["identity_id"], "idn")
        for role, sid in self.sessions.items():
            identifier(sid, "sess")
            identifier(self.binding["templates"][role], "tmpl")
        if len(set(self.binding["templates"].values())) != 2:
            raise ForwardError("FORWARD_WORKER_BINDING_INVALID")
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.db = self.lock = None
        self.run_id, self.started = uuid.uuid4().hex, stamp(self.clock())
        self.last_code = "FORWARD_WORKER_STOPPED"
        self.counts = {"host_calls": 0, "cloud_results": 0, "broker_writes": 0}

    def __enter__(self):
        self.scope.check()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = os.fdopen(os.open(self.path.with_suffix(".lock"),
                             os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600), "a")
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.lock.close()
            raise ForwardError("FORWARD_WORKER_ALREADY_RUNNING") from None
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
            os.close(fd)
            self.db = sqlite3.connect(self.path)
            self.db.row_factory = sqlite3.Row
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.execute("PRAGMA synchronous=FULL")
            self.db.executescript("""
                CREATE TABLE IF NOT EXISTS worker_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS cursors (session_id TEXT PRIMARY KEY, event_id TEXT);
                CREATE TABLE IF NOT EXISTS outbox (
                    session_id TEXT NOT NULL, event_id TEXT NOT NULL, request_hash TEXT NOT NULL,
                    processed_at TEXT NOT NULL, state TEXT NOT NULL, response TEXT, receipt TEXT,
                    PRIMARY KEY(session_id, event_id));
                CREATE TABLE IF NOT EXISTS worker_audit (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, code TEXT NOT NULL);
            """)
            binding_hash = digest({"binding": self.binding, "sessions": self.sessions,
                                   "scope": self.scope.initial_hash})
            if self._get("binding") not in (None, binding_hash):
                raise ForwardError("FORWARD_WORKER_BINDING_CHANGED")
            with self.db:
                self._set("binding", binding_hash)
                self._set("mode", self.scope.check()["mode"])
                self._set("account_alias", self.scope.account_alias)
                for sid in self.sessions.values():
                    self.db.execute("INSERT OR IGNORE INTO cursors VALUES (?, NULL)", (sid,))
            return self
        except Exception:
            if self.db:
                self.db.close()
            fcntl.flock(self.lock, fcntl.LOCK_UN)
            self.lock.close()
            raise

    def __exit__(self, kind, exc, tb):
        try:
            if self.db:
                code = self.last_code if kind is None else "FORWARD_WORKER_INTERRUPTED"
                if isinstance(exc, ForwardError):
                    code = str(exc)
                self._heartbeat("BLOCKED" if kind or self._get("halt") else "STOPPED", code)
                record = {"schema_version": 1, "run_id": self.run_id, "agent": "portfolio_guard",
                          "runtime": "desktop-local", "started_utc": self.started,
                          "ended_utc": stamp(self.clock()), "status": "FAILED" if kind or self._get("halt") else "OK",
                          "reason_codes": [code], "counts": self.counts,
                          "summary": "Local Forward transport worker; not cloud strategy execution or continuous broker protection."}
                validate(record, load_schema("run_record"))
                write_json_atomic(self.path.parent / "runs" / (self.run_id + ".json"), record)
        finally:
            if self.db:
                self.db.close()
            if self.lock and not self.lock.closed:
                fcntl.flock(self.lock, fcntl.LOCK_UN)
                self.lock.close()

    def _get(self, key):
        row = self.db.execute("SELECT value FROM worker_meta WHERE key=?", (key,)).fetchone()
        return row[0] if row else None

    def _set(self, key, value):
        self.db.execute("INSERT INTO worker_meta VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                        (key, value))

    def _heartbeat(self, status, code):
        with self.db:
            self._set("status", status)
            self._set("heartbeat", stamp(self.clock()))
            self._set("reason", code)

    def _halt(self, code):
        self.last_code = code
        with self.db:
            self._set("halt", code)
            self.db.execute("INSERT INTO worker_audit(ts,code) VALUES (?,?)", (stamp(self.clock()), code))
        self._heartbeat("BLOCKED", code)

    def _session(self, role):
        self.scope.check()
        sid = self.sessions[role]
        session = self.client.get_session(sid)
        if (session["id"] != sid or session["identity_id"] != self.binding["identity_id"]
                or session["template"]["id"] != self.binding["templates"][role]
                or session.get("archived_at") or session["status"] in {"terminated", "canceling"}):
            raise ForwardError("FORWARD_SESSION_BINDING_MISMATCH")
        if session["status"] not in {"idle", "running", "rescheduling"}:
            raise ForwardError("FORWARD_SESSION_STATE_INVALID")
        return session

    def _events(self, sid, cursor):
        events, seen = [], set()
        for _ in range(20):
            page = self.client.list_events(sid, after_id=cursor)
            for event in page["data"]:
                identifier(event["id"], "evt")
                if event["id"] in seen or event["id"] == cursor or event["session_id"] != sid:
                    raise ForwardError("FORWARD_EVENT_PAGE_INVALID")
                seen.add(event["id"])
                events.append(event)
            if not page["has_more"]:
                return events
            next_cursor = page["last_id"]
            if not page["data"] or next_cursor != page["data"][-1]["id"] or next_cursor == cursor:
                raise ForwardError("FORWARD_EVENT_PAGE_INVALID")
            cursor = next_cursor
        raise ForwardError("FORWARD_HISTORY_INCOMPLETE")

    def _fresh(self, timestamp):
        if not 0 <= (self.clock() - instant(timestamp)).total_seconds() <= 60:
            raise ForwardError("STALE_OR_FUTURE_DATA")

    def _row(self, sid, eid):
        return self.db.execute("SELECT * FROM outbox WHERE session_id=? AND event_id=?", (sid, eid)).fetchone()

    def _state(self, row, state, *, receipt=None):
        with self.db:
            self.db.execute("UPDATE outbox SET state=?,receipt=? WHERE session_id=? AND event_id=?",
                            (state, receipt, row["session_id"], row["event_id"]))

    def _recover_send(self, role, row):
        self._session(role)
        response = json.loads(row["response"])
        expected = response["events"][0]
        matches = [event for event in self._events(row["session_id"], row["event_id"])
                   if event["type"] == "user.custom_tool_result"
                   and event.get("custom_tool_use_id") == row["event_id"]]
        if len(matches) == 1 and all(matches[0].get(k) == v for k, v in expected.items()):
            self._state(row, "SENT", receipt=matches[0]["id"])
            if expected["is_error"]:
                raise ForwardError("FORWARD_HOST_BLOCKED")
            return
        self._state(row, "UNKNOWN")
        raise ForwardError("FORWARD_DELIVERY_OUTCOME_UNRESOLVED")

    def _deliver(self, role, row):
        self._fresh(row["processed_at"])
        session = self._session(role)
        if session["status"] != "idle":
            raise ForwardError("FORWARD_SESSION_NOT_WAITING")
        response = json.loads(row["response"])
        self._state(row, "SENDING")
        try:
            receipt = self.client.send_events(row["session_id"], response["events"], key=response["idempotency_key"])
        except ForwardError as exc:
            self._state(row, "UNKNOWN" if exc.uncertain else "REJECTED")
            raise
        self._state(row, "SENT", receipt=receipt)
        self.counts["cloud_results"] += 1
        if response["events"][0]["is_error"]:
            raise ForwardError("FORWARD_HOST_BLOCKED")

    def _handle(self, role, session, event):
        sid, eid = session["id"], event["id"]
        request_hash = digest({"session": {"id": sid, "identity_id": session["identity_id"],
                                          "template": session["template"]},
                               "event": {key: event[key] for key in ("id", "type", "name", "input", "processed_at")}})
        row = self._row(sid, eid)
        if row:
            if row["request_hash"] != request_hash:
                raise ForwardError("FORWARD_HANDOFF_CHANGED")
            if row["state"] == "SENT":
                return
            if row["state"] in {"SENDING", "UNKNOWN"}:
                self._recover_send(role, row)
                return
            if row["state"] == "READY":
                self._deliver(role, row)
                return
            raise ForwardError("FORWARD_HOST_OUTCOME_UNRESOLVED")
        self._fresh(event["processed_at"])
        with self.db:
            self.db.execute("INSERT INTO outbox VALUES (?,?,?,?, 'EXECUTING', NULL, NULL)",
                            (sid, eid, request_hash, event["processed_at"]))
        self.scope.check()
        self.counts["host_calls"] += 1
        response = self.dispatch(session, event)
        if (response["session_id"] != sid or len(response["events"]) != 1
                or response["events"][0]["type"] != "user.custom_tool_result"
                or response["events"][0]["custom_tool_use_id"] != eid
                or not isinstance(response["events"][0]["is_error"], bool)):
            raise ForwardError("FORWARD_HOST_RESPONSE_INVALID")
        with self.db:
            self.db.execute("UPDATE outbox SET state='READY',response=? WHERE session_id=? AND event_id=?",
                            (canonical(response), sid, eid))
        self._deliver(role, self._row(sid, eid))

    def recover(self):
        halt = self._get("halt")
        if halt and halt not in {"FORWARD_TRANSPORT_UNCERTAIN", "FORWARD_HTTP_UNCERTAIN",
                                "FORWARD_EVENT_ACK_UNCERTAIN", "FORWARD_RESPONSE_INVALID",
                                "FORWARD_RESPONSE_TOO_LARGE", "FORWARD_DELIVERY_OUTCOME_UNRESOLVED",
                                "FORWARD_HTTP_UNEXPECTED"}:
            raise ForwardError("FORWARD_MANUAL_REVIEW_REQUIRED")
        rows = self.db.execute("SELECT * FROM outbox WHERE state IN ('EXECUTING','SENDING','UNKNOWN','REJECTED')").fetchall()
        try:
            for row in rows:
                if row["state"] not in {"SENDING", "UNKNOWN"}:
                    raise ForwardError("FORWARD_HOST_OUTCOME_UNRESOLVED")
                role = next(role for role, sid in self.sessions.items() if sid == row["session_id"])
                self._recover_send(role, row)
            if halt and not rows:
                raise ForwardError("FORWARD_MANUAL_REVIEW_REQUIRED")
            with self.db:
                self.db.execute("DELETE FROM worker_meta WHERE key='halt'")
            self._heartbeat("RECOVERED", "FORWARD_DELIVERY_RECONCILED")
        except ForwardError as exc:
            self._halt(str(exc))
            raise

    def step(self):
        if self._get("halt"):
            raise ForwardError("FORWARD_MANUAL_REVIEW_REQUIRED")
        try:
            self.scope.check()
            self._heartbeat("RUNNING", "FORWARD_POLLING")
            for role in ("portfolio_guard", "scout"):
                session = self._session(role)
                sid = session["id"]
                cursor = self.db.execute("SELECT event_id FROM cursors WHERE session_id=?", (sid,)).fetchone()[0]
                events = self._events(sid, cursor)
                if any(e["type"] == "session.error" for e in events):
                    raise ForwardError("FORWARD_CLOUD_SESSION_ERROR")
                calls = [e for e in events if e["type"] == "agent.custom_tool_use"]
                if calls:
                    session = self._session(role)
                    if session["status"] != "idle":
                        continue
                for event in events:
                    if event["type"] == "agent.custom_tool_use":
                        existing_results = [e for e in events if e["type"] == "user.custom_tool_result"
                                            and e.get("custom_tool_use_id") == event["id"]]
                        if existing_results and self._row(sid, event["id"]) is None:
                            raise ForwardError("FORWARD_FOREIGN_TOOL_RESULT")
                        self._handle(role, session, event)
                    elif event["type"] == "user.custom_tool_result":
                        row = self._row(sid, event.get("custom_tool_use_id"))
                        if row is None or row["state"] != "SENT" or row["receipt"] != event["id"]:
                            raise ForwardError("FORWARD_FOREIGN_TOOL_RESULT")
                        expected = json.loads(row["response"])["events"][0]
                        if any(event.get(k) != v for k, v in expected.items()):
                            raise ForwardError("FORWARD_TOOL_RESULT_CHANGED")
                    with self.db:
                        self.db.execute("UPDATE cursors SET event_id=? WHERE session_id=?", (event["id"], sid))
            self._heartbeat("WAITING", "FORWARD_POLL_COMPLETE")
        except ForwardError as exc:
            self._halt(str(exc))
            raise
        except Exception:
            self._halt("FORWARD_WORKER_FAILED")
            raise ForwardError("FORWARD_WORKER_FAILED") from None

    def run(self, *, stop, poll_seconds=1):
        if not isinstance(poll_seconds, (int, float)) or not math.isfinite(poll_seconds) or not .5 <= poll_seconds <= 5:
            raise ForwardError("FORWARD_POLL_INTERVAL_INVALID")
        while not stop.is_set():
            self.step()
            stop.wait(poll_seconds)


def worker_status(path=DEFAULT_DB, *, now=None):
    result = {"status": "NOT_STARTED", "heartbeat": None, "mode": "shadow_only",
              "broker_order_authority": False, "continuous_protection_verified": False}
    path = Path(path)
    if not path.is_file():
        return result
    with sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True) as db:
        values = dict(db.execute("SELECT key,value FROM worker_meta"))
        counts = dict(db.execute("SELECT state,count(*) FROM outbox GROUP BY state"))
    result.update(status=values.get("status", "NOT_STARTED"), heartbeat=values.get("heartbeat"),
                  reason=values.get("halt") or values.get("reason"), outbox=counts,
                  mode=values.get("mode", "shadow_only"),
                  account_alias=values.get("account_alias", "paper_test"))
    result["broker_order_authority"] = result["mode"] == "execute_bounded"
    if result["heartbeat"] and result["status"] in {"RUNNING", "WAITING", "RECOVERED"}:
        age = ((now or datetime.now(timezone.utc)) - instant(result["heartbeat"])).total_seconds()
        if not 0 <= age <= 60:
            result["status"] = "STALE"
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(prog="forward-worker")
    parser.add_argument("command", choices=["status", "run", "recover"])
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--guard-db", type=Path, default=None)
    parser.add_argument("--scope", type=Path)
    parser.add_argument("--scout-session")
    parser.add_argument("--guard-session")
    parser.add_argument("--token-file", type=Path)
    parser.add_argument("--verified-fees", type=Path)
    parser.add_argument("--assume-paper-fees", action="store_true")
    parser.add_argument("--poll-seconds", type=float, default=1)
    args = parser.parse_args(argv)
    try:
        if args.command == "status":
            print(json.dumps(worker_status(args.db), indent=2))
            return 0
        if not args.scope or not args.scout_session or not args.guard_session:
            raise ForwardError("FORWARD_WORKER_SCOPE_REQUIRED")
        cfg = Config.load()
        binding = {key: cfg.runtime["qca_forward"][key] for key in ("identity_id", "templates")}
        sessions = {"scout": args.scout_session, "portfolio_guard": args.guard_session}
        scope = WorkerScope(args.scope, binding, sessions, cfg=cfg)
        from .practice import COMPETITION_DB
        guard_db = args.guard_db or (COMPETITION_DB if scope.kind == WorkerScope.COMPETITION
                                    else ROOT / "logs" / "practice.sqlite3")
        if args.db.resolve() == guard_db.resolve():
            raise ForwardError("FORWARD_DATABASES_MUST_BE_SEPARATE")
        client = ForwardClient(token_file=args.token_file)

        def dispatch(session, event):
            from .broker.practice_cli import PracticeBroker
            from .forward_bridge import ForwardBridge
            from .practice import PracticeGuard
            current = Config.load()
            if any(current.runtime["qca_forward"][key] != binding[key] for key in binding):
                raise ForwardError("FORWARD_WORKER_BINDING_CHANGED")
            with PracticeGuard(guard_db, account_alias=scope.account_alias,
                               assume_paper_fees=args.assume_paper_fees) as guard:
                broker = PracticeBroker(cfg=guard.cfg, verified_fees_path=args.verified_fees,
                                        account_alias=scope.account_alias)
                return ForwardBridge(guard, broker, session_id=session["id"]).handle(session, event)

        stop = threading.Event()
        previous = {sig: signal.signal(sig, lambda *_: stop.set()) for sig in (signal.SIGINT, signal.SIGTERM)}
        try:
            with ForwardWorker(args.db, client, binding, sessions, dispatch, scope) as worker:
                if args.command == "recover":
                    worker.recover()
                else:
                    worker.run(stop=stop, poll_seconds=args.poll_seconds)
        finally:
            for sig, handler in previous.items():
                signal.signal(sig, handler)
        print(json.dumps(worker_status(args.db), indent=2))
        return 0
    except ForwardError as exc:
        print(json.dumps({"status": "BLOCKED", "reason": str(exc), "broker_order_authority": False}))
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
        print(json.dumps({"status": "BLOCKED", "reason": "FORWARD_WORKER_FAILED", "broker_order_authority": False}))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
