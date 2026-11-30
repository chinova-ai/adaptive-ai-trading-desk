"""Manual practice commands; no scheduler and no competition-account option."""
from __future__ import annotations

import argparse
import json
import time
from datetime import datetime, timezone
from pathlib import Path

from .broker.practice_cli import PracticeBroker
from .config import ROOT, Config
from .forward_bridge import ForwardBridge, TOOLS
from .models import ET
from .practice import (COMPETITION_DB, DEFAULT_DB, UNIVERSE_CONTINUE, PracticeBlocked, PracticeGuard,
                       monitor_snapshot)
from .scout import build_proposal, completed_daily, stamp
from .sizing import paper_fee_reserve
from .strategies.dip_recovery import dip_state


def probation_cycle(args):
    activation_path = args.activation or ROOT / "logs" / "decisions" / "0016-probation-activation-2026-11-18.json"
    activation = json.loads(activation_path.read_text())
    if (activation.get("kind") != "competition_probation_activation_not_blanket_order_approval"
            or activation.get("status") != "APPROVED" or activation.get("approved_by") != "human"):
        raise PracticeBlocked("ACTIVATION_APPROVAL_REQUIRED")
    base = Config.load()
    risk = dict(base.risk)
    risk["trading_enabled"] = True
    cfg = Config(risk=risk, instruments=base.instruments, accounts=base.accounts, runtime=base.runtime)
    policy = json.loads((args.policy or ROOT / "config" / "competition.json").read_text())
    broker = PracticeBroker(cfg=cfg, verified_fees_path=args.verified_fees, account_alias="competition")
    db = args.db if args.db != DEFAULT_DB else COMPETITION_DB
    with PracticeGuard(db, cfg=cfg, policy=policy, assume_paper_fees=args.assume_paper_fees,
                       account_alias="competition") as guard:
        def scout(symbol):
            return lambda bars, pol, now: build_proposal(bars, pol, now, symbol)
        if args.symbol:
            result = guard.cycle(broker, scout(args.symbol), symbol=args.symbol,
                                 approval_path=args.approval, execute=args.execute)
        else:
            result = guard.cycle_universe(broker, scout, approval_path=args.approval, execute=args.execute)
    print(json.dumps(result, indent=2))
    return 0 if result.get("status") not in {"UNKNOWN", "BLOCKED"} else 2


def v4_state(args):
    policy = json.loads((args.policy or ROOT / "config" / "competition_v4.json").read_text())
    rules = policy["strategy"]
    now = datetime.now(timezone.utc)
    daily = completed_daily("SPY", now)
    lookback = int(rules["dip_lookback_sessions"])
    closes = [r["close"] for r in daily]
    qualifying, detail = dip_state(closes, lookback=lookback,
                                   threshold_pct=float(rules["dip_return_pct"]),
                                   sma_period=int(rules["sma_period"]))
    state = {"status": "DIP_CONFIRMED" if qualifying else "NOT_IN_DIP_STATE", "captured_at": stamp(now),
             "last_daily_bar": daily[-1]["day"], "last_close": daily[-1]["close"],
             "baseline_day": daily[-1 - lookback]["day"], "baseline_close": daily[-1 - lookback]["close"],
             "threshold_pct": rules["dip_return_pct"], **detail}
    path = ROOT / "logs" / "session" / f"{now.astimezone(ET).date().isoformat()}-dip-state.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=2) + "\n")
    print(json.dumps({**state, "path": str(path)}, indent=2))
    return 0


def v4_tape(args):
    cfg = Config.load()
    broker = PracticeBroker(cfg=cfg, account_alias="competition")
    day = datetime.now(ET).date().isoformat()
    rows = []
    for bar in broker.bars("SPY"):
        ts = datetime.fromisoformat(bar.ts).astimezone(ET)
        if ts.date().isoformat() == day:
            rows.append({"ts": ts.isoformat(), "open": bar.open, "high": bar.high,
                         "low": bar.low, "close": bar.close, "volume": bar.volume})
    if not rows:
        raise PracticeBlocked("SESSION_TAPE_EMPTY")
    path = ROOT / "data" / "raw" / f"US_SPY_5m_{day}.jsonl"
    path.write_text("\n".join(json.dumps(r, sort_keys=True) for r in rows) + "\n")
    print(json.dumps({"status": "TAPE_CAPTURED", "rows": len(rows), "path": str(path),
                      "first": rows[0]["ts"], "last": rows[-1]["ts"]}, indent=2))
    return 0


