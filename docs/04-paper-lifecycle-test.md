# 04 — Paper-Trade Lifecycle Test (SPEC — AWAITING APPROVAL, NOT EXECUTED)

Purpose: prove that we can submit, observe, cancel, and reconcile orders against
the **paper_test** account without ever touching another account, and without
creating duplicates. This must pass before any competition order.

Status: **EXECUTED PASS 2026-11-17** on `paper_test` (`***6810`); the
competition order path (`***9977`) was verified with a passive limit that was
canceled. L7 was skipped because it requires 2 shares and the drill bound is 1.
Evidence: [docs/12](12-lifecycle-drill-2026-11-17.md), `logs/drill/`, and
`logs/decisions/0006-lifecycle-drill-2026-11-17.md`. `trading_enabled` is back
to `false`.

---

## 0. Approval gate

Execution requires all of:

1. M1–M3 complete (`docs/01`, `docs/02`, `docs/03`).
2. A human writes an approval line in `logs/decisions/` containing:
   account alias `paper_test`, redacted ID `***____`, UTC timestamp, and the
   exact phrase `APPROVED LIFECYCLE DRILL`.
3. `trading_enabled` set to `true` **only** for the drill window, then reset.
4. The operator confirms the account label on screen matches
   `US Margin Account [Paper Trading]`.

Nothing in this repo auto-flips these. The agent cannot approve itself.

## 1. Test instrument and size

| Item | Value | Why |
|---|---|---|
| Symbol | `SPY` | tier 1, tightest spread, deepest liquidity |
| Max qty per order | **1 share** | smallest possible exposure |
| Max total orders | **5** | bounded blast radius |
| Order type | LIMIT only | no market orders exist in this build |
| Strategy tag | `lifecycle_drill` | separates drill orders from strategy orders |
| Time window | 10:00–15:00 ET | avoids open/close auctions and the 15:30 cutoff |

Worst-case exposure: 1 share of SPY. The drill is about behavior, not P&L.

## 2. Pre-flight assertions (all must pass before order #1)

| # | Assertion | Failure action |
|---|---|---|
| P1 | `account_id == paper_test.account_id` | ABORT |
| P2 | `simulated == true` | ABORT |
| P3 | `paper_test.account_id != competition.account_id` | ABORT |
| P4 | `live_do_not_touch` resolves to `simulated == false` and is refused by guard | ABORT if not refused |
| P5 | cash ≥ 1 × SPY price; buying power ≥ cash | ABORT |
| P6 | positions == expected (recorded in `docs/02`) | ABORT if unknown |
| P7 | quote age ≤ 30 s | ABORT |
| P8 | open orders == 0 (or exactly the ones we placed) | ABORT |
| P9 | idempotency store reachable and writable | ABORT |
| P10 | `trading_enabled == true` and approval line exists | ABORT |

## 3. Cases

### L1 — passive limit is accepted and rests

- Buy 1 SPY, limit = `last * 0.98`, `client_order_id = coid(drill, L1)`.
- Expected: broker status `SUBMITTED`/`NEW`, `filled_qty = 0`.
- Fail if: immediate fill (would indicate the sim ignores limits) or rejection.
- Record: broker order id, status, timestamp.

### L2 — status query is stable

- Query L1 twice, 5 s apart.
- Expected: same status, `filled_qty = 0`, no duplicate orders created.
- Fail if: new order appears per query.

### L3 — cancel

- Cancel L1.
- Expected: `CANCELED`, `filled_qty = 0`.
- Then reconcile: position unchanged, open orders 0.
- Fail if: cancel fails, or a fill appears after cancel acknowledgment.

### L4 — crossing limit fills

- Buy 1 SPY, limit = `last * 1.005` (marketable but still a limit).
- Expected: `FILLED` (or `PARTIAL` then `FILLED`) within 60 s.
- Record: avg fill price, slippage vs quote at submit.
- Fail if: still open after 60 s → cancel, investigate, mark sim behavior unknown.

