# 03 — Read-Only Smoke Tests (PARTIALLY EXECUTED 2026-11-17)

Status: **PARTIALLY EXECUTED** — quotes, account, position, and order-status
reads are verified through the Desktop connector (Q2/Q3/Q11/Q12). History
depth/freshness (Q4/Q5) and the rate/entitlement probes remain open. See
[docs/12](12-lifecycle-drill-2026-11-17.md).

Nothing here places or modifies an order. All calls are read-only; the client
refuses non-read tools by name (`tea/broker/mcp_client.py::_is_read_only`).

## Test matrix

| ID | Test | Input | Pass condition | Record |
|---|---|---|---|---|
| Q1 | Tool inventory | `tools/list` | ≥1 quote, ≥1 history, ≥1 account, ≥1 order-status tool | tool names + schemas |
| Q2 | Single quote | `SPY` | price > 0, timestamp present, age < 60 s in RTH | raw payload |
| Q3 | Quote batch | SPY, QQQ, AAPL, NVDA, TSLA | all 5 return, no partial failure | per-symbol ages |
| Q4 | History depth | `SPY` 5-min bars | ≥ 60 bars; report earliest date | depth + granularity |
| Q5 | History freshness | last bar ts vs now | last bar ≤ 1 interval stale | delta |
| Q6 | Session labeling | quote payload | pre/post/regular flag correct at 12:xx ET | flag field |
| Q7 | Halt/suspension field | any symbol | field exists or is documented absent | schema note |
| Q8 | Rate limit probe | 1 req/s × 20 | no 429; record latency p50/p95 | latency table |
| Q9 | Delayed vs realtime | quote ts vs exchange clock | difference reported (0 s = realtime) | delta |
| Q10 | Adjusted prices | history `SPY` around a split | documented whether adjusted | note |
| Q11 | Order-status read | open orders | empty list, no error | payload shape |
| Q12 | Account read | balances/positions | matches `docs/02` template | redacted record |

## Data-quality gates that feed trading

These are not just observations; they become runtime preconditions:

| Gate | Threshold | Enforced in |
|---|---|---|
| Quote age | ≤ 120 s, else `HALT_STALE_DATA` | `tea/risk.py` |
| Bars available | ≥ `ema_slow + 2` (23) for momentum; ≥ 14 for ORB volume avg | strategy `WARMUP` |
| Session flag | regular only for entries | runner (to implement) |
| Symbol present in quote batch | all watchlist symbols, else skip symbol | runner |
| Timestamp monotonic | no backward bar timestamps | runner |

## Known limitations to confirm, not assume

1. Paper fills may be instant/optimistic — measure with the lifecycle drill.
2. History may be delayed or limited to N days — affects ATR/EMA warmup.
3. Extended-hours quotes may be absent or stale — we do not trade extended hours.
4. Corporate-action adjustment unknown — avoid symbols with imminent splits.
5. Rate limits unknown — cap scan cadence at 1 req/s until measured.

## Expected shape of the report

```
session: 2026-11-__
tools: [ ... ]
Q1..Q12: pass/fail + evidence
quote_age_max_s: 
history_depth_days: 
rate_limit_observed: 
entitlement: 
verdict: READY_FOR_SHADOW | BLOCKED(reason)
```
