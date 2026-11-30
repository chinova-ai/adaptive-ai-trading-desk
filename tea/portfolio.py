"""Read-only portfolio projection: broker snapshot + local ledger + frozen policy + offline research."""
from __future__ import annotations

import csv
import io
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .config import ROOT

SNAPSHOT = ROOT / "logs/session/portfolio-snapshot.json"
REPLAY = ROOT / "logs/session/2026-11-18-mvp-replay.json"
DETAIL_KEYS = ("stage", "session_id", "event_id", "reason", "verdict", "broker_reads", "broker_writes",
               "retried", "replayed", "cloud_request_sent", "assume_paper_fees", "cash_variance")


def _instant(value):
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.tzinfo is None:
        raise ValueError("PORTFOLIO_TIMESTAMP_INVALID")
    return result


def _curve(scenario):
    trades = sorted(scenario["trades"], key=lambda t: _instant(t["exit_ts"]))
    budget = 100000.0
    gross = [budget]
    net = [budget]
    points = []
    peak = budget
    for trade in trades:
        gross.append(gross[-1] + trade["pnl"])
        net.append(net[-1] + trade["pnl"] - trade.get("fees", 0.0))
    end = scenario["result"]["end_equity"]
    values = net if abs(net[-1] - end) < 0.01 else gross
    basis = "NET_OF_RECORDED_FEES" if values is net else "GROSS_PNL_FEES_NOT_IN_TRADE_FIELD"
    if trades:
        points.append({"ts": trades[0]["entry_ts"], "equity": budget, "drawdown_pct": 0.0})
    for trade, equity in zip(trades, values[1:]):
        peak = max(peak, equity)
        points.append({"ts": trade["exit_ts"], "equity": round(equity, 2),
                       "drawdown_pct": round((peak - equity) / peak * 100, 4)})
    if not points:
        points.append({"ts": scenario["first_day"] + "T09:30:00-04:00", "equity": budget, "drawdown_pct": 0.0})
    return {"window": scenario["window"], "fee_per_order_usd": scenario["commission_per_order_usd"],
            "sessions": scenario["sessions"], "first_day": scenario["first_day"], "last_day": scenario["last_day"],
            "result": scenario["result"], "curve_basis": basis, "curve": points,
            "trades": [{"entry_ts": t["entry_ts"], "exit_ts": t["exit_ts"], "pnl": t["pnl"],
                        "fees": t.get("fees", 0.0), "r_multiple": t["r_multiple"], "reason": t["reason"],
                        "qty": t["qty"], "entry": t["entry"], "exit": t["exit"]} for t in trades]}


def _research():
    raw = json.loads(REPLAY.read_text())
    return {"record_type": raw["record_type"], "generated_at_utc": raw["generated_at_utc"],
            "limitations": raw["limitations"], "slippage_bps": raw["slippage_bps"],
            "scenarios": [_curve(s) for s in raw["scenarios"]]}


def _ledger(db_path):
    path = Path(db_path)
    out = {"decisions": [], "orders": [], "positions": [], "meta": {}}
    if not path.is_file():
        return out
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    try:
        out["meta"] = {r["key"]: json.loads(r["value"]) for r in db.execute("SELECT key,value FROM meta")}
        for row in db.execute("SELECT seq,ts,event,code,detail FROM decisions ORDER BY seq DESC LIMIT 200"):
            try:
                detail = json.loads(row["detail"])
            except (ValueError, TypeError):
                detail = {}
            out["decisions"].append({"seq": row["seq"], "ts": row["ts"], "event": row["event"], "code": row["code"],
                                     "detail": {k: detail[k] for k in DETAIL_KEYS if k in detail}})
        out["orders"] = [dict(r) for r in db.execute(
            "SELECT cid,created_at,day,side,symbol,qty,price,status,filled_qty,avg_fill,fee FROM orders ORDER BY rowid DESC LIMIT 100")]
        out["positions"] = [dict(r) for r in db.execute("SELECT symbol,qty,avg_price,stop,target,entry_at,purpose FROM positions")]
        return out
    finally:
        db.close()


def _equity(meta, positions):
    equity = meta.get("last_equity")
    if equity is None and meta.get("cash") is not None:
        equity = meta["cash"] + sum(p["qty"] * p["avg_price"] for p in positions)
    return equity


