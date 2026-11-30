"""Session runner: A1 writes the brief, A2 runs the entry/exit cycle.

Default A2 mode is `shadow`: every guard, risk and sizing step runs and the
decision is logged, but no broker payload is built and nothing is submitted.
`execute` mode additionally requires `trading_enabled: true` plus an approval
record for the day; even then this module only builds the connector payload via
`paper_gateway` — the caller submits.

Artefacts written (one writer each):
  logs/session/<date>-brief.json      A1
  logs/session/<date>-run-a1.json     A1
  logs/session/<date>-run-a2-<hhmm>.json  A2
  logs/audit/<date>.jsonl             A2
"""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .broker.paper_gateway import GatewayError, build_submit_request
from .config import Config, ROOT
from .contracts import (AgentLock, ContractError, LockHeld, check_brief, check_recon,
                        load_schema, validate, write_json_atomic)
from .execution import OrderPipeline
from .guard import GuardError
from .ledger import AuditLog, IdempotencyStore, utc_now
from .models import ET, OrderIntent, PortfolioState, Position
from .regime import active_strategies, classify, opening_range
from .risk import RiskEngine
from .sizing import position_size
from .strategies import build
from .strategies.base import Bar, EvalContext

SESSION_DIR = ROOT / "logs" / "session"
AUDIT_DIR = ROOT / "logs" / "audit"
LOCK_PATH = ROOT / "logs" / "locks" / "a2.lock"
OPENING_BARS = 3
BRIEF_MAX_AGE_MIN = 10
FLATTEN_LEAD_MIN = 5
MARKETABLE_OFFSET = 0.001


def utc_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_bars(path: Path | str) -> list[Bar]:
    bars: list[Bar] = []
    with Path(path).open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            bars.append(Bar(ts=rec["ts"], open=float(rec["open"]), high=float(rec["high"]),
                            low=float(rec["low"]), close=float(rec["close"]),
                            volume=float(rec.get("volume", 0))))
    return bars


def bars_for_day(bars: list[Bar], day: str) -> list[Bar]:
    return [b for b in bars if b.day == day]


def prior_atr(bars: list[Bar], day: str, period: int = 14) -> float:
    """Mean daily true range over the sessions strictly before `day`."""
    by_day: dict[str, list[Bar]] = {}
    for b in bars:
        if b.day < day:
            by_day.setdefault(b.day, []).append(b)
    ranges: list[float] = []
    prev_close: float | None = None
    for d in sorted(by_day):
        day_bars = by_day[d]
        hi = max(b.high for b in day_bars)
        lo = min(b.low for b in day_bars)
        tr = hi - lo if prev_close is None else max(hi - lo, abs(hi - prev_close), abs(lo - prev_close))
        ranges.append(tr)
        prev_close = day_bars[-1].close
    window = ranges[-period:]
    return sum(window) / len(window) if window else 0.0


def build_brief(cfg: Config, bars: list[Bar], day: str, *,
                runtime: str = "desktop-local", notes: str = "") -> dict:
    day_bars = bars_for_day(bars, day)
    if len(day_bars) < OPENING_BARS:
        raise ContractError("$.opening_range", f"{day} has {len(day_bars)} bars, need {OPENING_BARS}")
    hi, lo = opening_range(day_bars, OPENING_BARS)
    atr = prior_atr(bars, day)
    regime = classify(hi - lo, atr)
    active = list(active_strategies(regime))
    ratio = (hi - lo) / atr if atr > 0 else 0.0
    return {
        "schema_version": 1,
        "date": day,
        "generated_at_utc": utc_stamp(),
        "runtime": runtime,
        "regime": regime,
        "ratio": ratio,
        "atr14": atr,
        "opening_range": {"high": hi, "low": lo},
        "active": active,
        "universe": sorted(s.upper() for s in cfg.instruments["symbols"]),
        "quote_age_max_s": float(cfg.risk["losses"]["halt_on_data_stale_seconds"]),
        "notes": notes,
        "verdict": "READY" if active else "BLOCKED",
    }


def write_run_record(agent: str, *, date: str, started: str, status: str,
                     reason_codes: list[str], counts: dict[str, int], summary: str = "",
                     runtime: str = "desktop-local",
                     directory: Path | str = SESSION_DIR) -> Path:
    record = {
        "schema_version": 1,
        "run_id": uuid.uuid4().hex[:12],
        "agent": agent,
        "runtime": runtime,
        "started_utc": started,
        "ended_utc": utc_stamp(),
        "status": status,
        "reason_codes": reason_codes,
        "counts": counts,
        "summary": summary[:1000],
    }
    validate(record, load_schema("run_record"))
    suffix = "run-a1" if agent == "scout" else f"run-a2-{started[11:16].replace(':', '')}"
    path = Path(directory) / f"{date}-{suffix}.json"
    write_json_atomic(path, record)
    return path


