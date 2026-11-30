"""Deterministic evidence for the Scout's practice strategies."""
from __future__ import annotations

import hashlib
import json
import math
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .config import parse_hhmm
from .models import ET
from .strategies.base import Bar, EvalContext
from .strategies.dip_recovery import dip_state, floor_stop, sma
from .strategies.orb import OpeningRangeBreakout

DAILY_DIR = Path(__file__).resolve().parents[1] / "data" / "daily"


def stamp(now: datetime) -> str:
    return now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def completed_session(bars: list[Bar], now: datetime) -> list[Bar]:
    if now.tzinfo is None:
        raise ValueError("TIMEZONE_REQUIRED")
    local = now.astimezone(ET)
    session = []
    previous = None
    for bar in bars:
        ts = datetime.fromisoformat(bar.ts)
        if ts.tzinfo is None or (previous is not None and ts <= previous):
            raise ValueError("BARS_NOT_MONOTONIC")
        previous = ts
        values = (bar.open, bar.high, bar.low, bar.close, bar.volume)
        if not all(math.isfinite(x) for x in values) or min(values[:4]) <= 0 or bar.volume < 0:
            raise ValueError("BAD_BAR")
        if not bar.low <= min(bar.open, bar.close) <= max(bar.open, bar.close) <= bar.high:
            raise ValueError("BAD_OHLC")
        et = ts.astimezone(ET)
        if et.date() == local.date() and "09:30" <= et.strftime("%H:%M") < "16:00":
            if ts + timedelta(minutes=5) <= now:
                session.append(replace(bar, ts=et.isoformat()))
    if len(session) < 4:
        raise ValueError("OPENING_RANGE_INCOMPLETE")
    start = local.replace(hour=9, minute=30, second=0, microsecond=0)
    for i, bar in enumerate(session):
        if datetime.fromisoformat(bar.ts) != start + timedelta(minutes=5 * i):
            raise ValueError("BAR_GAP")
    last_end = datetime.fromisoformat(session[-1].ts) + timedelta(minutes=5)
    if not 0 <= (now - last_end).total_seconds() <= 300:
        raise ValueError("STALE_BARS")
    return session


def build_proposal(bars: list[Bar], policy: dict, now: datetime, symbol: str = "SPY") -> dict:
    if policy.get("strategy", {}).get("name", "").startswith("dip_recovery"):
        return build_dip_proposal(bars, policy, now, symbol)
    return _build_orb_proposal(bars, policy, now, symbol)


def completed_daily(symbol: str, now: datetime) -> list[dict]:
    """Completed daily sessions only; a bar dated today counts after the 16:00 close."""
    if now.tzinfo is None:
        raise ValueError("TIMEZONE_REQUIRED")
    try:
        rows = [json.loads(line) for line in
                (DAILY_DIR / f"US_{symbol}_1d.jsonl").read_text().splitlines() if line.strip()]
    except OSError:
        raise ValueError("DAILY_HISTORY_MISSING") from None
    today = now.astimezone(ET).date()
    out, previous = [], None
    for row in rows:
        try:
            values = (row["open"], row["high"], row["low"], row["close"], row["volume"])
            ts = datetime.fromisoformat(row["ts"])
        except (KeyError, TypeError, ValueError):
            raise ValueError("DAILY_BAR_MALFORMED") from None
        if ts.tzinfo is None:
            raise ValueError("DAILY_BAR_MALFORMED")
        day = ts.astimezone(ET).date()
        if (not all(math.isfinite(v) for v in values) or min(values[:4]) <= 0
                or values[4] < 0 or not row["low"] <= min(row["open"], row["close"]) <= max(row["open"], row["close"]) <= row["high"]):
            raise ValueError("DAILY_BAR_MALFORMED")
        if previous is not None and day <= previous:
            raise ValueError("DAILY_BARS_NOT_MONOTONIC")
        previous = day
        if day < today or (day == today and now.astimezone(ET).hour >= 16):
            out.append({**row, "day": day.isoformat()})
    if not out:
        raise ValueError("DAILY_HISTORY_INCOMPLETE")
    last = datetime.fromisoformat(out[-1]["ts"]).astimezone(ET).date()
    if (today - last).days > 5:
        raise ValueError("STALE_DAILY_BARS")
    return out


