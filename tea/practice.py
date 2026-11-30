"""Single-writer, durable ordinary-paper execution authority."""
from __future__ import annotations

import fcntl
import hashlib
import json
import math
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .config import Config, ROOT, SessionTimes, parse_hhmm
from .contracts import ContractError, load_schema, validate, write_json_atomic
from .execution import OrderPipeline
from .ledger import AuditLog
from .models import ET, OrderIntent, PortfolioState, Position
from .qca_decision import QcaDecisionError, load as load_qca_decision
from .scout import build_proposal, completed_session, stamp
from .sizing import paper_fee_reserve, practice_position_size

ACTIVE = {"PREPARED", "UNKNOWN", "SUBMITTED", "PARTIAL"}
TERMINAL = {"FILLED", "CANCELED", "REJECTED", "EXPIRED"}
DEFAULT_DB = ROOT / "logs" / "practice.sqlite3"
COMPETITION_DB = ROOT / "logs" / "competition.sqlite3"
ACCOUNT_ALIASES = {"paper_test", "competition"}


class PracticeBlocked(RuntimeError):
    pass


def fingerprint(cfg: Config, alias: str = "paper_test") -> str:
    value = str(cfg.accounts["accounts"][alias]["account_id"])
    return hashlib.sha256(value.encode()).hexdigest()


def load_policy() -> dict:
    return json.loads((ROOT / "config" / "mvp.json").read_text())


def finite(value) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise PracticeBlocked("NONFINITE_VALUE")
    return number


class _SqlIdempotency:
    def __init__(self, db):
        self.db = db

    def get(self, cid):
        row = self.db.execute("SELECT status FROM orders WHERE cid=?", (cid,)).fetchone()
        return dict(row) if row else None


def atr(bars, period=14):
    window = bars[-(int(period) + 1):]
    ranges = [max(cur.high - cur.low, abs(cur.high - prev.close), abs(cur.low - prev.close))
              for prev, cur in zip(window, window[1:])]
    return sum(ranges) / len(ranges) if ranges else 0.0