def run_a1(cfg: Config, *, bars_path: Path | str, day: str,
           directory: Path | str = SESSION_DIR, runtime: str = "desktop-local") -> dict:
    started = utc_stamp()
    bars = read_bars(bars_path)
    brief = build_brief(cfg, bars, day, runtime=runtime,
                        notes=f"source={Path(bars_path).name}")
    check_brief(brief, now_utc=datetime.now(timezone.utc), expected_date=day)
    out = Path(directory) / f"{day}-brief.json"
    write_json_atomic(out, brief)
    run = write_run_record("scout", date=day, started=started, status="OK",
                           reason_codes=[f"REGIME_{brief['regime']}"],
                           counts={"bars": len(bars), "opening_bars": OPENING_BARS},
                           summary=f"{brief['regime']} ratio={brief['ratio']:.3f} active={brief['active']}",
                           directory=directory, runtime=runtime)
    return {"brief": str(out), "run_record": str(run), "regime": brief["regime"],
            "ratio": round(brief["ratio"], 4), "active": brief["active"],
            "verdict": brief["verdict"]}


# ---------------------------------------------------------------- A2 cycle

@dataclass
class HeldPosition:
    qty: int
    entry: float
    stop: float
    target: float
    entry_bar_ts: str = ""


@dataclass
class CycleInputs:
    account: str
    cash: float
    bars_dir: Path
    date: str
    positions: dict[str, HeldPosition] = field(default_factory=dict)
    equity: float | None = None
    day_start_equity: float | None = None
    peak_equity: float | None = None
    orders_today: int = 0
    consecutive_losses: int = 0
    quote_age_s: float = 0.0
    now_et: datetime | None = None
    mode: str = "shadow"          # shadow | execute
    approval: Path | None = None
    recon_path: Path | None = None
    lock_path: Path | None = None
    session_dir: Path | None = None
    max_new_positions: int = 2   # docs/05 §5: at most 2 concurrent during first sessions


def _load_brief(path: Path) -> dict:
    obj = json.loads(Path(path).read_text(encoding="utf-8"))
    return obj


def _recon_problems(recon_path: Path | None) -> list[str]:
    if recon_path is None or not Path(recon_path).exists():
        return []
    obj = json.loads(Path(recon_path).read_text(encoding="utf-8"))
    check_recon(obj)
    return list(obj.get("problems", []))


def _position_state(inputs: CycleInputs, day_bars: dict[str, list[Bar]]) -> PortfolioState:
    positions = {}
    for sym, hp in inputs.positions.items():
        last = day_bars.get(sym, [])
        px = last[-1].close if last else hp.entry
        positions[sym] = Position(sym, hp.qty, hp.entry, px)
    if inputs.equity is not None:
        equity = float(inputs.equity)
    else:
        equity = inputs.cash + sum(p.market_value for p in positions.values())
    return PortfolioState(
        equity=equity, cash=float(inputs.cash), positions=positions,
        day_start_equity=float(inputs.day_start_equity or equity),
        peak_equity=float(inputs.peak_equity or equity),
        orders_today=int(inputs.orders_today),
        consecutive_losses=int(inputs.consecutive_losses),
        quote_age_s=float(inputs.quote_age_s),
        now_et=inputs.now_et,
        entries_today_by_symbol={},
    )


