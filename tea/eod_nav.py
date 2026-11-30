"""Per-session closing NLV recorder and daily-return Sharpe (judge metric).

The judge scores risk-adjusted return as the Sharpe ratio of daily end-of-day
portfolio returns: each session's closing Net Liquidation Value against the
previous session's close, baseline USD 100,000.

This module never contacts a broker. The caller supplies the verified values it
read from the paper account (sim_trade_cash_info / sim_trade_position_list) and
their provenance; the record is append-only and one per session.

  python3 -m tea.eod_nav record --date 2026-11-19 --nlv 99861.99 --cash 82207.09 \
      --market-value 17661.78 --source "sim_trade_cash_info @2026-11-19T21:01:12Z"
  python3 -m tea.eod_nav report
"""
from __future__ import annotations

import argparse
import json
import statistics
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOG = ROOT / "logs" / "session" / "eod-nlv.jsonl"
BASELINE = 100_000.0
SESSIONS = ("2026-11-17", "2026-11-18", "2026-11-19", "2026-11-20",
            "2026-11-23", "2026-11-24", "2026-11-25", "2026-11-27")
ACCOUNT_LAST4 = "9977"


def load() -> list[dict]:
    if not LOG.exists():
        return []
    rows = [json.loads(l) for l in LOG.read_text().splitlines() if l.strip()]
    return sorted(rows, key=lambda r: r["session_date"])


def record(row: dict) -> None:
    rows = [r for r in load() if r["session_date"] != row["session_date"]]
    rows.append(row)
    rows.sort(key=lambda r: r["session_date"])
    LOG.parent.mkdir(parents=True, exist_ok=True)
    LOG.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))


def daily_returns(rows: list[dict]) -> list[tuple[str, float]]:
    out, prev = [], BASELINE
    for r in rows:
        out.append((r["session_date"], r["nlv"] / prev - 1))
        prev = r["nlv"]
    return out


def sharpe(rets: list[float]) -> dict:
    if len(rets) < 2:
        return {"n": len(rets), "mean_daily": 0.0, "sd_daily": 0.0,
                "sharpe_annualized": None, "sharpe_simple": None}
    mean = statistics.mean(rets)
    sd = statistics.stdev(rets)
    return {"n": len(rets), "mean_daily": mean, "sd_daily": sd,
            "sharpe_annualized": (mean / sd * 252 ** 0.5) if sd else None,
            "sharpe_simple": (mean / sd) if sd else None}


def cmd_record(a: argparse.Namespace) -> None:
    row = {"session_date": a.date, "nlv": round(a.nlv, 2), "cash": round(a.cash, 2),
           "market_value": round(a.market_value, 2), "source": a.source,
           "derived": bool(a.derived), "account_last4": ACCOUNT_LAST4,
           "recorded_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    record(row)
    print(json.dumps(row, sort_keys=True))


def cmd_report(_: argparse.Namespace) -> None:
    rows = load()
    missing = [d for d in SESSIONS if d not in {r["session_date"] for r in rows}]
    rets = daily_returns(rows)
    s = sharpe([r for _, r in rets])
    print(f"{'session':12}{'NLV':>12}{'daily %':>10}  source")
    prev = BASELINE
    for (d, r), row in zip(rets, rows):
        flag = " (derived)" if row.get("derived") else ""
        print(f"{d:12}{row['nlv']:>12.2f}{r * 100:>9.3f}%  {row['source']}{flag}")
    print(f"\nbaseline {BASELINE:.0f} -> {rows[-1]['nlv']:.2f} "
          f"({(rows[-1]['nlv'] / BASELINE - 1) * 100:+.3f}%)" if rows else "\nno records")
    print(f"n={s['n']}  mean {s['mean_daily'] * 100:+.3f}%/day  sd {s['sd_daily'] * 100:.3f}%  "
          f"annualized Sharpe {s['sharpe_annualized']:.2f}" if s["sharpe_annualized"] is not None
          else f"n={s['n']}  Sharpe not defined yet")
    pos = sum(1 for _, r in rets if r > 0)
    neg = sum(1 for _, r in rets if r < 0)
    print(f"up days {pos}  down days {neg}  flat {len(rets) - pos - neg}")
    if missing:
        print(f"missing sessions: {', '.join(missing)}")


def main() -> None:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("record")
    r.add_argument("--date", required=True)
    r.add_argument("--nlv", type=float, required=True)
    r.add_argument("--cash", type=float, required=True)
    r.add_argument("--market-value", type=float, required=True)
    r.add_argument("--source", required=True)
    r.add_argument("--derived", action="store_true")
    r.set_defaults(func=cmd_record)
    q = sub.add_parser("report")
    q.set_defaults(func=cmd_report)
    a = p.parse_args()
    a.func(a)


if __name__ == "__main__":
    main()