def v4_candidate(args):
    cfg = Config.load()
    policy = json.loads((args.policy or ROOT / "config" / "competition_v4.json").read_text())
    broker = PracticeBroker(cfg=cfg, account_alias="competition")
    now = datetime.now(timezone.utc)
    try:
        proposal = build_proposal(broker.bars("SPY"), policy, now)
    except PracticeBlocked as exc:
        print(json.dumps({"status": "BLOCKED", "reason": str(exc), "at": stamp(now)}, indent=2))
        return 2
    except ValueError as exc:
        print(json.dumps({"status": "NO_SETUP", "reason": str(exc), "at": stamp(now)}, indent=2))
        return 0
    print(json.dumps({"status": "CANDIDATE", "proposal": proposal}, indent=2))
    return 0


def v4_refresh_daily(args):
    cfg = Config.load()
    broker = PracticeBroker(cfg=cfg, account_alias="competition")
    rows = broker.daily_bars("SPY", num=args.days)
    now_et = datetime.now(ET)
    today = now_et.date().isoformat()
    closed = now_et.hour * 60 + now_et.minute >= 16 * 60

    def final(r):
        day = datetime.fromisoformat(r["ts"]).date().isoformat()
        return day < today or (day == today and closed)

    def bad(r):
        return not (0 < r["low"] <= min(r["open"], r["close"])
                    and max(r["open"], r["close"]) <= r["high"] and r["volume"] >= 0)

    rows = [r for r in rows if final(r)]
    if len(rows) < 60 or len({r["ts"][:10] for r in rows}) != len(rows) or any(bad(r) for r in rows):
        raise PracticeBlocked("DAILY_HISTORY_INVALID")
    path = ROOT / "data" / "daily" / "US_SPY_1d.jsonl"
    merged = {}
    try:
        for line in path.read_text().splitlines():
            if line.strip():
                row = json.loads(line)
                merged[row["ts"][:10]] = row
    except (OSError, ValueError, KeyError):
        merged = {}
    if not closed:
        merged.pop(today, None)
    merged.update({r["ts"][:10]: r for r in rows})
    out = [merged[day] for day in sorted(merged)]
    path.write_text("\n".join(json.dumps(r) for r in out) + "\n")
    print(json.dumps({"status": "DAILY_REFRESHED", "rows": len(out), "path": str(path),
                      "last_day": out[-1]["ts"][:10], "last_close": out[-1]["close"]}, indent=2))
    return 0


def v4_auto(args):
    activation_path = args.activation or ROOT / "logs" / "decisions" / "0016-probation-activation-2026-11-18.json"
    activation = json.loads(activation_path.read_text())
    if (activation.get("kind") != "competition_probation_activation_not_blanket_order_approval"
            or activation.get("status") != "APPROVED" or activation.get("approved_by") != "human"):
        raise PracticeBlocked("ACTIVATION_APPROVAL_REQUIRED")
    if args.approval is None:
        raise PracticeBlocked("RUN_APPROVAL_REQUIRED")
    if args.qca_decision is None:
        raise PracticeBlocked("QCA_DECISION_REQUIRED")
    base = Config.load()
    risk = dict(base.risk)
    risk["trading_enabled"] = True
    cfg = Config(risk=risk, instruments=base.instruments, accounts=base.accounts, runtime=base.runtime)
    policy = json.loads((args.policy or ROOT / "config" / "competition_v4.json").read_text())
    broker = PracticeBroker(cfg=cfg, verified_fees_path=args.verified_fees, account_alias="competition")
    approved = json.loads(args.approval.read_text())
    if approved.get("allow_overnight") is not True:
        raise PracticeBlocked("OVERNIGHT_NOT_APPROVED")
    end = datetime.fromisoformat(approved["valid_until"].replace("Z", "+00:00"))
    halt = {"RECONCILIATION_REQUIRED", "RECONCILIATION_STALE", "ORDER_OUTCOME_UNRESOLVED",
            "OVERNIGHT_STATE_REQUIRES_REVIEW", "TRADING_DISABLED", "KILL_SWITCH",
            "BROKER_ORDER_REJECTED", "EXECUTION_ALREADY_RUNNING"}
    with PracticeGuard(COMPETITION_DB, cfg=cfg, policy=policy, assume_paper_fees=args.assume_paper_fees,
                       account_alias="competition", run_approval=args.approval,
                       qca_decision=args.qca_decision) as guard:
        def scout(symbol):
            return lambda bars, pol, now: build_proposal(bars, pol, now, symbol)
        cycle = 0
        while guard.clock() < end:
            local = guard.clock().astimezone(ET)
            minutes = local.hour * 60 + local.minute
            if local.weekday() >= 5 or not 9 * 60 + 30 <= minutes < 16 * 60:
                time.sleep(300)
                continue
            cycle += 1
            result = guard.cycle_universe(broker, scout, execute=True)
            print(json.dumps({"at": stamp(guard.clock()), "cycle": cycle, **result}), flush=True)
            bad = [r for r in result["results"].values() if r.get("reason") in halt]
            if bad:
                print(json.dumps({"status": "STOPPED", "reason": bad[0]["reason"]}), flush=True)
                return 2
            time.sleep(args.poll_seconds)
        print(json.dumps({"status": "RUN_WINDOW_COMPLETE"}), flush=True)
        return 0