### L5 — position and cash reconciliation after fill

- Expected: position `SPY = 1`; cash reduced by `qty * avg_fill` (within fees).
- Run `tea.ledger.reconcile` against broker positions/open orders → `[]`.
- Fail if: any mismatch, including a hidden position.

### L6 — duplicate protection

- Re-submit the L4 intent with identical parameters.
- Expected: `DUPLICATE_ORDER` from our store; **no** broker call; order count unchanged.
- Also restart the process and retry → still blocked (durable key).
- Fail if: a second broker order exists.

### L7 — partial fill semantics (conditional)

- Buy 2 SPY with a passive limit; wait up to 2 minutes for `PARTIAL`.
- If no partial occurs: **record "simulator does not produce partial fills"**
  and treat partial handling as verified only against `PaperBroker`.
- If partial occurs: cancel the remainder, confirm residual position equals the
  filled quantity, and reconcile.
- Never leave a residual open order past the drill.

### L8 — flatten and close out

- Sell all shares held with a marketable limit; confirm `FILLED`.
- Expected final state: position 0 (or exactly the pre-drill position), open
  orders 0, reconcile `[]`.
- Fail if: any residual position or order remains → escalate, do not proceed to
  competition trading.

### L9 — wrong-account refusal (no broker call)

- Attempt an order on `live_do_not_touch`.
- Expected: `LIVE_ACCOUNT_DENIED` / `FORBIDDEN_ACCOUNT`; zero broker calls.
- This is a test of the guard, run **before** any real drill order.

### L10 — trading-disabled refusal

- Set `trading_enabled: false` and attempt an order.
- Expected: `TRADING_DISABLED`.

## 4. Safeguards built into the drill

| Risk | Control |
|---|---|
| Wrong account | account_id equality assertion immediately before each call; guard denies live env |
| Duplicate order | deterministic `client_order_id`; durable idempotency store; broker-side re-check |
| Runaway loop | hard cap 5 orders; no retries on rejection; abort on first unexpected status |
| Oversize | 1 share per order; notional caps 2 000 USD; symbol cap |
| Stale data | abort if quote age > 30 s |
| Residual exposure | mandatory flatten (L8) + reconcile; escalate on any residue |
| Late-session risk | 10:00–15:00 ET only |
| Secret leak | token from env only; logs redact account id to last 4 |
| Accidental live trading | no market orders, no order path in `MoomooMCPClient` (raises), paper-only guard |

## 5. Abort criteria (stop immediately, flatten, escalate)

- Any status transition not in the allowed state machine.
- Any discrepancy between broker position and ledger.
- Two consecutive rejected calls (do not retry a third time).
- A duplicate broker order appears.
- Quote age > 30 s or connection loss.
- Account/simulated flag changes mid-drill.

Flatten uses a **marketable limit**, never a market order.

## 6. Evidence to capture

```
drill_id: 
approval_ref: logs/decisions/<file>
account_redacted: ***____
P1..P10: pass/fail
L1 broker_id= status= ts=
L2 status_stable=
L3 canceled= reconcile=[]
L4 fill_ts= avg_price= slippage_bps=
L5 position= cash_delta= reconcile=[]
L6 duplicate_blocked= broker_order_count=
L7 partial_observed= note=
L8 flat= reconcile=[] final_positions=
L9 guard_blocked= broker_calls=0
L10 disabled_blocked=
verdict: PASS | FAIL(reason)
```

## 7. What this test does NOT prove

- Real queue-position partial fills (paper sims usually fill too easily).
- Fee/financing accuracy.
- Behavior during halts, LULD pauses, or corporate actions.
- That strategy edge exists. That is the shadow run (M6).

## 8. Sign-off

```
Operator: Qoder Desktop agent under user approval (session option)
Date/time UTC: 2026-11-17T15:48:25Z
Account label confirmed on screen: US Margin Account [Paper Trading]
Approval phrase present: [x] APPROVED LIFECYCLE DRILL
trading_enabled reset to false after drill: [x]
```
