"""Config loading + validation. JSON only, no third-party deps."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"

_HHMM = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

EARLY_CLOSE_ENTRY_BUFFER_MIN = 30
EARLY_CLOSE_FLATTEN_BUFFER_MIN = 10


class ConfigError(ValueError):
    pass


def parse_hhmm(value: str) -> int:
    m = _HHMM.match(str(value))
    if not m:
        raise ConfigError(f"invalid HH:MM time: {value!r}")
    return int(m.group(1)) * 60 + int(m.group(2))


@dataclass(frozen=True)
class SessionTimes:
    entry_start: int
    entry_end: int
    flat_by: int
    early_close: bool = False
    entries_allowed: bool = True


def redact_account_id(account_id: str | None) -> str:
    if not account_id:
        return "<unresolved>"
    tail = str(account_id)[-4:]
    return f"***{tail}"


@dataclass(frozen=True)
class Config:
    risk: dict
    instruments: dict
    accounts: dict
    runtime: dict

    @classmethod
    def load(cls, base: Path | str = CONFIG_DIR) -> "Config":
        base = Path(base)
        accounts_path = base / "accounts.json"
        if not accounts_path.exists():
            # Real account ids stay out of git; a clean clone falls back to the
            # redacted placeholders, which no broker will resolve.
            accounts_path = base / "accounts.example.json"
        cfg = cls(
            risk=_read(base / "risk_limits.json"),
            instruments=_read(base / "instruments.json"),
            accounts=_read(accounts_path),
            runtime=_read(base / "runtime.json"),
        )
        cfg.validate()
        return cfg

    def validate(self) -> None:
        r = self.risk
        if r.get("version") != 1:
            raise ConfigError("risk_limits.json version must be 1")
        if not isinstance(r.get("trading_enabled"), bool):
            raise ConfigError("risk_limits.trading_enabled must be a bool")

        orders = r.get("orders", {})
        if orders.get("allow_market_orders") is not False:
            raise ConfigError("market orders must be disabled")
        if set(orders.get("allowed_types", [])) - {"LIMIT"}:
            raise ConfigError("only LIMIT orders are permitted")
        if orders.get("allow_short") or orders.get("allow_margin"):
            raise ConfigError("shorting and margin must be disabled for this build")

        cap = r.get("capital", {})
        rpt = float(cap.get("risk_per_trade_pct", 0))
        if not 0 < rpt <= 2.0:
            raise ConfigError("risk_per_trade_pct must be in (0, 2]")
        exp = r.get("exposure", {})
        if rpt > float(exp.get("max_position_pct", 0)):
            raise ConfigError("risk_per_trade_pct cannot exceed max_position_pct")
        for key in ("max_position_pct", "max_gross_exposure_pct", "max_net_exposure_pct"):
            if float(exp.get(key, 0)) <= 0:
                raise ConfigError(f"exposure.{key} must be > 0")

        sess = r.get("session", {})
        start, end = sess.get("entry_window", [None, None])
        parse_hhmm(start)
        parse_hhmm(end)
        if parse_hhmm(start) >= parse_hhmm(end):
            raise ConfigError("entry_window start must precede end")
        if parse_hhmm(sess.get("flat_all_by", "15:55")) <= parse_hhmm(end):
            raise ConfigError("flat_all_by must be after the entry window end")
        if int(sess.get("max_entries_per_symbol_per_day", 0)) < 1:
            raise ConfigError("max_entries_per_symbol_per_day must be >= 1")

        early = sess.get("early_closes", {})
        if not isinstance(early, dict):
            raise ConfigError("session.early_closes must be an object of date -> HH:MM")
        for day, close in early.items():
            if not _ISO_DATE.match(str(day)):
                raise ConfigError(f"early_closes key {day!r} must be YYYY-MM-DD")
            close_min = parse_hhmm(close)
            entry_end = min(parse_hhmm(end), close_min - EARLY_CLOSE_ENTRY_BUFFER_MIN)
            flat_by = min(parse_hhmm(sess.get("flat_all_by", "15:55")),
                          close_min - EARLY_CLOSE_FLATTEN_BUFFER_MIN)
            if entry_end <= parse_hhmm(start):
                raise ConfigError(f"early close {day} leaves no entry window")
            if flat_by <= entry_end:
                raise ConfigError(f"early close {day}: flat_all_by must be after the entry cutoff")
            if flat_by >= close_min:
                raise ConfigError(f"early close {day}: flat_all_by must be before the close")

        blocked = sess.get("no_new_entries_on", [])
        if not isinstance(blocked, list) or any(not _ISO_DATE.match(str(d)) for d in blocked):
            raise ConfigError("session.no_new_entries_on must be a list of YYYY-MM-DD dates")

        losses = r.get("losses", {})
        if not 0 < float(losses.get("max_daily_loss_pct", 0)) <= 5:
            raise ConfigError("max_daily_loss_pct must be in (0, 5]")
        if float(losses.get("max_drawdown_pct", 0)) < float(losses.get("max_daily_loss_pct", 0)):
            raise ConfigError("max_drawdown_pct must be >= max_daily_loss_pct")

        inst = self.instruments
        excluded = {e.upper() for e in inst.get("hard_exclusions", [])}
        if not inst.get("symbols"):
            raise ConfigError("instrument allowlist is empty")
        for sym, meta in inst["symbols"].items():
            if sym != sym.upper():
                raise ConfigError(f"symbol {sym!r} must be uppercase")
            if sym in excluded:
                raise ConfigError(f"{sym} is hard-excluded but present in allowlist")
            if int(meta.get("tier", 0)) not in (1, 2, 3):
                raise ConfigError(f"{sym}: tier must be 1, 2 or 3")
            if float(meta.get("max_notional_usd", 0)) <= 0:
                raise ConfigError(f"{sym}: max_notional_usd must be > 0")

        acc = self.accounts
        if acc.get("guard", {}).get("require_simulated") is not True:
            raise ConfigError("account guard must require simulated accounts")
        if "live" not in acc.get("guard", {}).get("deny_env", []):
            raise ConfigError("account guard must deny env=live")
        for key, meta in acc.get("accounts", {}).items():
            if not isinstance(meta.get("simulated"), bool):
                raise ConfigError(f"accounts.{key}.simulated must be a bool")
            if meta.get("env") not in ("paper", "live"):
                raise ConfigError(f"accounts.{key}.env must be paper|live")

    # convenience
    @property
    def trading_enabled(self) -> bool:
        return bool(self.risk.get("trading_enabled"))

    @property
    def entry_window(self) -> tuple[int, int]:
        a, b = self.risk["session"]["entry_window"]
        return parse_hhmm(a), parse_hhmm(b)

    def session_times(self, trade_date: date | str | None = None) -> SessionTimes:
        sess = self.risk["session"]
        start = parse_hhmm(sess["entry_window"][0])
        end = parse_hhmm(sess["entry_window"][1])
        flat = parse_hhmm(sess["flat_all_by"])
        day = _iso_date(trade_date) if trade_date else None
        close = sess.get("early_closes", {}).get(day) if day else None
        entries_allowed = day not in set(sess.get("no_new_entries_on", []))
        if not close:
            return SessionTimes(start, end, flat, entries_allowed=entries_allowed)
        close_min = parse_hhmm(close)
        return SessionTimes(
            entry_start=start,
            entry_end=min(end, close_min - EARLY_CLOSE_ENTRY_BUFFER_MIN),
            flat_by=min(flat, close_min - EARLY_CLOSE_FLATTEN_BUFFER_MIN),
            early_close=True,
            entries_allowed=entries_allowed,
        )


def _iso_date(value: date | str) -> str:
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _read(path: Path) -> dict:
    if not path.exists():
        raise ConfigError(f"missing config file: {path}")
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)