def probation_auto(args):
    activation_path = args.activation or ROOT / "logs" / "decisions" / "0016-probation-activation-2026-11-18.json"
    activation = json.loads(activation_path.read_text())
    if (activation.get("kind") != "competition_probation_activation_not_blanket_order_approval"
            or activation.get("status") != "APPROVED" or activation.get("approved_by") != "human"):
        raise PracticeBlocked("ACTIVATION_APPROVAL_REQUIRED")
    if args.approval is None:
        raise PracticeBlocked("RUN_APPROVAL_REQUIRED")
    base = Config.load()
    risk = dict(base.risk)
    risk["trading_enabled"] = True
    cfg = Config(risk=risk, instruments=base.instruments, accounts=base.accounts, runtime=base.runtime)
    policy = json.loads((args.policy or ROOT / "config" / "competition.json").read_text())
    broker = PracticeBroker(cfg=cfg, verified_fees_path=args.verified_fees, account_alias="competition")
    db = args.db if args.db != DEFAULT_DB else COMPETITION_DB
    with PracticeGuard(db, cfg=cfg, policy=policy, assume_paper_fees=args.assume_paper_fees,
                       account_alias="competition", run_approval=args.approval) as guard:
        approved = json.loads(args.approval.read_text())
        end = datetime.fromisoformat(approved["valid_until"].replace("Z", "+00:00"))

        def scout(symbol):
            return lambda bars, pol, now: build_proposal(bars, pol, now, symbol)

        while guard.clock() < end:
            result = guard.cycle_universe(broker, scout, execute=True)
            print(json.dumps({"at": stamp(guard.clock()), **result}), flush=True)
            bad = [r for r in result["results"].values()
                   if r["status"] in {"BLOCKED", "UNKNOWN"} and r.get("reason") not in UNIVERSE_CONTINUE]
            if bad:
                print(json.dumps({"status": "STOPPED", "reason": bad[0].get("reason", "UNKNOWN")}), flush=True)
                return 2
            time.sleep(args.poll_seconds)
        print(json.dumps({"status": "RUN_WINDOW_COMPLETE"}), flush=True)
        return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="practice")
    parser.add_argument("command", choices=["preflight", "cycle", "status", "test-proposal", "submit-test", "exit",
                                            "watch-exits", "forward-tools", "forward-tool", "probation-cycle",
                                            "probation-auto", "v4-candidate", "v4-refresh-daily", "v4-state",
                                            "v4-tape", "v4-auto"])
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--approval", type=Path)
    parser.add_argument("--qca-decision", type=Path,
                        help="exported QCA Forward entry decision artifact consumed by v4-auto")
    parser.add_argument("--activation", type=Path, help="human-signed probation activation decision (probation-cycle)")
    parser.add_argument("--policy", type=Path, help="competition policy JSON (probation-cycle)")
    parser.add_argument("--symbol", help="single-symbol probation cycle; default walks the policy universe")
    parser.add_argument("--proposal", type=Path)
    parser.add_argument("--verified-fees", type=Path,
                        help="verified cumulative fills/fees by broker order ID; reloaded each snapshot")
    parser.add_argument("--assume-paper-fees", action="store_true",
                        help="use explicit conservative SPY fee estimates; not verified charges or order authority")
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--supervised", action="store_true", help="confirm human presence for watch-exits")
    parser.add_argument("--duration-seconds", type=float, default=120, help="watch-exits deadline, at most 300s")
    parser.add_argument("--poll-seconds", type=float, default=2, help="watch-exits polling interval, 0.5–5s")
    parser.add_argument("--session-id", help="expected Forward Session ID obtained through authenticated QCA access")
    parser.add_argument("--days", type=int, default=120, help="daily bars requested by v4-refresh-daily")
    parser.add_argument("--forward-session", type=Path, help="trusted, sanitized Forward Session metadata JSON")
    parser.add_argument("--forward-event", type=Path, help="trusted Forward custom-tool event JSON")
    args = parser.parse_args(argv)
    if args.command == "forward-tools":
        print(json.dumps(TOOLS, indent=2))
        return 0
    if args.command == "status":
        print(json.dumps(monitor_snapshot(args.db), indent=2))
        return 0
    if args.command in {"probation-cycle", "probation-auto", "v4-candidate", "v4-refresh-daily", "v4-state",
                        "v4-tape", "v4-auto"}:
        try:
            return {"probation-cycle": probation_cycle, "v4-candidate": v4_candidate,
                    "v4-refresh-daily": v4_refresh_daily, "v4-state": v4_state, "v4-tape": v4_tape,
                    "v4-auto": v4_auto}.get(args.command, probation_auto)(args)
        except PracticeBlocked as exc:
            print(json.dumps({"status": "BLOCKED", "reason": str(exc)}))
            return 2
        except (OSError, ValueError, KeyError, TypeError):
            print(json.dumps({"status": "BLOCKED", "reason": "INVALID_INPUT_OR_BROKER_RESPONSE"}))
            return 2
    try:
        broker = PracticeBroker(verified_fees_path=args.verified_fees)
        with PracticeGuard(args.db, assume_paper_fees=args.assume_paper_fees) as guard:
            if args.command == "forward-tool":
                if not args.session_id or not args.forward_session or not args.forward_event:
                    raise PracticeBlocked("FORWARD_CONTEXT_REQUIRED")
                bridge = ForwardBridge(guard, broker, session_id=args.session_id,
                                       execute=args.execute, approval_path=args.approval)
                result = bridge.handle(json.loads(args.forward_session.read_text()),
                                       json.loads(args.forward_event.read_text()))
                print(json.dumps(result, indent=2))
                return 2 if result["events"][0]["is_error"] else 0
            if args.command == "watch-exits":
                result = guard.watch_exits(broker, approval_path=args.approval, execute=args.execute,
                                          supervised=args.supervised, duration_seconds=args.duration_seconds,
                                          poll_seconds=args.poll_seconds)
                print(json.dumps(result, indent=2))
                return 0 if result["status"] in {"FLAT", "SHADOW_EXIT"} else 2
            recon = guard.initialize(broker.snapshot())
            if args.command == "preflight":
                result = {"account_alias": "paper_test", "account_last4": guard.policy["account_last4"],
                          "strategy_budget": 100000, "reconciliation": recon,
                          "trading_enabled": guard.cfg.trading_enabled, "kill_switch": guard.policy["kill_switch"],
                          "unattended_enabled": False, "native_stop_verified": False,
                          "fee_note": ("Conservative paper fee estimates enabled; not verified charges."
                                       if args.assume_paper_fees else
                                       "Unknown fees halt reconciliation unless --assume-paper-fees is selected.")}
            elif args.command == "test-proposal":
                quote = broker.quote()
                guard._quote(quote)
                entry = round(quote["ask"], 2)
                result = {"proposal_id": "manual-initial-rehearsal", "symbol": "SPY", "strategy": "orb",
                          "purpose": "execution_rehearsal_not_strategy_performance",
                          "generated_at_utc": stamp(datetime.now(timezone.utc)),
                          "bar_ts": quote["captured_at"], "entry": entry,
                          "stop": round(entry * .998, 2), "target": round(entry * 1.004, 2),
                          "opening_high": 0, "qty": 1, "approval_status": "NOT_APPROVED",
                          "exit_plan": "Supervised stop/target or time exit after60s; LIMIT fill not guaranteed."}
                if args.assume_paper_fees:
                    result["fee_assumption"] = {
                        "source": "ESTIMATED_NOT_VERIFIED",
                        "per_order_usd": max(guard.policy["risk"]["fee_reserve_per_order_usd"],
                                             paper_fee_reserve(1, result["target"]))}
                guard.event("PROPOSAL", "INITIAL_TEST_REQUIRES_APPROVAL", proposal=result)
            elif args.command == "cycle":
                result = guard.cycle(broker, build_proposal, approval_path=args.approval, execute=args.execute)
            elif args.command in {"submit-test", "exit"}:
                if not args.execute:
                    raise PracticeBlocked("EXPLICIT_EXECUTE_FLAG_REQUIRED")
                if args.command == "submit-test":
                    if args.proposal is None:
                        raise PracticeBlocked("TEST_PROPOSAL_REQUIRED")
                    proposal = json.loads(args.proposal.read_text())
                    result = guard.submit(broker, proposal, broker.quote(), approval_path=args.approval, qty=1)
                else:
                    result = guard.submit(broker, {"symbol": "SPY", "strategy": "orb"}, broker.quote(),
                                          approval_path=args.approval, side="SELL")
            print(json.dumps(result, indent=2))
            return 0 if result.get("status") not in {"UNKNOWN", "BLOCKED"} else 2
    except PracticeBlocked as exc:
        print(json.dumps({"status": "BLOCKED", "reason": str(exc)}))
        return 2
    except (OSError, ValueError, KeyError, TypeError):
        print(json.dumps({"status": "BLOCKED", "reason": "INVALID_INPUT_OR_BROKER_RESPONSE"}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