def _risk(policy, limits, ledger):
    meta = ledger["meta"]
    exposure = sum(p["qty"] * p["avg_price"] for p in ledger["positions"])
    equity = _equity(meta, ledger["positions"])
    open_risk = sum(p["qty"] * max(p["avg_price"] - p["stop"], 0) for p in ledger["positions"])
    day_loss = max((meta.get("day_start_equity", equity) or 0) - (equity or 0), 0) if equity is not None else 0
    drawdown = max((meta.get("peak_equity", equity) or 0) - (equity or 0), 0) if equity is not None else 0
    orders_today = sum(1 for o in ledger["orders"] if o["day"] == meta.get("day"))
    r = policy["risk"]
    rows = [
        {"label": "Per-trade stop risk", "used": open_risk, "limit": r["per_trade_usd"], "unit": "USD"},
        {"label": "Gross exposure", "used": exposure, "limit": r["max_gross_usd"], "unit": "USD"},
        {"label": "Open positions", "used": len(ledger["positions"]), "limit": r["max_positions"], "unit": "count"},
        {"label": "Orders today", "used": orders_today, "limit": r["max_orders_per_day"], "unit": "count"},
        {"label": "Daily loss halt", "used": day_loss, "limit": r["daily_loss_usd"], "unit": "USD"},
        {"label": "Drawdown halt", "used": drawdown, "limit": r["drawdown_usd"], "unit": "USD"},
    ]
    for row in rows:
        row["pct"] = round(min(row["used"] / row["limit"], 1) * 100, 1) if row["limit"] else 0.0
    return {"rows": rows, "kill_switch": policy["kill_switch"], "trading_enabled": limits["trading_enabled"],
            "unattended_enabled": policy["unattended_enabled"], "order_types": limits["orders"]["allowed_types"],
            "allow_market": limits["orders"]["allow_market_orders"], "allow_short": limits["orders"]["allow_short"],
            "allow_margin": limits["orders"]["allow_margin"], "fee_reserve_per_order_usd": r["fee_reserve_per_order_usd"],
            "max_quote_age_seconds": r["max_quote_age_seconds"], "protection": policy["protection"]}


def portfolio_snapshot(db_path, snapshot_path=SNAPSHOT):
    policy = json.loads((ROOT / "config/mvp.json").read_text())
    limits = json.loads((ROOT / "config/risk_limits.json").read_text())
    ledger = _ledger(db_path)
    result = {"status": "AVAILABLE", "mode": "READ_ONLY_SNAPSHOT_PLUS_LOCAL_LEDGER",
              "captured_at": None, "source": None, "accounts": [], "fees": None, "drill": None,
              "nav_marks": None, "broker_status": "UNAVAILABLE",
              "research": _research(), "risk": _risk(policy, limits, ledger),
              "strategy": policy["strategy"], "strategy_budget_usd": policy["strategy_budget_usd"],
              "account_alias": policy["account_alias"], "account_last4": policy["account_last4"],
              "decisions": ledger["decisions"], "ledger_orders": ledger["orders"],
              "ledger_positions": ledger["positions"],
              "reconciliation": ledger["meta"].get("reconciliation", {"verdict": "UNVERIFIED"}),
              "strategy_equity": _equity(ledger["meta"], ledger["positions"]),
              "strategy_cash": ledger["meta"].get("cash"),
              "heartbeat": None}
    db = Path(db_path)
    if db.is_file():
        conn = sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            row = conn.execute("SELECT ts FROM decisions WHERE event='HEARTBEAT' ORDER BY seq DESC LIMIT 1").fetchone()
            result["heartbeat"] = row[0] if row else None
        finally:
            conn.close()
    try:
        raw = json.loads(Path(snapshot_path).read_text())
        if raw["schema_version"] != 1:
            raise ValueError("PORTFOLIO_SNAPSHOT_INVALID")
        for account in raw["accounts"]:
            if not str(account["last4"]).isdigit() or len(str(account["last4"])) != 4:
                raise ValueError("PORTFOLIO_REDACTION_INVALID")
        result.update(captured_at=raw["captured_at"], source=raw["source"], accounts=raw["accounts"],
                      fees=raw["fees"], drill=raw["drill"], nav_marks=raw["nav_marks"],
                      broker_status="AVAILABLE", fee_api=raw.get("fee_api"))
    except (OSError, ValueError, KeyError, TypeError):
        result["broker_status"] = "UNAVAILABLE"
    return result


def orders_csv(payload):
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["account_last4", "kind", "order_id", "created_at", "symbol", "side", "qty", "filled_qty",
                     "limit", "avg_fill", "status", "fee", "fee_source"])
    for account in payload.get("accounts", []):
        for order in account["orders"]:
            writer.writerow([account["last4"], account["kind"], order["id"], order["created_at"], order["symbol"],
                             order["side"], order["qty"], order["filled_qty"], order["limit"], order["avg_fill"],
                             order["status"], order["fee"] if order["fee"] is not None else "", order["fee_source"]])
    for order in payload.get("ledger_orders", []):
        writer.writerow([payload.get("account_last4", ""), "STRATEGY_LEDGER", order["cid"], order["created_at"],
                         order["symbol"], order["side"], order["qty"], order["filled_qty"], order["price"],
                         order["avg_fill"], order["status"], order["fee"], "LEDGER"])
    return buffer.getvalue()


def decisions_csv(payload):
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["seq", "ts", "event", "code", "detail_json"])
    for decision in payload.get("decisions", []):
        writer.writerow([decision["seq"], decision["ts"], decision["event"], decision["code"],
                         json.dumps(decision["detail"], sort_keys=True)])
    return buffer.getvalue()