class PracticeGuard:
    def __init__(self, db_path=DEFAULT_DB, *, cfg=None, policy=None, now=None,
                 approval_dir=None, assume_paper_fees=False, account_alias="paper_test",
                 run_approval=None, qca_decision=None):
        if account_alias not in ACCOUNT_ALIASES:
            raise PracticeBlocked("UNKNOWN_ACCOUNT_ALIAS")
        self.account_alias = account_alias
        self.assume_paper_fees = assume_paper_fees
        self.path = Path(db_path)
        self._reload_config = cfg is None
        self._reload_policy = policy is None
        self.cfg = cfg or Config.load()
        self.policy = policy or load_policy()
        self.clock = now or (lambda: datetime.now(timezone.utc))
        self.approval_dir = Path(approval_dir or ROOT / "logs" / "decisions").resolve()
        self.run_approval_path = Path(run_approval).resolve() if run_approval else None
        self.qca_decision_path = Path(qca_decision).resolve() if qca_decision else None
        self.db = None
        self.lock = None
        self.started = stamp(self.clock())
        self.run_id = uuid.uuid4().hex
        self.record_ready = False
        self.last_status = "OK"
        self.last_code = "MANUAL_PRACTICE"

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = self.path.with_suffix(".lock").open("a")
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.lock.close()
            self._write_run_record("FAILED", "EXECUTION_ALREADY_RUNNING")
            raise PracticeBlocked("EXECUTION_ALREADY_RUNNING") from None
        try:
            self.db = sqlite3.connect(self.path)
            self.db.row_factory = sqlite3.Row
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.execute("PRAGMA synchronous=FULL")
            self.db.executescript("""
                CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS decisions (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL,
                    event TEXT NOT NULL, code TEXT NOT NULL, detail TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS orders (
                    cid TEXT PRIMARY KEY, logical_key TEXT UNIQUE NOT NULL,
                    created_at TEXT NOT NULL, day TEXT NOT NULL, side TEXT NOT NULL,
                    symbol TEXT NOT NULL, qty INTEGER NOT NULL, price REAL NOT NULL,
                    status TEXT NOT NULL, filled_qty INTEGER NOT NULL DEFAULT 0,
                    avg_fill REAL NOT NULL DEFAULT 0, fee REAL NOT NULL DEFAULT 0,
                    broker_order_id TEXT, approval_id TEXT NOT NULL, proposal TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS positions (
                    symbol TEXT PRIMARY KEY, qty INTEGER NOT NULL, avg_price REAL NOT NULL,
                    stop REAL NOT NULL, target REAL NOT NULL, opening_high REAL NOT NULL,
                    entry_at TEXT NOT NULL, entry_cid TEXT NOT NULL, purpose TEXT NOT NULL);
            """)
            self.record_ready = True
            self.account_check()
            self.event("HEARTBEAT", "GUARD_STARTED", assume_paper_fees=self.assume_paper_fees)
            return self
        except Exception as exc:
            try:
                if self.db and self.record_ready:
                    self.event("HALT", str(exc) if isinstance(exc, PracticeBlocked) else "GUARD_INITIALIZATION_FAILED")
            finally:
                self.__exit__(type(exc), exc, exc.__traceback__)
            raise

    def _write_run_record(self, status, code):
        record = {"schema_version": 1, "run_id": self.run_id, "agent": "portfolio_guard",
                  "runtime": "desktop-local", "started_utc": self.started,
                  "ended_utc": stamp(self.clock()), "status": status,
                  "reason_codes": [code], "counts": {},
                  "summary": "Manual local Guard invocation; durable event log is authoritative. Not a QCA run."}
        validate(record, load_schema("run_record"))
        write_json_atomic(self.path.parent / "runs" / f"{self.run_id}.json", record)

    def __exit__(self, *args):
        try:
            if self.db and self.record_ready:
                self._write_run_record("FAILED" if args and args[0] else self.last_status, self.last_code)
        finally:
            if self.db:
                self.db.close()
                self.db = None
            if self.lock and not self.lock.closed:
                fcntl.flock(self.lock, fcntl.LOCK_UN)
                self.lock.close()

    def _get(self, key, default=None):
        row = self.db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def _set(self, key, value):
        self.db.execute("INSERT INTO meta VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                        (key, json.dumps(value, allow_nan=False)))

    def event(self, event, code, **detail):
        if event in {"HALT", "NO_TRADE"}:
            self.last_status = "FAILED" if event == "HALT" else "SKIPPED"
            self.last_code = code if code.replace("_", "").isalnum() and code.isupper() else "GUARD_BLOCKED"
        with self.db:
            self.db.execute("INSERT INTO decisions(ts,event,code,detail) VALUES (?,?,?,?)",
                            (stamp(self.clock()), event, code, json.dumps(detail, allow_nan=False)))

    def block(self, code):
        self.event("HALT", code)
        raise PracticeBlocked(code)

    def account_check(self):
        from .guard import AccountGuard
        account = self.cfg.accounts["accounts"][self.account_alias]
        AccountGuard(self.cfg).assert_tradable(self.account_alias)
        budget = finite(self.policy["strategy_budget_usd"])
        if (self.policy["account_alias"] != self.account_alias or account["env"] != "paper"
                or account.get("simulated") is not True or account.get("market_id") != 100
                or str(account["account_id"])[-4:] != self.policy["account_last4"]
                or budget <= 0
                or bool(self.policy["unattended_enabled"]) != (self.account_alias == "competition")):
            raise PracticeBlocked("PRACTICE_ACCOUNT_POLICY_MISMATCH")
        saved = self._get("account_fingerprint") if self.db else None
        if saved and saved != fingerprint(self.cfg, self.account_alias):
            raise PracticeBlocked("ACCOUNT_BINDING_CHANGED")

    def _fresh(self, value, maximum):
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None or not 0 <= (self.clock() - parsed).total_seconds() <= maximum:
            raise PracticeBlocked("STALE_OR_FUTURE_DATA")

    def _check_snapshot(self, snap):
        self.account_check()
        if (snap.get("account_fingerprint") != fingerprint(self.cfg, self.account_alias)
                or snap.get("account_alias") != self.account_alias or snap.get("simulated") is not True
                or snap.get("market_id") != 100 or snap.get("complete") is not True):
            raise PracticeBlocked("SNAPSHOT_ACCOUNT_OR_COMPLETENESS")
        self._fresh(snap["captured_at"], self.policy["risk"]["max_snapshot_age_seconds"])
        for key in ("cash", "free_cash", "total_assets"):
            if finite(snap[key]) < 0:
                raise PracticeBlocked("INVALID_ACCOUNT_FUNDS")
        if not isinstance(snap["positions"], dict) or not isinstance(snap["orders"], list):
            raise PracticeBlocked("INCOMPLETE_SNAPSHOT")

    def initialize(self, snap):
        self._check_snapshot(snap)
        if self._get("initialized"):
            return self.reconcile(snap)
        if snap["positions"] or any(o["status"] not in TERMINAL for o in snap["orders"]):
            self.block("INITIAL_ACCOUNT_NOT_FLAT")
        with self.db:
            budget = finite(self.policy["strategy_budget_usd"])
            self._set("initialized", True)
            self._set("baseline_at", snap["captured_at"])
            self._set("baseline_cash", finite(snap["cash"]))
            self._set("baseline_order_ids", [o["broker_order_id"] for o in snap["orders"]])
            self._set("strategy_budget", budget)
            self._set("account_alias", self.account_alias)
            self._set("cash", budget)
            self._set("last_equity", budget)
            self._set("peak_equity", budget)
            self._set("day_start_equity", budget)
            self._set("day", self.clock().astimezone(ET).date().isoformat())
            self._set("account_fingerprint", fingerprint(self.cfg, self.account_alias))
            self._set("account_last4", self.policy["account_last4"])
        self.event("INITIALIZED", f"STRATEGY_BUDGET_{int(budget)}")
        return self.reconcile(snap)

    def _sync(self, rec, observed):
        state = observed["status"]
        if state not in ACTIVE | TERMINAL or state == "PREPARED":
            raise PracticeBlocked("UNKNOWN_BROKER_STATUS")
        if rec["broker_order_id"] and str(observed["broker_order_id"]) != rec["broker_order_id"]:
            raise PracticeBlocked("BROKER_ORDER_ID_CHANGED")
        for field, expected in (("symbol", rec["symbol"]), ("side", rec["side"]), ("qty", rec["qty"])):
            if observed[field] != expected:
                raise PracticeBlocked("ORDER_IDENTITY_MISMATCH")
        if abs(finite(observed["price"]) - rec["price"]) > 0.0001:
            raise PracticeBlocked("ORDER_PRICE_MISMATCH")
        filled = observed["filled_qty"]
        if isinstance(filled, bool) or not isinstance(filled, int) or not rec["filled_qty"] <= filled <= rec["qty"]:
            raise PracticeBlocked("INVALID_CUMULATIVE_FILL")
        if state == "FILLED" and filled != rec["qty"]:
            raise PracticeBlocked("INCOMPLETE_FILLED_STATE")
        if state == "PARTIAL" and not 0 < filled < rec["qty"]:
            raise PracticeBlocked("INVALID_PARTIAL_STATE")
        if rec["status"] in TERMINAL and (state != rec["status"] or filled != rec["filled_qty"]):
            raise PracticeBlocked("TERMINAL_ORDER_CHANGED")
        avg = finite(observed["avg_fill_price"])
        estimates = self._get("fee_estimates", {})
        was_estimated = rec["cid"] in estimates
        estimated = observed.get("fee") is None
        if estimated:
            assumption = json.loads(rec["proposal"]).get("paper_fee_assumption", {})
            if (not self.assume_paper_fees or not filled or rec["symbol"] != "SPY"
                    or assumption.get("model") != "ordinary_spy_conservative_half_dollar_v1"):
                raise PracticeBlocked("FEE_UNVERIFIED")
            if rec["filled_qty"] and not was_estimated:
                raise PracticeBlocked("VERIFIED_FEE_EVIDENCE_MISSING")
            fee = finite(assumption["per_order_usd"])
            if fee < paper_fee_reserve(rec["qty"], avg):
                raise PracticeBlocked("FEE_ESTIMATE_EXCEEDED")
            estimates[rec["cid"]] = fee
        else:
            fee = finite(observed["fee"])
            estimates.pop(rec["cid"], None)
        if fee < 0 or (fee < rec["fee"] and not was_estimated) or (filled and avg <= 0):
            raise PracticeBlocked("INVALID_FILL_OR_FEE")
        self._set("fee_estimates", estimates)
        if filled and ((rec["side"] == "BUY" and avg > rec["price"] + 0.0001)
                       or (rec["side"] == "SELL" and avg < rec["price"] - 0.0001)):
            raise PracticeBlocked("UNEXPECTED_LIMIT_FILL")
        delta = filled - rec["filled_qty"]
        cost_delta = filled * avg - rec["filled_qty"] * rec["avg_fill"]
        if delta == 0 and abs(cost_delta) > 0.001:
            raise PracticeBlocked("FILL_PRICE_CORRECTION_REQUIRES_REVIEW")
        position = self.db.execute("SELECT * FROM positions WHERE symbol=?", (rec["symbol"],)).fetchone()
        if delta:
            proposal = json.loads(rec["proposal"])
            if rec["side"] == "BUY":
                old_qty = position["qty"] if position else 0
                old_cost = old_qty * position["avg_price"] if position else 0
                self.db.execute("""INSERT INTO positions VALUES (?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(symbol) DO UPDATE SET qty=excluded.qty, avg_price=excluded.avg_price""",
                    (rec["symbol"], old_qty + delta, (old_cost + cost_delta) / (old_qty + delta),
                     proposal["stop"], proposal["target"], proposal.get("opening_high", 0),
                     rec["created_at"], rec["cid"], proposal.get("purpose", "strategy")))
            else:
                if not position or delta > position["qty"]:
                    raise PracticeBlocked("SELL_FILL_EXCEEDS_POSITION")
                if delta == position["qty"]:
                    self.db.execute("DELETE FROM positions WHERE symbol=?", (rec["symbol"],))
                else:
                    self.db.execute("UPDATE positions SET qty=qty-? WHERE symbol=?", (delta, rec["symbol"]))
        cash = self._get("cash") + (-cost_delta if rec["side"] == "BUY" else cost_delta) - (fee - rec["fee"])
        self._set("cash", round(cash, 6))
        self.db.execute("UPDATE orders SET status=?,filled_qty=?,avg_fill=?,fee=?,broker_order_id=? WHERE cid=?",
                        (state, filled, avg, fee, str(observed["broker_order_id"]), rec["cid"]))
        if delta or state != rec["status"] or fee != rec["fee"] or estimated != was_estimated:
            self.db.execute("INSERT INTO decisions(ts,event,code,detail) VALUES (?,?,?,?)",
                            (stamp(self.clock()), "ORDER_STATE", state,
                             json.dumps({"cid": rec["cid"], "filled_qty": filled, "fee": fee,
                                         "fee_source": "ESTIMATED" if estimated else "VERIFIED"})))

    def reconcile(self, snap):
        try:
            self._check_snapshot(snap)
            if not self._get("initialized"):
                raise PracticeBlocked("NOT_INITIALIZED")
            observed = {}
            for item in snap["orders"]:
                cid = item.get("cid")
                if cid in observed:
                    raise PracticeBlocked("DUPLICATE_BROKER_ORDER_TAG")
                observed[cid] = item
            known = {r["cid"]: r for r in self.db.execute("SELECT * FROM orders ORDER BY created_at,rowid")}
            problems = []
            with self.db:
                for cid, rec in known.items():
                    if cid not in observed:
                        if rec["status"] in ACTIVE:
                            problems.append("ORDER_OUTCOME_UNRESOLVED")
                        continue
                    self._sync(rec, observed[cid])
                for cid, item in observed.items():
                    if cid not in known and (item["status"] not in TERMINAL
                            or item["broker_order_id"] not in self._get("baseline_order_ids", [])):
                        problems.append("UNTRACKED_BROKER_ORDER")
                positions = {r["symbol"]: r["qty"] for r in self.db.execute("SELECT * FROM positions")}
                actual = {k: v for k, v in snap["positions"].items() if v}
                if positions != actual:
                    problems.append("POSITION_MISMATCH")
                rows = {r["cid"]: r for r in self.db.execute("SELECT * FROM orders")}
                estimates = self._get("fee_estimates", {})
                batches = self._get("fee_cash_batches", [])
                settled = set()
                offset = 0.
                tolerance = self.policy["risk"]["cash_tolerance_usd"]
                for batch in batches:
                    settled.update(batch["cids"])
                    difference = sum(rows[cid]["fee"] for cid in batch["cids"]) - batch["cash_implied_total_fee"]
                    offset += difference
                    if not any(cid in estimates for cid in batch["cids"]) and abs(difference) > tolerance:
                        problems.append("VERIFIED_FEES_DISAGREE_WITH_CASH")
                allowance = sum(fee for cid, fee in estimates.items() if cid not in settled)
                if estimates and not self.assume_paper_fees:
                    problems.append("ESTIMATED_FEE_MODE_REQUIRED")
                expected_cash = self._get("baseline_cash") + self._get("cash") - self._get("strategy_budget", 100000) + offset
                variance = finite(snap["cash"]) - expected_cash
                if variance < -tolerance or variance > allowance + tolerance:
                    problems.append("CASH_OR_FEES_MISMATCH")
                reserved_cash = sum((r["qty"] - r["filled_qty"]) * r["price"]
                                    + max(self.policy["risk"]["fee_reserve_per_order_usd"],
                                          json.loads(r["proposal"]).get("paper_fee_assumption", {}).get("per_order_usd", 0))
                                    for r in rows.values() if r["side"] == "BUY" and r["status"] in ACTIVE)
                expected_free_cash = max(0, expected_cash - reserved_cash)
                if abs(finite(snap["free_cash"]) - expected_free_cash) > max(.02, expected_free_cash * .1):
                    problems.append("BUYING_POWER_MISMATCH")
                if (not problems and allowance and not positions
                        and all(r["status"] in TERMINAL for r in rows.values())):
                    cids = [cid for cid in rows if cid not in settled]
                    batch = {"cids": cids, "captured_at": snap["captured_at"],
                             "cash_implied_total_fee": round(sum(rows[cid]["fee"] for cid in cids) - variance, 6)}
                    batches.append(batch)
                    self._set("fee_cash_batches", batches)
                    self.db.execute("INSERT INTO decisions(ts,event,code,detail) VALUES (?,?,?,?)",
                                    (stamp(self.clock()), "RECONCILIATION", "CASH_IMPLIED_FEES_NOT_ITEMIZED",
                                     json.dumps(batch)))
                verdict = "MISMATCH" if problems else ("ESTIMATED_FEES" if estimates else "CLEAN")
                recon = {"verdict": verdict, "problems": problems,
                         "captured_at": snap["captured_at"], "cash_variance": round(variance, 4),
                         "fee_source": "ESTIMATED" if estimates else "VERIFIED",
                         "unsettled_fee_allowance": round(allowance, 6),
                         "cash_implied_batches": batches}
                self._set("reconciliation", recon)
                self._set("broker_free_cash", snap["free_cash"])
                self._set("broker_cash", snap["cash"])
            self.event("RECONCILIATION", verdict, problems=problems)
            return recon
        except (PracticeBlocked, KeyError, TypeError, ValueError) as exc:
            code = str(exc) if isinstance(exc, PracticeBlocked) else "MALFORMED_BROKER_SNAPSHOT"
            recon = {"verdict": "UNVERIFIED", "problems": [code], "captured_at": stamp(self.clock())}
            with self.db:
                self._set("reconciliation", recon)
            self.event("RECONCILIATION", "UNVERIFIED", problems=[code])
            return recon

    def reconciliation_ok(self, recon):
        return recon.get("verdict") == "CLEAN" or (
            self.assume_paper_fees and recon.get("verdict") == "ESTIMATED_FEES")

    def _require_clean(self):
        recon = self._get("reconciliation", {})
        if not self.reconciliation_ok(recon):
            self.block("RECONCILIATION_REQUIRED")
        try:
            self._fresh(recon["captured_at"], self.policy["risk"]["max_snapshot_age_seconds"])
        except PracticeBlocked:
            self.block("RECONCILIATION_STALE")
        if self.db.execute("SELECT 1 FROM orders WHERE status IN ('UNKNOWN','PREPARED')").fetchone():
            self.block("ORDER_OUTCOME_UNRESOLVED")

    def _quote(self, quote, symbol="SPY"):
        if quote.get("symbol") != symbol:
            self.block("WRONG_QUOTE_SYMBOL")
        self._fresh(quote["captured_at"], self.policy["risk"]["max_quote_age_seconds"])
        bid, ask = finite(quote["bid"]), finite(quote["ask"])
        if not 0 < bid <= ask or (ask - bid) / bid * 10000 > self.policy["risk"]["max_spread_bps"]:
            self.block("INVALID_OR_WIDE_SPREAD")
        return bid, ask

    def _entry_strategy(self):
        return "dip_hold" if self.policy.get("strategy", {}).get("name", "").startswith("dip_recovery") else "orb"

    def _times(self, trade_date=None):
        """The local plane mirrors the approved policy's entry window when it defines one."""
        times = self.cfg.session_times(trade_date)
        strategy = self.policy.get("strategy", {})
        if not (strategy.get("entry_start_et") and strategy.get("entry_end_et")):
            return times
        start = parse_hhmm(strategy["entry_start_et"])
        end = parse_hhmm(strategy["entry_end_et"])
        if times.early_close:
            end = min(end, times.entry_end)
        return SessionTimes(start, end, times.flat_by, times.early_close, times.entries_allowed)

    def _overnight_allowed(self):
        if not self.policy["strategy"].get("hold_overnight") or self.run_approval_path is None:
            return False
        try:
            approved = json.loads(self.run_approval_path.read_text())
        except (OSError, ValueError):
            return False
        return (approved.get("kind") == "competition_autonomous_probation_run"
                and approved.get("status") == "APPROVED"
                and approved.get("allow_overnight") is True
                and approved.get("account_alias") == self.account_alias)

    def _qca_entry(self, proposal):
        if self.qca_decision_path is None:
            self.block("QCA_DECISION_REQUIRED")
        try:
            artifact = load_qca_decision(self.qca_decision_path, policy=self.policy,
                                         runtime=self.cfg.runtime, now=self.clock())
        except QcaDecisionError as exc:
            self.block(str(exc))
        if artifact["decision"] != "ENTER":
            self.block("QCA_DECISION_NO_TRADE")
        approved = artifact["proposal"]
        try:
            drift = abs(float(proposal["entry"]) - float(approved["entry"])) / float(proposal["entry"])
            target_gap = abs(float(proposal["target"]) - float(approved["target"]))
        except (KeyError, TypeError, ValueError, ZeroDivisionError):
            self.block("QCA_DECISION_PROPOSAL_MISMATCH")
        if (proposal.get("proposal_id") != approved.get("proposal_id")
                or any(proposal.get(k) != approved.get(k) for k in ("strategy", "symbol", "opening_high"))
                or drift > 0.0025 or target_gap > 0.005):
            self.block("QCA_DECISION_PROPOSAL_MISMATCH")
        self.event("QCA_DECISION", "ENTRY_AUTHORIZED", session_id=artifact["session_id"],
                   proposal_id=proposal["proposal_id"])

    def _sessions_held(self, entry_at):
        start = datetime.fromisoformat(entry_at.replace("Z", "+00:00")).astimezone(ET).date()
        today = self.clock().astimezone(ET).date()
        count, day = 0, start
        while day < today:
            day += timedelta(days=1)
            if day.weekday() < 5:
                count += 1
        return count

    def _state(self, quote, symbol="SPY"):
        bid, ask = self._quote(quote, symbol)
        with self.db:
            quotes = self._get("last_quotes", {})
            quotes[symbol] = {"bid": bid, "ask": ask, "captured_at": quote["captured_at"]}
            self._set("last_quotes", quotes)
        positions = {r["symbol"]: Position(r["symbol"], r["qty"], r["avg_price"],
                                           quotes.get(r["symbol"], {}).get("bid", r["avg_price"]))
                     for r in self.db.execute("SELECT * FROM positions")}
        equity = self._get("cash") + sum(p.market_value for p in positions.values())
        day = self.clock().astimezone(ET).date().isoformat()
        if self._get("day") != day:
            pending = self.db.execute(
                "SELECT 1 FROM orders WHERE status IN ('PREPARED','UNKNOWN','SUBMITTED','PARTIAL')").fetchone()
            overnight_ok = (bool(positions) and not pending and self._overnight_allowed()
                            and all(r["purpose"] == "strategy" for r in self.db.execute("SELECT purpose FROM positions")))
            if (positions or pending) and not overnight_ok:
                self.block("OVERNIGHT_STATE_REQUIRES_REVIEW")
            with self.db:
                self._set("day", day)
                self._set("day_start_equity", equity)
            if overnight_ok:
                self.event("OVERNIGHT_ROLLOVER", "POSITION_CARRIED_FORWARD",
                           symbols=[p.symbol for p in positions.values()])
        with self.db:
            self._set("peak_equity", max(equity, self._get("peak_equity", equity)))
            self._set("last_equity", equity)
            self._set("last_quote", {"bid": bid, "ask": ask, "captured_at": quote["captured_at"]})
        orders_today = self.db.execute("SELECT count(*) FROM orders WHERE day=?", (day,)).fetchone()[0]
        entries_today_by_symbol = {r["symbol"]: r["n"] for r in self.db.execute(
            "SELECT symbol, count(*) AS n FROM orders WHERE day=? AND side='BUY' GROUP BY symbol", (day,))}
        consecutive_losses = 0
        for trade in self.db.execute("""SELECT
                sell.filled_qty * sell.avg_fill - sell.fee
                - buy.filled_qty * buy.avg_fill - buy.fee AS pnl
                FROM orders buy JOIN orders sell ON sell.logical_key = buy.cid || '|EXIT'
                WHERE buy.side='BUY' AND sell.side='SELL' AND buy.filled_qty > 0
                AND sell.filled_qty=buy.filled_qty
                ORDER BY sell.created_at,sell.rowid"""):
            consecutive_losses = consecutive_losses + 1 if trade["pnl"] < 0 else 0
        return PortfolioState(equity=equity, cash=min(self._get("cash"), self._get("broker_free_cash")),
                              positions=positions, day_start_equity=self._get("day_start_equity"),
                              peak_equity=self._get("peak_equity"), orders_today=orders_today,
                              entries_today_by_symbol=entries_today_by_symbol, quote_age_s=0,
                              consecutive_losses=consecutive_losses,
                              now_et=self.clock().astimezone(ET))

    def _approval(self, path, *, side, qty, price, proposal):
        if not self.cfg.trading_enabled:
            self.block("TRADING_DISABLED")
        if path is None:
            self.block("HUMAN_APPROVAL_REQUIRED")
        resolved = Path(path).resolve()
        if not resolved.is_relative_to(self.approval_dir) or resolved.suffix != ".json":
            self.block("APPROVAL_PATH_INVALID")
        try:
            approved = json.loads(resolved.read_text())
            start = datetime.fromisoformat(approved["valid_from"].replace("Z", "+00:00"))
            end = datetime.fromisoformat(approved["valid_until"].replace("Z", "+00:00"))
            valid = (approved["status"] == "APPROVED" and approved["approved_by"] == "human"
                     and approved["account_alias"] == self.account_alias
                     and approved["account_fingerprint"] == fingerprint(self.cfg, self.account_alias)
                     and approved["symbol"] == proposal["symbol"] and approved["supervised"] is True
                     and approved["purpose"] == proposal["purpose"]
                     and start <= self.clock() <= end and side in approved["sides"]
                     and 0 < qty <= approved["max_qty"]
                     and (side != "BUY" or price <= approved["max_entry_limit"])
                     and (side != "SELL" or price >= approved["min_exit_limit"]))
            if proposal.get("paper_fee_assumption") and approved.get("allow_estimated_fees") is not True:
                self.block("FEE_ASSUMPTION_NOT_IN_RUN_APPROVAL")
            if side == "BUY":
                valid = valid and proposal["stop"] == approved["stop"] and proposal["target"] == approved["target"]
            if not valid:
                self.block("APPROVAL_SCOPE_MISMATCH")
            count = self.db.execute("SELECT count(*) FROM orders WHERE approval_id=?", (approved["run_id"],)).fetchone()[0]
            if count >= approved["max_submissions"]:
                self.block("APPROVAL_ORDER_CAP")
            return approved
        except (OSError, KeyError, TypeError, ValueError):
            self.block("APPROVAL_INVALID")

    def _run_approval(self, *, side, qty, price, proposal):
        if not self.cfg.trading_enabled:
            self.block("TRADING_DISABLED")
        if self.run_approval_path is None:
            self.block("HUMAN_APPROVAL_REQUIRED")
        resolved = self.run_approval_path
        if not resolved.is_relative_to(self.approval_dir) or resolved.suffix != ".json":
            self.block("APPROVAL_PATH_INVALID")
        try:
            approved = json.loads(resolved.read_text())
            start = datetime.fromisoformat(approved["valid_from"].replace("Z", "+00:00"))
            end = datetime.fromisoformat(approved["valid_until"].replace("Z", "+00:00"))
            valid = (approved.get("kind") == "competition_autonomous_probation_run"
                     and approved["status"] == "APPROVED" and approved["approved_by"] == "human"
                     and approved["account_alias"] == self.account_alias
                     and approved["account_fingerprint"] == fingerprint(self.cfg, self.account_alias)
                     and start <= self.clock() <= end
                     and proposal["symbol"] in approved["symbols"]
                     and side in approved["sides"]
                     and 0 < qty <= approved["max_qty_per_order"]
                     and approved.get("allow_estimated_fees") is True)
            if not valid:
                self.block("RUN_APPROVAL_SCOPE_MISMATCH")
            count = self.db.execute("SELECT count(*) FROM orders WHERE approval_id=?",
                                    (approved["run_id"],)).fetchone()[0]
            if count >= approved["max_orders_per_run"]:
                self.block("RUN_APPROVAL_ORDER_CAP")
            return approved
        except (OSError, KeyError, TypeError, ValueError):
            self.block("APPROVAL_INVALID")

    def validate_strategy_proposal(self, proposal, bars):
        try:
            validate(proposal, load_schema("proposal"))
            self._fresh(proposal["generated_at_utc"], self.policy["risk"]["max_proposal_age_seconds"])
        except (ContractError, ValueError, TypeError):
            self.block("MALFORMED_PROPOSAL")
        computed = build_proposal(bars, self.policy, self.clock(), proposal["symbol"])
        if any(proposal[k] != computed[k] for k in computed if k != "generated_at_utc"):
            self.block("PROPOSAL_EVIDENCE_MISMATCH")
        return proposal

    def submit(self, broker, proposal, quote, *, approval_path=None, bars=None, side="BUY", qty=None,
               within_deadline=None):
        if self._reload_config:
            self.cfg = Config.load()
        if self._reload_policy:
            self.policy = load_policy()
        self.account_check()
        self._require_clean()
        if proposal.get("symbol") not in self.policy["strategy"]["symbols"] or proposal.get("strategy") not in {"orb", "dip_hold"}:
            self.block("INELIGIBLE_PROPOSAL")
        if side not in {"BUY", "SELL"}:
            self.block("INVALID_SIDE")
        state = self._state(quote, proposal.get("symbol", "SPY"))
        bid, ask = self._quote(quote, proposal.get("symbol", "SPY"))
        symbol = proposal["symbol"]
        risk = self.policy["risk"]
        day = self.clock().astimezone(ET).date().isoformat()
        times = self._times(day)
        local = self.clock().astimezone(ET)
        if local.weekday() >= 5 or not 9 * 60 + 30 <= state.minutes_et < 16 * 60:
            self.block("OUTSIDE_REGULAR_SESSION")
        open_orders = list(self.db.execute("SELECT * FROM orders WHERE status IN ('PREPARED','UNKNOWN','SUBMITTED','PARTIAL')"))
        if open_orders:
            self.block("OPEN_ORDER_REQUIRES_RECONCILIATION_OR_CANCEL")
        proposal = dict(proposal)
        proposal.setdefault("purpose", "strategy")
        if side == "BUY":
            if self.policy["kill_switch"]:
                self.block("KILL_SWITCH")
            if not times.entries_allowed or not times.entry_start <= state.minutes_et <= times.entry_end:
                self.block("NO_NEW_ENTRIES")
            if state.orders_today >= risk["max_orders_per_day"] - 1:
                self.block("RESERVE_EXIT_ORDER_CAPACITY")
            if state.entries_today_by_symbol.get(symbol, 0) >= risk["max_entries_per_symbol_per_day"]:
                self.block("MAX_ENTRIES_PER_SYMBOL")
            if state.day_start_equity - state.equity >= risk["daily_loss_usd"] or state.peak_equity - state.equity >= risk["drawdown_usd"]:
                self.block("LOSS_HALT")
            if len(state.positions) >= risk["max_positions"]:
                self.block("MAX_POSITIONS")
            self._fresh(proposal["generated_at_utc"], risk["max_proposal_age_seconds"])
            if proposal["purpose"] == "strategy":
                self.validate_strategy_proposal({k: v for k, v in proposal.items() if k != "purpose"}, bars or [])
                if self.policy.get("qca_decision_required"):
                    self._qca_entry(proposal)
                price = round(min(ask, proposal["entry"] * (1 + risk["entry_slippage_bps"] / 10000)), 2)
            elif proposal["purpose"] == "execution_rehearsal_not_strategy_performance":
                price = round(finite(proposal["entry"]), 2)
                if qty != 1 or price > self.policy["initial_test"]["max_entry_notional_usd"]:
                    self.block("INITIAL_TEST_CAP")
            else:
                self.block("UNKNOWN_TRADE_PURPOSE")
            stop, target = finite(proposal["stop"]), finite(proposal["target"])
            stop_limit = float(self.policy["strategy"].get("stop_pct", .05)) + risk["entry_slippage_bps"] / 10000
            if not 0 < stop < price < target or (price - stop) / price > stop_limit + 1e-9:
                self.block("INVALID_PROTECTIVE_LEVELS")
            proposal.pop("paper_fee_assumption", None)
            open_risk = sum((r["avg_price"] - r["stop"]) * r["qty"]
                            for r in self.db.execute("SELECT * FROM positions"))
            instrument_cap = float(self.cfg.instruments["symbols"].get(
                symbol, {}).get("max_notional_usd", risk["max_position_usd"]))
            maximum = practice_position_size(self.policy, state, entry=price, stop=stop,
                                             symbol=symbol, open_stop_risk_usd=open_risk,
                                             notional_cap_usd=instrument_cap)
            if self.assume_paper_fees:
                fee = max(risk["fee_reserve_per_order_usd"], paper_fee_reserve(max(1, maximum), target))
                maximum = practice_position_size(self.policy, state, entry=price, stop=stop,
                                                 fee_per_order=fee, symbol=symbol,
                                                 open_stop_risk_usd=open_risk,
                                                 notional_cap_usd=instrument_cap)
                proposal["paper_fee_assumption"] = {
                    "model": "ordinary_spy_conservative_half_dollar_v1", "per_order_usd": fee}
            qty = maximum if qty is None else qty
            if isinstance(qty, bool) or not isinstance(qty, int) or not 0 < qty <= maximum:
                self.block("RISK_SIZING_REJECTED")
            logical_key = f"{self.account_alias}|{proposal['strategy']}|{symbol}|{day}|BUY"
        else:
            position = self.db.execute("SELECT * FROM positions WHERE symbol=?", (symbol,)).fetchone()
            if not position:
                self.block("NO_POSITION_TO_EXIT")
            qty = position["qty"] if qty is None else qty
            if isinstance(qty, bool) or not isinstance(qty, int) or not 0 < qty <= position["qty"]:
                self.block("EXIT_QTY_INVALID")
            price = round(bid * (1 - risk["exit_limit_offset_bps"] / 10000), 2)
            proposal = json.loads(self.db.execute("SELECT proposal FROM orders WHERE cid=?", (position["entry_cid"],)).fetchone()[0])
            logical_key = f"{position['entry_cid']}|EXIT"
        if approval_path is None and self.run_approval_path is not None:
            approval = self._run_approval(side=side, qty=qty, price=price, proposal=proposal)
            approval_source = self.run_approval_path
        else:
            approval = self._approval(approval_path, side=side, qty=qty, price=price, proposal=proposal)
            approval_source = Path(approval_path)
        intent = OrderIntent(self.account_alias, symbol, side, qty, price, strategy=proposal["strategy"], bar_ts=proposal["bar_ts"])
        pipeline = OrderPipeline(self.cfg, idempotency=_SqlIdempotency(self.db),
                                 audit=AuditLog(self.path.parent / "audit"))
        decision = pipeline.propose(intent, state)
        if not decision.approved:
            self.block("PIPELINE_" + "_".join(decision.codes))
        cid = decision.client_order_id
        config_before = json.dumps(vars(self.cfg), sort_keys=True)
        policy_before = json.dumps(self.policy, sort_keys=True)
        reconciled_at = self._get("reconciliation")["captured_at"]

        def before_send():
            if within_deadline is not None and not within_deadline():
                self.block("MONITOR_DEADLINE_REQUIRES_REVIEW")
            cfg = Config.load() if self._reload_config else self.cfg
            policy = load_policy() if self._reload_policy else self.policy
            if (json.dumps(vars(cfg), sort_keys=True) != config_before
                    or json.dumps(policy, sort_keys=True) != policy_before):
                self.block("POLICY_CHANGED_BEFORE_SUBMIT")
            if json.loads(approval_source.read_text()) != approval:
                self.block("APPROVAL_CHANGED_BEFORE_SUBMIT")
            start = datetime.fromisoformat(approval["valid_from"].replace("Z", "+00:00"))
            end = datetime.fromisoformat(approval["valid_until"].replace("Z", "+00:00"))
            if not start <= self.clock() <= end:
                self.block("APPROVAL_EXPIRED_BEFORE_SUBMIT")
            self._fresh(reconciled_at, risk["max_snapshot_age_seconds"])
            self._quote(quote, symbol)
            if side == "BUY":
                self._fresh(proposal["generated_at_utc"], risk["max_proposal_age_seconds"])

        try:
            with self.db:
                self.db.execute("INSERT INTO orders(cid,logical_key,created_at,day,side,symbol,qty,price,status,approval_id,proposal) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                                (cid, logical_key, stamp(self.clock()), day, side, symbol, qty, price,
                                 "PREPARED", approval["run_id"], json.dumps(proposal, allow_nan=False)))
                self._set("reconciliation", {"verdict": "UNVERIFIED", "problems": ["SUBMISSION_PENDING"], "captured_at": stamp(self.clock())})
        except sqlite3.IntegrityError:
            self.block("DUPLICATE_LOGICAL_ORDER")
        self.event("ORDER_PREPARED", side, cid=cid, qty=qty, limit_price=price)
        try:
            response = broker.submit(intent, cid, before_send=before_send)
            if not isinstance(response, dict) or not response.get("broker_order_id"):
                raise ValueError("missing acknowledgement")
        except Exception as exc:
            if isinstance(exc, PracticeBlocked):
                self.event("HALT", str(exc), cid=cid)
            with self.db:
                self.db.execute("UPDATE orders SET status='UNKNOWN' WHERE cid=?", (cid,))
            self.event("HALT", "SUBMISSION_OUTCOME_UNKNOWN", cid=cid)
            return {"cid": cid, "status": "UNKNOWN"}
        with self.db:
            self.db.execute("UPDATE orders SET status='SUBMITTED',broker_order_id=? WHERE cid=?", (str(response["broker_order_id"]), cid))
        self.event("ORDER_SUBMITTED", "AWAIT_RECONCILIATION", cid=cid)
        return {"cid": cid, "status": "SUBMITTED"}

    def _ratchet_trail(self, position, session):
        multiplier = self.policy["strategy"].get("trailing_atr_mult")
        if not multiplier:
            return
        average_range = atr(session, self.policy["strategy"].get("atr_period", 14))
        if average_range <= 0:
            return
        trail = round(max(b.close for b in session) - float(multiplier) * average_range, 2)
        if trail > position["stop"]:
            with self.db:
                self.db.execute("UPDATE positions SET stop=? WHERE symbol=?", (trail, position["symbol"]))
            self.event("TRAIL_STOP_UPDATE", "TRAIL_RATCHET", symbol=position["symbol"], stop=trail)

    def exit_reason(self, quote, *, completed_close=None, symbol="SPY"):
        self._require_clean()
        position = self.db.execute("SELECT * FROM positions WHERE symbol=?", (symbol,)).fetchone()
        if not position:
            return None
        bid, _ = self._quote(quote, symbol)
        state = self._state(quote, symbol)
        if self.policy["kill_switch"]:
            return "KILL_SWITCH_EXIT"
        if bid <= position["stop"]:
            return "STOP"
        if bid >= position["target"]:
            return "TARGET"
        if state.day_start_equity - state.equity >= self.policy["risk"]["daily_loss_usd"]:
            return "DAILY_LOSS_EXIT"
        if state.peak_equity - state.equity >= self.policy["risk"]["drawdown_usd"]:
            return "DRAWDOWN_EXIT"
        times = self._times(self.clock().astimezone(ET).date())
        day = self.clock().astimezone(ET).date().isoformat()
        strategy = self.policy["strategy"]
        if day in strategy.get("flat_on_dates", []) and state.minutes_et >= times.flat_by - 5:
            return "PRE_CLOSE_FLATTEN"
        if position["purpose"] == "strategy" and strategy.get("max_hold_sessions"):
            if self._sessions_held(position["entry_at"]) >= int(strategy["max_hold_sessions"]):
                return "MAX_HOLD_SESSIONS"
        if not self.policy["strategy"].get("hold_overnight"):
            cutoffs = [parse_hhmm(self.policy["strategy"]["flat_by_et"]), times.flat_by - 5]
            release = self.policy["strategy"].get("release_flatten_et", {}).get(day)
            if release:
                cutoffs.append(parse_hhmm(release))
            if state.minutes_et >= min(cutoffs):
                return "SESSION_FLATTEN"
        if position["purpose"] == "execution_rehearsal_not_strategy_performance":
            age = (self.clock() - datetime.fromisoformat(position["entry_at"].replace("Z", "+00:00"))).total_seconds()
            if age >= self.policy["initial_test"]["max_holding_seconds"]:
                return "TEST_TIME_EXIT"
        if completed_close is not None and position["opening_high"] > 0 and finite(completed_close) < position["opening_high"]:
            return "FAILED_BREAKOUT"
        return None

    def watch_exits(self, broker, *, approval_path=None, execute=False, supervised=False,
                    duration_seconds=120, poll_seconds=2, monotonic=None, wait=None):
        import time

        timer, pause = monotonic or time.monotonic, wait or time.sleep
        polls = 0
        try:
            if not supervised:
                self.block("SUPERVISION_REQUIRED")
            if (any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v)
                    for v in (duration_seconds, poll_seconds))
                    or not 0 < duration_seconds <= 300 or not .5 <= poll_seconds <= 5
                    or poll_seconds > duration_seconds):
                self.block("INVALID_MONITOR_WINDOW")
            if execute and approval_path is None:
                self.block("HUMAN_APPROVAL_REQUIRED")
            deadline = timer() + duration_seconds
            self.event("MONITOR", "SUPERVISED_EXIT_MONITOR_STARTED", execute=execute,
                       duration_seconds=duration_seconds, poll_seconds=poll_seconds)
            while timer() < deadline:
                if self._reload_config:
                    self.cfg = Config.load()
                if self._reload_policy:
                    self.policy = load_policy()
                self.account_check()
                if execute and not self.cfg.trading_enabled:
                    self.block("TRADING_DISABLED")
                polls += 1
                self.event("HEARTBEAT", "EXIT_MONITOR_POLL", poll=polls)
                recon = self.initialize(broker.snapshot())
                if not self.reconciliation_ok(recon):
                    self.block(recon["problems"][0] if recon["problems"] else "ESTIMATED_FEE_MODE_REQUIRED")
                self._require_clean()
                positions = list(self.db.execute("SELECT * FROM positions"))
                pending = list(self.db.execute(
                    "SELECT * FROM orders WHERE status IN ('PREPARED','UNKNOWN','SUBMITTED','PARTIAL')"))
                if self.db.execute("SELECT 1 FROM orders WHERE status='REJECTED' AND day=?",
                                   (self.clock().astimezone(ET).date().isoformat(),)).fetchone():
                    self.block("BROKER_ORDER_REJECTED")
                if not positions and not pending:
                    self.event("MONITOR", "FLAT_RECONCILED")
                    return {"status": "FLAT", "polls": polls}
                if timer() >= deadline:
                    break
                local = self.clock().astimezone(ET)
                cutoffs = [parse_hhmm(self.policy["strategy"]["flat_by_et"]),
                           self._times(local.date()).flat_by - 5]
                release = self.policy["strategy"].get("release_flatten_et", {}).get(local.date().isoformat())
                if release:
                    cutoffs.append(parse_hhmm(release))
                cutoff = min(cutoffs)
                if pending and local.hour * 60 + local.minute >= cutoff:
                    self.block("OPEN_ORDER_AT_CUTOFF")
                for position in positions:
                    sym = position["symbol"]
                    if any(order["side"] == "SELL" and order["symbol"] == sym for order in pending):
                        continue
                    prior_exit = self.db.execute("SELECT status FROM orders WHERE logical_key=?",
                                                 (position["entry_cid"] + "|EXIT",)).fetchone()
                    if prior_exit and prior_exit["status"] in TERMINAL:
                        self.block("EXIT_ORDER_NOT_FILLED")
                    quote = broker.quote(sym)
                    reason = self.exit_reason(quote, symbol=sym)
                    if not reason and position["purpose"] == "strategy" and "opening_bars" in self.policy["strategy"]:
                        session = completed_session(broker.bars(sym), self.clock())
                        quote = broker.quote(sym)
                        reason = self.exit_reason(quote, completed_close=session[-1].close, symbol=sym)
                    if timer() >= deadline:
                        break
                    if reason:
                        self.event("EXIT_DECISION", reason, symbol=sym)
                        if any(order["side"] == "BUY" and order["symbol"] == sym for order in pending):
                            self.block("OPEN_ORDER_REQUIRES_RECONCILIATION_OR_CANCEL")
                        if not pending:
                            if not execute:
                                return {"status": "SHADOW_EXIT", "reason": reason, "symbol": sym, "polls": polls}
                            result = self.submit(broker, {"symbol": sym, "strategy": self._entry_strategy()}, quote,
                                                 approval_path=approval_path, side="SELL",
                                                 within_deadline=lambda: timer() < deadline)
                            if result["status"] == "UNKNOWN":
                                return {**result, "reason": "SUBMISSION_OUTCOME_UNKNOWN",
                                        "human_action_required": True, "polls": polls}
                            pending = list(self.db.execute(
                                "SELECT * FROM orders WHERE status IN ('PREPARED','UNKNOWN','SUBMITTED','PARTIAL')"))
                awaiting = self.db.execute("SELECT 1 FROM orders WHERE side='SELL' AND status IN ('PREPARED','UNKNOWN','SUBMITTED','PARTIAL')").fetchone()
                self.event("MONITOR", "AWAIT_EXIT_RECONCILIATION" if awaiting else "MONITOR_POSITION")
                remaining = deadline - timer()
                if remaining > 0:
                    pause(min(poll_seconds, remaining))
            self.block("MONITOR_DEADLINE_REQUIRES_REVIEW")
        except (PracticeBlocked, OSError, TimeoutError, ValueError, KeyError, TypeError, KeyboardInterrupt) as exc:
            if isinstance(exc, PracticeBlocked):
                code = str(exc)
            elif isinstance(exc, KeyboardInterrupt):
                code = "MONITOR_INTERRUPTED"
            elif isinstance(exc, (OSError, TimeoutError)):
                code = "BROKER_CONNECTION_LOST"
            else:
                code = "MONITOR_INPUT_OR_BROKER_INVALID"
            self.event("HALT", code)
            return {"status": "BLOCKED", "reason": code, "human_action_required": True, "polls": polls}
        finally:
            self.event("MONITOR", "EXIT_MONITOR_STOPPED")

    def cycle(self, broker, scout, *, approval_path=None, execute=False, symbol=None, allow_entry=True):
        symbol = symbol or self.policy["strategy"]["symbols"][0]
        try:
            recon = self.initialize(broker.snapshot())
            if not self.reconciliation_ok(recon):
                self.block("RECONCILIATION_REQUIRED")
            quote = broker.quote(symbol)
            self._state(quote, symbol)
            reason = self.exit_reason(quote, symbol=symbol)
            position = self.db.execute("SELECT * FROM positions WHERE symbol=?", (symbol,)).fetchone()
            if not reason and position and position["purpose"] == "strategy" and "opening_bars" in self.policy["strategy"]:
                session = completed_session(broker.bars(symbol), self.clock())
                self._ratchet_trail(position, session)
                quote = broker.quote(symbol)
                reason = self.exit_reason(quote, completed_close=session[-1].close, symbol=symbol)
            if reason:
                self.event("EXIT_DECISION", reason, symbol=symbol)
                if execute:
                    return self.submit(broker, {"symbol": symbol, "strategy": self._entry_strategy()}, quote,
                                       approval_path=approval_path, side="SELL")
                return {"status": "SHADOW_EXIT", "reason": reason, "symbol": symbol}
            if position:
                self.event("HOLD", "MONITOR_POSITION", symbol=symbol)
                return {"status": "HOLD", "symbol": symbol}
            if not allow_entry:
                self.event("NO_TRADE", "NOT_TOP_MOMENTUM", symbol=symbol)
                return {"status": "NO_TRADE", "reason": "NOT_TOP_MOMENTUM", "symbol": symbol}
            bars = broker.bars(symbol)
            rules = self.policy["strategy"]
            if symbol in rules.get("sec_status_guard_symbols", []):
                status = broker.security_status(symbol)
                if status.get("sec_status") != "NORMAL" or status.get("suspension"):
                    self.event("NO_TRADE", "SEC_STATUS_ABNORMAL", symbol=symbol)
                    return {"status": "NO_TRADE", "reason": "SEC_STATUS_ABNORMAL", "symbol": symbol}
            confirmation = rules.get("confirmation_bars_by_symbol", {}).get(symbol)
            if confirmation:
                session = completed_session(bars, self.clock())
                opening = session[:int(rules["opening_bars"])]
                opening_high = max(b.high for b in opening)
                if (len(session) < int(rules["opening_bars"]) + int(confirmation)
                        or not all(b.close > opening_high for b in session[-int(confirmation):])):
                    self.event("NO_TRADE", "CONFIRMATION_PENDING", symbol=symbol)
                    return {"status": "NO_TRADE", "reason": "CONFIRMATION_PENDING", "symbol": symbol}
            proposal = scout(bars, self.policy, self.clock())
            self.validate_strategy_proposal(proposal, bars)
            self.event("PROPOSAL", "SCOUT_PROPOSAL", proposal=proposal)
            if not execute:
                self.event("NO_TRADE", "SHADOW_ONLY", symbol=symbol)
                return {"status": "SHADOW", "proposal": proposal, "symbol": symbol}
            return self.submit(broker, proposal, quote, approval_path=approval_path, bars=bars)
        except (PracticeBlocked, OSError, ValueError, KeyError, TypeError) as exc:
            scout_codes = {"TIMEZONE_REQUIRED", "BARS_NOT_MONOTONIC", "BAD_BAR", "BAD_OHLC",
                           "OPENING_RANGE_INCOMPLETE", "BAR_GAP", "STALE_BARS", "SYMBOL_NOT_ELIGIBLE",
                           "OUTSIDE_STRATEGY_WINDOW", "WARMUP", "ENTRY_WINDOW_CLOSED", "NO_OVERNIGHT_CARRY",
                           "NO_BREAKOUT", "WEAK_VOLUME", "DEGENERATE_STOP", "NOT_IN_DIP_STATE",
                           "DAILY_HISTORY_INCOMPLETE", "DAILY_HISTORY_MISSING", "STALE_DAILY_BARS",
                           "DAILY_BAR_MALFORMED", "DAILY_BARS_NOT_MONOTONIC", "TARGET_BELOW_ENTRY"}
            code = (str(exc) if isinstance(exc, PracticeBlocked) or
                    (isinstance(exc, ValueError) and str(exc) in scout_codes)
                    else "CYCLE_INPUT_OR_BROKER_INVALID")
            self.event("NO_TRADE", code)
            return {"status": "BLOCKED", "reason": code}

    def cycle_universe(self, broker, scout_factory, *, approval_path=None, execute=False):
        symbols = list(self.policy["strategy"]["symbols"])
        top = set(symbols)
        if self.policy["strategy"].get("rank_by_momentum"):
            scores = {}
            for symbol in symbols:
                try:
                    session = completed_session(broker.bars(symbol), self.clock())
                    scores[symbol] = session[-1].close / session[0].open
                except Exception:
                    scores[symbol] = 0.0
            symbols.sort(key=lambda s: scores[s], reverse=True)
            top = set(symbols[:int(self.policy["strategy"].get("top_n", len(symbols)))])
        results = {}
        for symbol in symbols:
            result = self.cycle(broker, scout_factory(symbol), symbol=symbol,
                                approval_path=approval_path, execute=execute,
                                allow_entry=symbol in top)
            results[symbol] = result
            if result["status"] in {"BLOCKED", "UNKNOWN"} and result.get("reason") not in UNIVERSE_CONTINUE:
                break
        return {"status": "UNIVERSE_CYCLE", "results": results}