def build_dip_proposal(bars: list[Bar], policy: dict, now: datetime, symbol: str = "SPY") -> dict:
    if now.tzinfo is None:
        raise ValueError("TIMEZONE_REQUIRED")
    rules = policy["strategy"]
    if symbol not in rules["symbols"]:
        raise ValueError("SYMBOL_NOT_ELIGIBLE")
    local = now.astimezone(ET)
    if local.weekday() >= 5 or not rules["entry_start_et"] <= local.strftime("%H:%M") <= rules["entry_end_et"]:
        raise ValueError("OUTSIDE_STRATEGY_WINDOW")
    daily = completed_daily(symbol, now)
    closes = [row["close"] for row in daily]
    qualifying, state = dip_state(closes, lookback=int(rules["dip_lookback_sessions"]),
                                  threshold_pct=float(rules["dip_return_pct"]),
                                  sma_period=int(rules["sma_period"]))
    if not qualifying:
        raise ValueError("NOT_IN_DIP_STATE")
    session = completed_session(bars, now)
    last = session[-1]
    entry = round(last.close, 2)
    target = round(sma(closes, int(rules["target_sma_period"])), 2)
    stop = floor_stop(entry, float(rules["stop_pct"]))
    if not 0 < stop < entry < target:
        raise ValueError("TARGET_BELOW_ENTRY")
    evidence = {
        **state, "sessions": len(daily), "last_daily_bar": daily[-1]["day"],
        "last_daily_close": daily[-1]["close"], "target_sma": target,
        "stop_pct": float(rules["stop_pct"]), "entry_bar_ts": last.ts,
        "entry_bar_close": last.close,
        "source_bars_sha256": hashlib.sha256(json.dumps(
            [vars(b) for b in session], sort_keys=True).encode()).hexdigest(),
        "daily_source_sha256": hashlib.sha256(json.dumps(
            [{k: row[k] for k in ("ts", "open", "high", "low", "close", "volume")}
             for row in daily[-60:]], sort_keys=True).encode()).hexdigest(),
    }
    key = f"dip|{symbol}|{daily[-1]['day']}|{local.date().isoformat()}"
    return {
        "proposal_id": hashlib.sha256(key.encode()).hexdigest()[:24],
        "strategy": "dip_hold", "symbol": symbol, "generated_at_utc": stamp(now),
        "bar_ts": last.ts, "entry": entry, "stop": stop, "target": target,
        "opening_high": 0.0, "evidence": evidence,
        "invalidation": "Stop is 5% below entry; invalidation of the dip thesis is a daily close below SMA50 with the 20-session return still at or below the dip threshold.",
        "exit_rules": ["stop at 5% below entry", "target at the 20-session daily SMA",
                       f"exit after {int(rules['max_hold_sessions'])} held sessions",
                       "flatten before the scheduled early close (2026-11-27 11:30 ET)",
                       "kill switch, daily loss or drawdown halt"],
    }


def _build_orb_proposal(bars: list[Bar], policy: dict, now: datetime, symbol: str = "SPY") -> dict:
    if now.tzinfo is None:
        raise ValueError("TIMEZONE_REQUIRED")
    rules = policy["strategy"]
    if symbol not in rules["symbols"]:
        raise ValueError("SYMBOL_NOT_ELIGIBLE")
    local = now.astimezone(ET)
    if local.weekday() >= 5 or not rules["entry_start_et"] <= local.strftime("%H:%M") <= rules["entry_end_et"]:
        raise ValueError("OUTSIDE_STRATEGY_WINDOW")
    session = completed_session(bars, now)
    strategy = OpeningRangeBreakout(**{k: rules[k] for k in (
        "opening_bars", "breakout_buffer_bps", "volume_mult", "stop_fraction_of_range", "r_multiple")})
    signal = strategy.evaluate(session, EvalContext(
        no_entry_after_minutes=parse_hhmm(rules["entry_end_et"]) + 1))
    if signal.action != "ENTER_LONG":
        raise ValueError(signal.reason)
    last = session[-1]
    opening = session[:int(rules["opening_bars"])]
    evidence = {
        "bar_count": len(session), "opening_high": max(b.high for b in opening),
        "opening_low": min(b.low for b in opening),
        "opening_mean_volume": sum(b.volume for b in opening) / len(opening),
        "signal_volume": last.volume, "signal_close": last.close,
        "source_bars_sha256": hashlib.sha256(json.dumps(
            [vars(b) for b in session], sort_keys=True).encode()).hexdigest(),
    }
    key = f"orb|{symbol}|{last.ts}"
    exits = ["stop", "target", "trailing_stop", "failed_breakout"]
    if not rules.get("hold_overnight"):
        exits.append(f"{rules['flat_by_et']} ET flatten")
    return {
        "proposal_id": hashlib.sha256(key.encode()).hexdigest()[:24],
        "strategy": "orb", "symbol": symbol, "generated_at_utc": stamp(now),
        "bar_ts": last.ts, "entry": round(last.close, 2), "stop": signal.stop,
        "target": signal.target, "opening_high": evidence["opening_high"],
        "evidence": evidence,
        "invalidation": "Completed close below opening high or price reaches stop.",
        "exit_rules": exits,
    }
