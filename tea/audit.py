"""A3 reconciler: compare the broker's paper snapshot with what we expect.

The snapshot is a read-only capture of `sim_trade_*` (see
logs/session/*-paper-accounts.json). Our expectation comes from the orders we
ourselves submitted, identified by their `client_order_id` (the broker echoes it
in the order `text` field).

Verdict is CLEAN only when every broker position and every open order is
explained; anything else is a finding, and A2 refuses new entries.
"""
from __future__ import annotations

from datetime import datetime, timezone

from .contracts import write_json_atomic

OPEN_STATUS_CODES = {2}   # submitted / resting at the paper broker
FILLED = 4
CANCELED = 5


def _utc_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _accounts(snapshot: dict) -> dict[str, dict]:
    return {a["alias"]: a for a in snapshot.get("accounts", [])}


def build_recon(snapshot: dict, *, account: str, date: str,
                expect_open: list[str] | None = None,
                expect_positions: dict[str, int] | None = None,
                account_id_last4: str | None = None) -> dict:
    acct = _accounts(snapshot).get(account)
    if acct is None:
        raise KeyError(f"snapshot has no account {account!r}")

    problems: list[str] = []
    expect_open = list(expect_open or [])
    expect_positions = {k.upper(): int(v) for k, v in (expect_positions or {}).items()}

    open_orders = [o for o in acct.get("orders", [])
                   if int(o.get("status_code", 0)) in OPEN_STATUS_CODES]
    open_ids = {o.get("client_order_id") for o in open_orders}

    for cid in expect_open:
        if cid not in open_ids:
            problems.append(f"EXPECTED_OPEN_ORDER_MISSING {cid}")
    for cid in sorted(c for c in open_ids if c and c not in expect_open):
        problems.append(f"UNTRACKED_OPEN_ORDER {cid}")

    for o in open_orders:
        filled = int(o.get("filled_qty", 0))
        if filled > 0:
            sym = str(o.get("symbol", "")).split(".")[-1].upper()
            expect_positions[sym] = expect_positions.get(sym, 0) + (
                filled if str(o.get("side", "")).upper() == "BUY" else -filled)

    has_positions = "positions" in acct
    if not has_positions:
        problems.append("POSITIONS_NOT_IN_SNAPSHOT")
    broker_positions = {str(k).upper(): int(v) for k, v in (acct.get("positions") or {}).items()}
    for sym in sorted(set(broker_positions) | set(expect_positions)):
        exp, got = expect_positions.get(sym, 0), broker_positions.get(sym, 0)
        if exp != got:
            problems.append(f"POSITION_MISMATCH {sym}: expected {exp} got {got}")

    last4 = account_id_last4 or str(acct.get("account_id_redacted") or "")[-4:]
    if len(last4) != 4:
        problems.append("ACCOUNT_ID_LAST4_UNAVAILABLE")

    capture_gaps = tuple(p for p in problems
                         if p.startswith("POSITIONS_NOT_") or p.startswith("ACCOUNT_ID_"))
    if not problems:
        verdict = "CLEAN"
    elif len(capture_gaps) == len(problems):
        verdict = "UNVERIFIED"
    else:
        verdict = "MISMATCH"

    return {
        "schema_version": 1,
        "date": date,
        "generated_at_utc": _utc_stamp(),
        "account_alias": account,
        "account_id_last4": last4,
        "problems": problems,
        "positions": broker_positions,
        "open_orders_count": len(open_orders),
        "verdict": verdict,
    }


def write_recon(path, recon: dict) -> None:
    from .contracts import check_recon
    check_recon(recon)
    write_json_atomic(path, recon)
