"""Account and instrument guards. These run before any risk math.

A rejected order here is a hard stop: no retry, no adjustment, log and escalate.
"""
from __future__ import annotations

from dataclasses import dataclass

from .config import Config, redact_account_id
from .models import OrderIntent


class GuardError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


@dataclass(frozen=True)
class ResolvedAccount:
    key: str
    account_id: str
    simulated: bool
    env: str
    role: str

    def describe(self) -> str:
        return f"{self.key} env={self.env} simulated={self.simulated} id={redact_account_id(self.account_id)}"


class AccountGuard:
    """Resolves an account alias to a verified account and enforces paper-only."""

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self._allow = set(cfg.accounts.get("guard", {}).get("allow_only_ids", []))

    def resolve(self, key: str) -> ResolvedAccount:
        accounts = self.cfg.accounts.get("accounts", {})
        if key not in accounts:
            raise GuardError("UNKNOWN_ACCOUNT", f"{key!r} is not a registered account alias")
        meta = accounts[key]
        if meta.get("env") in self.cfg.accounts["guard"]["deny_env"]:
            raise GuardError("LIVE_ACCOUNT_DENIED", f"{key} resolves to an env in deny_env")
        if self.cfg.accounts["guard"]["require_simulated"] and meta.get("simulated") is not True:
            raise GuardError("NOT_SIMULATED", f"{key} is not a simulated account")
        if meta.get("role") == "forbidden":
            raise GuardError("FORBIDDEN_ACCOUNT", f"{key} is explicitly forbidden")
        account_id = meta.get("account_id")
        if not account_id:
            raise GuardError(
                "ACCOUNT_UNRESOLVED",
                f"{key} has no verified account_id yet; run the account verification step first",
            )
        if self._allow and str(account_id) not in self._allow:
            raise GuardError("ACCOUNT_NOT_ALLOWLISTED", f"{key} id is not in allow_only_ids")
        return ResolvedAccount(
            key=key, account_id=str(account_id), simulated=True,
            env=meta["env"], role=meta.get("role", ""),
        )

    def assert_tradable(self, key: str) -> ResolvedAccount:
        acct = self.resolve(key)
        if not acct.simulated:
            raise GuardError("NOT_SIMULATED", f"{key} is live")
        return acct


class InstrumentGuard:
    def __init__(self, cfg: Config):
        inst = cfg.instruments
        self.symbols = {s.upper(): m for s, m in inst["symbols"].items()}
        self.excluded = {s.upper() for s in inst.get("hard_exclusions", [])}

    def assert_allowed(self, symbol: str) -> dict:
        sym = symbol.upper()
        if sym in self.excluded:
            raise GuardError("HARD_EXCLUDED", f"{sym} is on the hard exclusion list")
        if sym not in self.symbols:
            raise GuardError("NOT_ALLOWLISTED", f"{sym} is not in the instrument allowlist")
        return self.symbols[sym]


class PreTradeGuard:
    """Fixed order: account -> instrument -> order shape -> session window."""

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.accounts = AccountGuard(cfg)
        self.instruments = InstrumentGuard(cfg)

    def check(self, intent: OrderIntent) -> tuple[ResolvedAccount, dict]:
        intent = intent.normalized()

        if not self.cfg.trading_enabled:
            raise GuardError("TRADING_DISABLED", "trading_enabled is false in config/risk_limits.json")

        acct = self.accounts.assert_tradable(intent.account)
        meta = self.instruments.assert_allowed(intent.symbol)

        if intent.order_type not in self.cfg.risk["orders"]["allowed_types"]:
            raise GuardError("ORDER_TYPE_DENIED", f"{intent.order_type} not permitted")
        if intent.side not in ("BUY", "SELL"):
            raise GuardError("BAD_SIDE", f"{intent.side!r}")
        if intent.qty <= 0:
            raise GuardError("BAD_QTY", "qty must be positive integer shares")
        if intent.limit_price <= 0:
            raise GuardError("MISSING_LIMIT_PRICE", "a positive limit price is required")

        return acct, meta

    def in_entry_window(self, minutes_et: int, trade_date=None) -> bool:
        times = self.cfg.session_times(trade_date)
        return times.entries_allowed and times.entry_start <= minutes_et <= times.entry_end

    def must_be_flat(self, minutes_et: int, trade_date=None) -> bool:
        return minutes_et >= self.cfg.session_times(trade_date).flat_by