UNIVERSE_CONTINUE = {"NO_BREAKOUT", "WEAK_VOLUME", "OUTSIDE_STRATEGY_WINDOW", "WARMUP", "ENTRY_WINDOW_CLOSED",
                     "DEGENERATE_STOP", "OPENING_RANGE_INCOMPLETE", "CONFIRMATION_PENDING", "SEC_STATUS_ABNORMAL",
                     "SYMBOL_NOT_ELIGIBLE", "NO_NEW_ENTRIES", "MAX_ENTRIES_PER_SYMBOL", "MAX_POSITIONS",
                     "RISK_SIZING_REJECTED", "RESERVE_EXIT_ORDER_CAPACITY", "NOT_TOP_MOMENTUM",
                     "NOT_IN_DIP_STATE", "TARGET_BELOW_ENTRY", "DAILY_HISTORY_INCOMPLETE"}


def monitor_snapshot(db_path=DEFAULT_DB):
    path = Path(db_path)
    result = {"status": "NOT_INITIALIZED", "mode": "MANUAL_PRACTICE_ONLY", "account_alias": "paper_test",
              "account_last4": "", "strategy_budget": 100000, "strategy_equity": None,
              "strategy_cash": None, "pnl": None, "positions": [], "orders": [], "decisions": [],
              "reconciliation": {"verdict": "UNVERIFIED"}, "heartbeat": None,
              "protection": {"mode": "supervised_local_polling", "continuous": False},
              "blockers": ["HUMAN_ORDER_APPROVAL_REQUIRED", "UNATTENDED_DISABLED"]}
    if not path.is_file():
        return result
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    try:
        meta = {r["key"]: json.loads(r["value"]) for r in db.execute("SELECT * FROM meta")}
        budget = meta.get("strategy_budget", 100000)
        result.update(status="INITIALIZED" if meta.get("initialized") else "NOT_INITIALIZED",
                      account_alias=meta.get("account_alias", "paper_test"),
                      account_last4=meta.get("account_last4", ""), strategy_budget=budget,
                      strategy_cash=meta.get("cash"),
                      strategy_equity=meta.get("last_equity"), reconciliation=meta.get("reconciliation", result["reconciliation"]))
        if result["strategy_equity"] is not None:
            result["pnl"] = round(result["strategy_equity"] - budget, 2)
        result["positions"] = [dict(r) for r in db.execute("SELECT * FROM positions")]
        result["orders"] = [dict(r) for r in db.execute("SELECT cid,created_at,side,symbol,qty,price,status,filled_qty,avg_fill,fee FROM orders ORDER BY rowid DESC LIMIT 50")]
        estimates = meta.get("fee_estimates", {})
        result["pnl_basis"] = "ESTIMATED_FEES" if estimates else "VERIFIED_FEES"
        result["broker_cash"] = meta.get("broker_cash")
        for order in result["orders"]:
            order["fee_source"] = "ESTIMATED" if order["cid"] in estimates else ("VERIFIED" if order["filled_qty"] else "NOT_FILLED")
        result["decisions"] = [dict(r) for r in db.execute("SELECT seq,ts,event,code FROM decisions ORDER BY seq DESC LIMIT 100")]
        heartbeat = db.execute("SELECT ts FROM decisions WHERE event='HEARTBEAT' ORDER BY seq DESC LIMIT 1").fetchone()
        result["heartbeat"] = heartbeat[0] if heartbeat else None
        return result
    finally:
        db.close()