def run_cycle(cfg: Config, inputs: CycleInputs, *,
              directory: Path | str | None = None) -> dict:
    directory = Path(directory or inputs.session_dir or SESSION_DIR)
    started = utc_stamp()
    now_et = inputs.now_et or datetime.now(ET)
    times = cfg.session_times(inputs.date)
    decisions: list[dict] = []
    reasons: list[str] = []
    counts = {"symbols": 0, "signals": 0, "shadow_orders": 0, "rejected": 0, "payloads": 0}

    def log(event: str, **fields) -> None:
        rec = {"event": event, "ts": utc_stamp(), **fields}
        decisions.append(rec)

    def finish(status: str, summary: str) -> dict:
        run = write_run_record("portfolio_guard", date=inputs.date, started=started,
                               status=status, reason_codes=reasons, counts=counts,
                               summary=summary, directory=directory)
        return {"status": status, "reasons": reasons, "counts": counts,
                "decisions": decisions, "run_record": str(run)}

    if not times.entries_allowed:
        reasons.append("NO_TRADE_NO_NEW_ENTRIES_DAY")
        log("NO_TRADE", code="NO_TRADE_NO_NEW_ENTRIES_DAY")
        return finish("SKIPPED", f"{inputs.date} is a no-new-entries day")
    if inputs.mode == "execute":
        if not cfg.trading_enabled:
            reasons.append("NO_TRADE_TRADING_DISABLED")
            log("NO_TRADE", code="NO_TRADE_TRADING_DISABLED")
            return finish("SKIPPED", "trading_enabled is false")
        reasons.append("NO_TRADE_USE_PORTFOLIO_GUARD")
        log("NO_TRADE", code="NO_TRADE_USE_PORTFOLIO_GUARD")
        return finish("SKIPPED", "broker execution is available only through PracticeGuard")

    problems = _recon_problems(inputs.recon_path)
    if problems:
        reasons.append("NO_TRADE_RECON_MISMATCH")
        log("NO_TRADE", code="NO_TRADE_RECON_MISMATCH", problems=problems)
        return finish("SKIPPED", "reconciliation is not clean")

    brief_path = Path(directory) / f"{inputs.date}-brief.json"
    try:
        brief = _load_brief(brief_path)
        check_brief(brief, now_utc=datetime.now(timezone.utc), expected_date=inputs.date,
                    max_age_minutes=BRIEF_MAX_AGE_MIN)
    except (OSError, ContractError) as exc:
        reasons.append("NO_TRADE_BRIEF_MISSING" if isinstance(exc, OSError)
                       else "NO_TRADE_BRIEF_STALE")
        log("NO_TRADE", code=reasons[-1], detail=str(exc))
        return finish("SKIPPED", f"brief unusable: {exc}")

    if brief["verdict"] != "READY" or not brief["active"]:
        reasons.append("NO_TRADE_REGIME_AMBIGUOUS")
        log("NO_TRADE", code="NO_TRADE_REGIME_AMBIGUOUS", regime=brief["regime"])
        return finish("SKIPPED", f"regime {brief['regime']} stands aside")

    strategy = build(brief["active"][0])
    minutes = now_et.hour * 60 + now_et.minute
    day_bars: dict[str, list[Bar]] = {}
    for sym in brief["universe"]:
        path = Path(inputs.bars_dir) / f"US_{sym}_5m.jsonl"
        try:
            day_bars[sym] = bars_for_day(read_bars(path), inputs.date)
        except OSError:
            day_bars[sym] = []
            counts["bars_missing"] = counts.get("bars_missing", 0) + 1
            log("NO_TRADE", symbol=sym, code="BARS_MISSING", path=str(path))

    state = _position_state(inputs, day_bars)
    risk = RiskEngine(cfg)

    try:
        with AgentLock(inputs.lock_path or LOCK_PATH, ttl_seconds=240):
            return _cycle_locked(cfg, inputs, brief, strategy, day_bars, state, risk,
                                 times, minutes, log, counts, reasons, finish)
    except LockHeld:
        reasons.append("NO_TRADE_LOCK_HELD")
        log("NO_TRADE", code="NO_TRADE_LOCK_HELD")
        return finish("SKIPPED", "a2 lock held by another run")


def _cycle_locked(cfg: Config, inputs: CycleInputs, brief: dict, strategy,
                  day_bars: dict[str, list[Bar]], state: PortfolioState, risk: RiskEngine,
                  times, minutes: int, log, counts, reasons, finish) -> dict:
    in_window = times.entry_start <= minutes <= times.entry_end
    flatten_now = minutes >= times.flat_by - FLATTEN_LEAD_MIN
    new_positions = 0

    for sym in brief["universe"]:
        counts["symbols"] += 1
        bars = day_bars[sym]
        if len(bars) < OPENING_BARS + 1:
            continue
        bar = bars[-1]
        held = inputs.positions.get(sym)

        if held is not None:
            ctx = EvalContext(in_position=True, entry=held.entry, stop=held.stop,
                              target=held.target, bars_held=len(bars),
                              flat_by_minutes=times.flat_by,
                              no_entry_after_minutes=times.entry_end)
            sig = strategy.evaluate(bars, ctx)
            if flatten_now or sig.action == "EXIT" or minutes >= times.flat_by:
                code = "FLATTEN" if flatten_now else sig.reason
                price = round(bar.close * (1 - MARKETABLE_OFFSET), 2)
                log("FLATTEN" if flatten_now else "EXIT_SIGNAL", symbol=sym,
                    regime=brief["regime"], strategy=strategy.name, qty=held.qty,
                    limit_price=price, codes=[code])
                _emit_sell(cfg, inputs, risk, state, sym, held.qty, price, code,
                           log, counts, reasons)
            continue

        if not in_window or minutes >= times.flat_by:
            continue
        if new_positions >= int(inputs.max_new_positions):
            continue
        ctx = EvalContext(in_position=False, flat_by_minutes=times.flat_by,
                          no_entry_after_minutes=times.entry_end)
        sig = strategy.evaluate(bars, ctx)
        if sig.action != "ENTER_LONG":
            continue
        counts["signals"] += 1
        qty, detail = position_size(cfg, state, symbol=sym, entry=bar.close, stop=sig.stop)
        if qty <= 0:
            counts["rejected"] += 1
            reasons.append(detail["why"])
            log("ORDER_REJECTED", symbol=sym, code=detail["why"], detail=detail)
            continue
        intent = OrderIntent(account=inputs.account, symbol=sym, side="BUY", qty=qty,
                             limit_price=round(bar.close, 2), strategy=strategy.name,
                             bar_ts=bar.ts, reason=sig.reason)
        if _emit_buy(cfg, inputs, risk, state, intent, sig.stop, sig.target, log,
                     counts, reasons):
            new_positions += 1
            # reserve the fill in the cycle-local state so later symbols see the
            # cash and exposure this order consumes
            state.cash -= intent.notional
            state.positions[sym] = Position(sym, qty, intent.limit_price, intent.limit_price)

    status = "OK" if counts["shadow_orders"] or counts["payloads"] else "DEGRADED"
    return finish(status, f"{brief['regime']} {strategy.name}: "
                          f"{counts['signals']} signals, {counts['shadow_orders']} shadow, "
                          f"{counts['payloads']} payloads")


