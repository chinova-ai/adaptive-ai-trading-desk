"""Command line entry point. Never places orders.

    python3 -m tea.cli preflight            # readiness report
    python3 -m tea.cli preflight --network  # + probe the MCP endpoint (no token)
    python3 -m tea.cli backtest --strategy orb --synthetic
    python3 -m tea.cli backtest --strategy orb --bars data/raw/SPY.jsonl
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

from .config import Config, CONFIG_DIR, ROOT, redact_account_id
from .broker.mcp_client import DEFAULT_ENDPOINT, TOKEN_ENV
from .backtest import run as run_backtest, synthetic_session
from .strategies import REGISTRY, build
from .strategies.base import Bar


def cmd_preflight(args) -> int:
    cfg = Config.load()
    print("== CONFIG ==")
    print(f"valid           : yes ({CONFIG_DIR})")
    print(f"trading_enabled : {cfg.trading_enabled}   <-- must stay false until approved")
    print(f"mode            : {cfg.risk['mode']}")
    print(f"symbols         : {len(cfg.instruments['symbols'])} allowlisted")

    print("\n== ACCOUNTS ==")
    for key, meta in cfg.accounts["accounts"].items():
        state = "resolved" if meta.get("account_id") else "UNRESOLVED (verification pending)"
        print(f"{key:<18} env={meta['env']:<5} simulated={str(meta['simulated']):<5} "
              f"id={redact_account_id(meta.get('account_id'))}  {state}")

    print("\n== RUNTIME ==")
    print(f"primary         : {cfg.runtime['primary_runtime']} "
          f"({cfg.runtime['qca_forward']['status']})")
    print(f"fallback        : {cfg.runtime['fallback_runtime']} "
          f"({cfg.runtime['desktop_local']['status']})")

    print("\n== CREDENTIALS (presence only, values never printed) ==")
    print(f"${TOKEN_ENV:<18}: {'set' if os.environ.get(TOKEN_ENV) else 'NOT SET'}")
    print(f"$QCA_PAT{'':<12}: {'set' if os.environ.get('QCA_PAT') else 'NOT SET'}")

    if args.network:
        print("\n== NETWORK PROBE (unauthenticated) ==")
        code, detail = probe(DEFAULT_ENDPOINT)
        print(f"{DEFAULT_ENDPOINT} -> HTTP {code} {detail}")

    ready = {
        "config": True,
        "accounts": all(m.get("account_id") for k, m in cfg.accounts["accounts"].items()
                        if m.get("role") != "forbidden"),
        "mcp_auth": bool(os.environ.get(TOKEN_ENV)),
        "trading_enabled": cfg.trading_enabled,
    }
    print("\n== GATE ==")
    for k, v in ready.items():
        print(f"{k:<16}: {v}")
    if not ready["mcp_auth"]:
        print("\nNext: complete the Desktop connector OAuth (docs/07 section 1).")
        print("      Desktop injects auth itself; no token needs to be copied by hand.")
    return 0


def probe(endpoint: str, timeout: float = 10.0) -> tuple[int | str, str]:
    payload = json.dumps({
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                   "clientInfo": {"name": "tea-preflight", "version": "0.1.0"}},
    }).encode()
    req = urllib.request.Request(endpoint, data=payload, method="POST", headers={
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, "reachable"
    except urllib.error.HTTPError as exc:
        www = exc.headers.get("www-authenticate", "")
        return exc.code, f"www-authenticate={www.split(',')[0]}" if www else ""
    except Exception as exc:  # noqa: BLE001 - report, never crash preflight
        return "ERR", type(exc).__name__


def cmd_backtest(args) -> int:
    cfg = Config.load()
    if args.strategy not in REGISTRY:
        print(f"unknown strategy {args.strategy!r}; choose from {sorted(REGISTRY)}", file=sys.stderr)
        return 2
    strategy = build(args.strategy)
    if args.synthetic:
        bars = synthetic_session(breakout=args.breakout)
    else:
        bars = load_bars(Path(args.bars))
    from .costs import Costs, load_costs

    costs = Costs() if args.no_costs else load_costs(args.costs).for_symbol(args.symbol)
    result = run_backtest(
        cfg, strategy, bars, symbol=args.symbol, start_equity=args.equity,
        slippage_bps=args.slippage_bps,
        half_spread_bps=costs.half_spread_bps if args.half_spread_bps is None else args.half_spread_bps,
        commission_per_order=(costs.commission_per_order_usd if args.commission is None
                              else args.commission),
    )
    print(json.dumps(result.summary(), indent=2))
    if args.verbose:
        for t in result.trades:
            print(f"{t.entry_ts} -> {t.exit_ts}  {t.qty:>4}sh  {t.entry:.4f}->{t.exit:.4f}  "
                  f"{t.pnl:>+9.2f}  {t.r_multiple:>+5.2f}R  {t.reason}")
    return 0


def cmd_mvp_replay(args) -> int:
    from dataclasses import replace
    from datetime import datetime, timedelta
    import hashlib

    from .backtest import run_mvp
    from .costs import load_costs
    from .practice import load_policy

    cfg, policy = Config.load(), load_policy()
    bars = load_bars(Path(args.bars))
    if args.timestamp_label == "end":
        bars = [replace(bar, ts=(datetime.fromisoformat(bar.ts) - timedelta(minutes=5)).isoformat())
                for bar in bars]
    costs = load_costs().for_symbol(args.symbol)
    result = run_mvp(cfg, policy, bars, symbol=args.symbol,
                     commission_per_order=args.commission, slippage_bps=args.slippage_bps,
                     half_spread_bps=costs.half_spread_bps)
    summary = result.summary()
    summary.update(model="MVP_RULE_REPLAY_SIMULATED_FILLS", broker_writes=0,
                   activation_gates_evaluated=False, input_timestamp_label=args.timestamp_label,
                   policy_sha256=hashlib.sha256(json.dumps(policy, sort_keys=True).encode()).hexdigest(),
                   cost_assumptions={"commission_per_order_usd": args.commission,
                       "slippage_bps": args.slippage_bps, "half_spread_bps": costs.half_spread_bps},
                   limitations=["No broker fill, fee, approval or cloud-execution verification",
                                "OHLC stop/target fills are hypothetical; LIMIT exits may not fill",
                                "No order-book path, partial-fill or intrabar monitoring simulation"])
    if args.verbose:
        summary["trade_details"] = [vars(trade) for trade in result.trades]
    print(json.dumps(summary, indent=2))
    return 0


def cmd_brief(args) -> int:
    from datetime import datetime

    from .models import ET
    from .runner import run_a1

    day = args.date or datetime.now(ET).strftime("%Y-%m-%d")
    out = run_a1(Config.load(), bars_path=Path(args.bars), day=day)
    print(json.dumps(out, indent=2))
    return 0


def cmd_cycle(args) -> int:
    from datetime import datetime

    from .models import ET
    from .runner import CycleInputs, HeldPosition, run_cycle

    now_et = datetime.fromisoformat(args.now_et) if args.now_et else None
    day = args.date or (now_et.strftime("%Y-%m-%d") if now_et
                        else datetime.now(ET).strftime("%Y-%m-%d"))
    raw = args.positions
    if raw.startswith("@"):
        raw = Path(raw[1:]).read_text(encoding="utf-8")
    positions = {k.upper(): HeldPosition(**v) for k, v in json.loads(raw).items()}
    inputs = CycleInputs(
        account=args.account, cash=args.cash, bars_dir=Path(args.bars_dir), date=day,
        positions=positions, equity=args.equity, orders_today=args.orders_today,
        consecutive_losses=args.consecutive_losses, quote_age_s=args.quote_age_s,
        now_et=now_et, mode=args.mode,
        approval=Path(args.approval) if args.approval else None,
        recon_path=Path(args.recon) if args.recon else None,
    )
    out = run_cycle(Config.load(), inputs)
    print(json.dumps(out, indent=2))
    return 0


def cmd_recon(args) -> int:
    from .audit import build_recon, write_recon

    snapshot = json.loads(Path(args.snapshot).read_text(encoding="utf-8"))
    date = args.date or snapshot.get("captured_at_utc") or ""
    positions = json.loads(args.expect_positions)
    recon = build_recon(snapshot, account=args.account, date=date,
                        expect_open=args.expect_open, expect_positions=positions)
    out = Path(args.out) if args.out else ROOT / "logs" / "session" / f"{date}-recon.json"
    write_recon(out, recon)
    print(json.dumps({**recon, "path": str(out)}, indent=2))
    return 0 if recon["verdict"] == "CLEAN" else 1


def cmd_drill(args) -> int:
    from datetime import datetime

    from .drill import DrillError, DrillSession
    from .models import ET

    path = Path(args.path) if getattr(args, "path", None) else None
    try:
        if args.drill_cmd == "init":
            session = DrillSession.create(
                drill_id=args.id, account=args.account, cash=args.cash,
                positions=json.loads(args.positions), path=path,
            )
            out = session.summary()
        elif args.drill_cmd == "propose":
            session = DrillSession.load(args.id, path)
            now_et = None
            if args.now_et:
                now_et = datetime.fromisoformat(args.now_et)
                if now_et.tzinfo is None:
                    now_et = now_et.replace(tzinfo=ET)
            out = session.propose(
                Config.load(), case=args.case, side=args.side, qty=args.qty,
                limit_price=args.limit, last_price=args.last,
                quote_age_s=args.quote_age_s, now_et=now_et, bar_ts=args.bar_ts,
            )
        elif args.drill_cmd == "ack":
            session = DrillSession.load(args.id, path)
            out = session.ack(client_order_id=args.cid,
                              broker_order_id=args.broker_order_id, status=args.status,
                              filled_qty=args.filled_qty, avg_fill_price=args.avg_fill)
        elif args.drill_cmd == "cancel":
            session = DrillSession.load(args.id, path)
            out = session.cancel_ack(client_order_id=args.cid,
                                     broker_order_id=args.broker_order_id)
        elif args.drill_cmd == "reconcile":
            session = DrillSession.load(args.id, path)
            problems = session.reconcile(positions=json.loads(args.positions),
                                         open_orders=json.loads(args.open_orders))
            out = {"problems": problems, "clean": not problems}
        elif args.drill_cmd == "refuse":
            session = DrillSession.load(args.id, path)
            out = session.refusal_check(args.case, Config.load())
        elif args.drill_cmd == "summary":
            out = DrillSession.load(args.id, path).summary()
        else:  # pragma: no cover - argparse enforces choices
            raise DrillError(f"unknown drill command {args.drill_cmd}")
    except DrillError as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 2
    print(json.dumps(out, indent=2))
    return 0


def load_bars(path: Path) -> list[Bar]:
    bars: list[Bar] = []
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            bars.append(Bar(ts=rec["ts"], open=float(rec["open"]), high=float(rec["high"]),
                            low=float(rec["low"]), close=float(rec["close"]),
                            volume=float(rec.get("volume", 0))))
    if not bars:
        raise SystemExit(f"no bars in {path}")
    return bars


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="tea")
    sub = p.add_subparsers(dest="cmd", required=True)

    pf = sub.add_parser("preflight", help="readiness report; never trades")
    pf.add_argument("--network", action="store_true", help="probe MCP endpoint unauthenticated")
    pf.set_defaults(func=cmd_preflight)

    bt = sub.add_parser("backtest", help="offline rule validation on a bar tape")
    bt.add_argument("--strategy", required=True, choices=sorted(REGISTRY))
    bt.add_argument("--symbol", default="SPY")
    bt.add_argument("--synthetic", action="store_true")
    bt.add_argument("--no-breakout", dest="breakout", action="store_false")
    bt.add_argument("--bars", default=str(ROOT / "data" / "raw" / "SPY.jsonl"))
    bt.add_argument("--equity", type=float, default=100_000.0)
    bt.add_argument("--slippage-bps", type=float, default=2.0)
    bt.add_argument("--half-spread-bps", type=float, default=None,
                    help="override the per-symbol half-spread from config/costs.json")
    bt.add_argument("--commission", type=float, default=None,
                    help="override per-order commission from config/costs.json")
    bt.add_argument("--costs", default=None, help="cost table path (default config/costs.json)")
    bt.add_argument("--no-costs", dest="no_costs", action="store_true")
    bt.add_argument("--verbose", action="store_true")
    bt.set_defaults(func=cmd_backtest)

    mvp = sub.add_parser("mvp-replay", help="offline MVP rules with hypothetical fills; never trades")
    mvp.add_argument("--bars", required=True, help="complete-session five-minute JSONL tape")
    mvp.add_argument("--symbol", default="SPY")
    mvp.add_argument("--timestamp-label", required=True, choices=["start", "end"])
    mvp.add_argument("--commission", required=True, type=float, help="explicit fee assumption per order")
    mvp.add_argument("--slippage-bps", default=2.0, type=float)
    mvp.add_argument("--verbose", action="store_true")
    mvp.set_defaults(func=cmd_mvp_replay)

    br = sub.add_parser("brief", help="A1: classify the session and write the brief")
    br.add_argument("--bars", required=True, help="JSONL tape including prior sessions and today")
    br.add_argument("--date", default=None, help="session date YYYY-MM-DD (default: today ET)")
    br.set_defaults(func=cmd_brief)

    cy = sub.add_parser("cycle", help="A2: one entry/exit/flatten cycle (shadow by default)")
    cy.add_argument("--account", default="competition")
    cy.add_argument("--cash", type=float, required=True)
    cy.add_argument("--equity", type=float, default=None)
    cy.add_argument("--positions", default="{}", help='JSON or @file: {"SPY":{"qty":1,"entry":1,"stop":0.9,"target":1.2}}')
    cy.add_argument("--bars-dir", default=str(ROOT / "data" / "live"))
    cy.add_argument("--date", default=None)
    cy.add_argument("--now-et", default=None, help="ISO datetime to replay a specific moment")
    cy.add_argument("--quote-age-s", type=float, default=0.0)
    cy.add_argument("--orders-today", type=int, default=0)
    cy.add_argument("--consecutive-losses", type=int, default=0)
    cy.add_argument("--mode", choices=["shadow", "execute"], default="shadow")
    cy.add_argument("--approval", default=None, help="approval record in logs/decisions (execute only)")
    cy.add_argument("--recon", default=None, help="A3 recon artifact; non-empty problems block entries")
    cy.set_defaults(func=cmd_cycle)

    rc = sub.add_parser("recon", help="A3: reconcile a broker snapshot against expected orders/positions")
    rc.add_argument("--snapshot", required=True, help="read-only sim_trade snapshot JSON")
    rc.add_argument("--account", default="competition")
    rc.add_argument("--date", default=None)
    rc.add_argument("--expect-open", action="append", default=[], metavar="CID",
                    help="client_order_id expected to be resting (repeatable)")
    rc.add_argument("--expect-positions", default="{}", help='JSON {"SPY": 10}')
    rc.add_argument("--out", default=None)
    rc.set_defaults(func=cmd_recon)

    dr = sub.add_parser("drill", help="approved paper lifecycle drill; produces MCP payloads, never calls the broker")
    dsub = dr.add_subparsers(dest="drill_cmd", required=True)
    dr.set_defaults(func=cmd_drill)

    di = dsub.add_parser("init")
    di.add_argument("--id", required=True)
    di.add_argument("--account", default="paper_test")
    di.add_argument("--cash", type=float, default=100_000.0)
    di.add_argument("--positions", default="{}")
    di.add_argument("--path", default=None)

    dp = dsub.add_parser("propose")
    dp.add_argument("--id", required=True)
    dp.add_argument("--case", required=True)
    dp.add_argument("--side", default="BUY", choices=["BUY", "SELL"])
    dp.add_argument("--qty", type=int, default=1)
    dp.add_argument("--limit", type=float, required=True)
    dp.add_argument("--last", type=float, required=True)
    dp.add_argument("--quote-age-s", type=float, default=5.0)
    dp.add_argument("--now-et", default=None)
    dp.add_argument("--bar-ts", default=None)
    dp.add_argument("--path", default=None)

    da = dsub.add_parser("ack")
    da.add_argument("--id", required=True)
    da.add_argument("--cid", required=True)
    da.add_argument("--broker-order-id", default=None)
    da.add_argument("--status", required=True)
    da.add_argument("--filled-qty", type=int, default=0)
    da.add_argument("--avg-fill", type=float, default=0.0)
    da.add_argument("--path", default=None)

    dc = dsub.add_parser("cancel")
    dc.add_argument("--id", required=True)
    dc.add_argument("--cid", required=True)
    dc.add_argument("--broker-order-id", default=None)
    dc.add_argument("--path", default=None)

    drc = dsub.add_parser("reconcile")
    drc.add_argument("--id", required=True)
    drc.add_argument("--positions", default="{}")
    drc.add_argument("--open-orders", default="{}")
    drc.add_argument("--path", default=None)

    df = dsub.add_parser("refuse")
    df.add_argument("--id", required=True)
    df.add_argument("--case", required=True, choices=["L9", "L10"])
    df.add_argument("--path", default=None)

    ds = dsub.add_parser("summary")
    ds.add_argument("--id", required=True)
    ds.add_argument("--path", default=None)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
