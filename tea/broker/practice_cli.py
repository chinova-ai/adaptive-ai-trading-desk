"""Paper-only host transport; OAuth stays inside the official CLI."""
from __future__ import annotations

import json
import math
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ..config import Config
from ..models import ET
from ..practice import PracticeBlocked, fingerprint
from ..scout import stamp
from ..strategies.base import Bar


class PracticeBroker:
    def __init__(self, cfg=None, executable=None, verified_fees=None, verified_fees_path=None,
                 account_alias="paper_test"):
        if account_alias not in {"paper_test", "competition"}:
            raise PracticeBlocked("UNKNOWN_ACCOUNT_ALIAS")
        self.account_alias = account_alias
        self.cfg = cfg or Config.load()
        self.executable = str(executable or Path.home() / ".local/moomoo/moomoo")
        self.verified_fees = verified_fees if verified_fees is not None else {}
        self.verified_fees_path = Path(verified_fees_path) if verified_fees_path else None

    def _fees(self):
        try:
            fees = (json.loads(self.verified_fees_path.read_text())
                    if self.verified_fees_path else self.verified_fees)
            if not isinstance(fees, dict):
                raise ValueError()
            for order_id, record in fees.items():
                if not isinstance(order_id, str) or not order_id or not isinstance(record, dict):
                    raise ValueError()
                qty, price, fee = record["filled_qty"], record["avg_fill_price"], record["fee"]
                if (isinstance(qty, bool) or not isinstance(qty, int) or qty < 0
                        or any(isinstance(v, bool) or not isinstance(v, (int, float))
                               or not math.isfinite(v) or v < 0 for v in (price, fee))
                        or (qty > 0 and price <= 0)):
                    raise ValueError()
            return fees
        except (OSError, ValueError, KeyError, TypeError):
            raise PracticeBlocked("VERIFIED_FEES_INVALID") from None

    @staticmethod
    def _fee(fees, raw):
        record = fees.get(str(raw["order_id"]))
        filled = int(raw["cum_qty"])
        if record is None:
            return None if filled else 0.0
        if (record["filled_qty"] != filled
                or abs(record["avg_fill_price"] - float(raw["avg_fill_price"])) > .000001):
            return None
        return record["fee"]

    def _call(self, args):
        try:
            proc = subprocess.run([self.executable, *args, "--format", "json"],
                                  capture_output=True, text=True, timeout=25, check=False)
        except (OSError, subprocess.TimeoutExpired):
            raise PracticeBlocked("BROKER_TRANSPORT_UNCERTAIN") from None
        if proc.returncode:
            raise PracticeBlocked("BROKER_QUERY_OR_ORDER_FAILED")
        try:
            return json.loads(proc.stdout)
        except ValueError:
            raise PracticeBlocked("BROKER_RESPONSE_INVALID") from None

    def _account(self):
        account = self.cfg.accounts["accounts"][self.account_alias]
        if account.get("simulated") is not True or account.get("env") != "paper" or account.get("market_id") != 100:
            raise PracticeBlocked("PAPER_ACCOUNT_REQUIRED")
        return str(account["account_id"])

    def verify_binding(self):
        aid = self._account()
        rows = self._call(["sim", "account", "list"])["accounts"]
        matches = [a for a in rows if str(a["account_id"]) == aid]
        expected_type = 1 if self.account_alias == "paper_test" else 2
        if len(matches) != 1 or matches[0]["market_id"] != 100 or matches[0]["account_type"] != expected_type:
            raise PracticeBlocked("ORDINARY_PAPER_BINDING_NOT_VERIFIED" if self.account_alias == "paper_test"
                                  else "COMPETITION_BINDING_NOT_VERIFIED")
        return {"account_alias": self.account_alias, "account_last4": aid[-4:],
                "account_fingerprint": fingerprint(self.cfg, self.account_alias), "simulated": True, "market_id": 100}

    def snapshot(self):
        binding = self.verify_binding()
        aid = self._account()
        fees = self._fees()
        started = datetime.now(timezone.utc)
        raw_positions = self._call(["sim", "position", "-a", aid, "--market", "US"])
        if raw_positions == {}:
            positions = {}
        elif isinstance(raw_positions.get("positions"), list):
            positions = {}
            for item in raw_positions["positions"]:
                qty = float(item["qty"])
                if not qty.is_integer() or qty < 0 or item["market"] != 100:
                    raise PracticeBlocked("UNEXPECTED_POSITION_TYPE")
                if qty:
                    positions[item["symbol"]] = int(qty)
        else:
            raise PracticeBlocked("POSITION_RESPONSE_UNKNOWN")
        orders, cursor, seen = [], None, set()
        for _ in range(20):
            args = ["sim", "order", "history", "-a", aid, "--market", "US", "--page-size", "100"]
            if cursor:
                args += ["--next-key", cursor]
            response = self._call(args)
            for raw in response["data"]["orders"]:
                status = {2: "SUBMITTED", 4: "FILLED", 5: "CANCELED"}.get(raw["status"])
                if status is None:
                    raise PracticeBlocked("UNVERIFIED_BROKER_STATUS_CODE")
                qty, filled = int(raw["qty"]), int(raw["cum_qty"])
                if status == "SUBMITTED" and 0 < filled < qty:
                    status = "PARTIAL"
                cid = raw.get("text") or ""
                orders.append({"cid": cid, "broker_order_id": str(raw["order_id"]),
                               "symbol": raw["symbol"], "side": {1: "BUY", 2: "SELL"}[raw["side"]],
                               "qty": qty, "price": float(raw["price"]), "status": status,
                               "filled_qty": filled, "avg_fill_price": float(raw["avg_fill_price"]),
                               "fee": self._fee(fees, raw),
                               "created_at": stamp(datetime.fromtimestamp(int(raw["create_time"]) / 1e6, timezone.utc))})
            page = response["pagination"]
            if not page["has_more"]:
                break
            cursor = page["next_key"]
            if not cursor or cursor in seen:
                raise PracticeBlocked("ORDER_HISTORY_PAGINATION_INCOMPLETE")
            seen.add(cursor)
        else:
            raise PracticeBlocked("ORDER_HISTORY_PAGINATION_INCOMPLETE")
        funds = self._call(["sim", "account", "funds", "-a", aid])
        if float(funds["short_mv"]) != 0:
            raise PracticeBlocked("UNEXPECTED_SHORT_POSITION")
        return {**binding, "captured_at": stamp(started), "complete": True,
                "cash": float(funds["balance"]) + float(funds["hold"]),
                "free_cash": float(funds["balance"]), "total_assets": float(funds["total_asset"]),
                "positions": positions, "orders": orders}

    def quote(self, symbol="SPY"):
        response = self._call(["order-book", f"US.{symbol}"])
        books = response[0]["books"]
        valid = [b for b in books if b.get("bid_list") and b.get("ask_list")]
        if not valid:
            raise PracticeBlocked("NO_EXECUTABLE_QUOTE")
        book = max(valid, key=lambda b: b["exchange_data_time_ms"])
        return {"symbol": symbol, "bid": float(book["bid_list"][0]["price"]),
                "ask": float(book["ask_list"][0]["price"]),
                "captured_at": stamp(datetime.fromtimestamp(book["exchange_data_time_ms"] / 1000, timezone.utc)),
                "source": "exchange_order_book"}

    def security_status(self, symbol):
        rows = self._call(["quote", f"US.{symbol}"])
        if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
            raise PracticeBlocked("SEC_STATUS_UNVERIFIED")
        return {"symbol": symbol, "sec_status": rows[0].get("sec_status"),
                "suspension": rows[0].get("suspension")}

    def bars(self, symbol="SPY"):
        raw = self._call(["kline", f"US.{symbol}", "--ktype", "6", "--num", "100"])
        rows = raw.get("kline_list") if isinstance(raw, dict) else None
        if not isinstance(rows, list):
            raise PracticeBlocked("BAR_RESPONSE_UNVERIFIED")
        bars = []
        for row in rows:
            ts = row.get("time_key")
            if ts is None:
                raise PracticeBlocked("BAR_TIMESTAMP_UNVERIFIED")
            # Global API five-minute labels mark interval ends; internal bars mark starts.
            time = datetime.fromtimestamp(int(ts) / 1000, timezone.utc) - timedelta(minutes=5)
            bars.append(Bar(ts=time.isoformat(), open=float(row["open_price"]), high=float(row["high_price"]),
                            low=float(row["low_price"]), close=float(row["close_price"]), volume=float(row["volume"])))
        return bars

    def daily_bars(self, symbol="SPY", num=120):
        raw = self._call(["kline", f"US.{symbol}", "--ktype", "2", "--num", str(num)])
        rows = raw.get("kline_list") if isinstance(raw, dict) else None
        if not isinstance(rows, list):
            raise PracticeBlocked("BAR_RESPONSE_UNVERIFIED")
        out = []
        for row in rows:
            try:
                day = datetime.strptime(str(row["date"]), "%Y%m%d").replace(tzinfo=ET)
                out.append({"ts": day.isoformat(), "open": float(row["open_price"]),
                            "high": float(row["high_price"]), "low": float(row["low_price"]),
                            "close": float(row["close_price"]), "volume": float(row["volume"])})
            except (KeyError, TypeError, ValueError):
                raise PracticeBlocked("BAR_RESPONSE_UNVERIFIED") from None
        return out

    def submit(self, intent, cid, *, before_send):
        if (intent.account != self.account_alias or intent.order_type != "LIMIT"
                or intent.symbol not in self.cfg.instruments["symbols"]):
            raise PracticeBlocked("PAPER_LIMIT_ALLOWLIST_ONLY")
        if not self.cfg.trading_enabled:
            raise PracticeBlocked("TRADING_DISABLED")
        self.verify_binding()
        before_send()
        result = self._call(["sim", "order", "place", str(intent.qty), "--account", self._account(),
                             "--market", "US", "--symbol", f"US.{intent.symbol}", "--side", intent.side,
                             "--type", "limit", "--price", f"{intent.limit_price:.2f}",
                             "--session", "RTH", "--text", cid])
        data = result.get("data", result)
        if not isinstance(data, dict) or not data.get("order_id"):
            raise PracticeBlocked("SUBMISSION_ACK_UNVERIFIED")
        return {"broker_order_id": str(data["order_id"])}