def _emit_buy(cfg: Config, inputs: CycleInputs, risk: RiskEngine, state: PortfolioState,
              intent: OrderIntent, stop: float, target: float, log, counts, reasons) -> bool:
    decision = risk.pre_trade(intent, state)
    if not decision.ok:
        counts["rejected"] += 1
        reasons.extend(decision.codes)
        log("ORDER_REJECTED", symbol=intent.symbol, strategy=intent.strategy,
            codes=decision.codes, detail=decision.detail)
        return False
    if inputs.mode == "shadow":
        counts["shadow_orders"] += 1
        log("ORDER_SHADOW", symbol=intent.symbol, side="BUY", qty=intent.qty,
            limit_price=intent.limit_price, strategy=intent.strategy,
            codes=[], detail={"stop": stop, "target": target, **decision.detail})
        return True
    pipeline = OrderPipeline(cfg, idempotency=IdempotencyStore(ROOT / "logs" / "idem.json"),
                             audit=AuditLog(AUDIT_DIR))
    approved = pipeline.propose(intent, state)
    if not approved.approved:
        counts["rejected"] += 1
        reasons.extend(approved.codes)
        log("ORDER_REJECTED", symbol=intent.symbol, codes=approved.codes)
        return False
    try:
        payload = build_submit_request(cfg, approved)
    except GatewayError as exc:
        counts["rejected"] += 1
        reasons.append("PAYLOAD_BLOCKED")
        log("ORDER_REJECTED", symbol=intent.symbol, codes=["PAYLOAD_BLOCKED"], detail=str(exc))
        return False
    counts["payloads"] += 1
    log("ORDER_PAYLOAD", symbol=intent.symbol, strategy=intent.strategy,
        client_order_id=payload.client_order_id, payload=payload.public())
    return True


def _emit_sell(cfg: Config, inputs: CycleInputs, risk: RiskEngine, state: PortfolioState,
               sym: str, qty: int, price: float, code: str, log, counts, reasons) -> None:
    intent = OrderIntent(account=inputs.account, symbol=sym, side="SELL", qty=qty,
                         limit_price=price, strategy="exit", reason=code)
    allowed = risk.exit_allowed(state)
    if not allowed.ok:
        counts["rejected"] += 1
        reasons.extend(allowed.codes)
        log("ORDER_REJECTED", symbol=sym, codes=allowed.codes, detail="exit blocked")
        return
    if inputs.mode == "shadow":
        counts["shadow_orders"] += 1
        log("ORDER_SHADOW", symbol=sym, side="SELL", qty=qty, limit_price=price,
            strategy="exit", codes=[code])
        return
    pipeline = OrderPipeline(cfg, idempotency=IdempotencyStore(ROOT / "logs" / "idem.json"),
                             audit=AuditLog(AUDIT_DIR))
    approved = pipeline.propose(intent, state)
    if not approved.approved:
        counts["rejected"] += 1
        reasons.extend(approved.codes)
        log("ORDER_REJECTED", symbol=sym, codes=approved.codes)
        return
    payload = build_submit_request(cfg, approved)
    counts["payloads"] += 1
    log("ORDER_PAYLOAD", symbol=sym, strategy="exit", client_order_id=payload.client_order_id,
        payload=payload.public())
