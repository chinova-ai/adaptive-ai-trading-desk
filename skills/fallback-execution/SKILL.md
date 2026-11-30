---
name: fallback-execution
description: The local Python execution plane, kept as a fallback to QCA Forward. Starts only when a human has approved the run, the activation record is signed, the config enables trading, and a validated QCA decision artifact authorizes the entry. Not in use under the QCA-first mandate.
---

# Fallback Execution (off)

QCA Forward is the primary plane (decision 0021) and the only one this project
uses for the competition. This skill documents the local plane so the fallback is
run the same way if it is ever needed — not so it can be started casually.

## Preconditions, all of them

| Gate | Check |
|---|---|
| Run approval in `logs/decisions/` | 0019/0023, with `allow_overnight: true` and `valid_until` in the future |
| Activation record | `0016-…`, `status: APPROVED`, `approved_by: human` |
| Config | `config/risk_limits.json → trading_enabled: true`, flipped by a human |
| Account | `competition` ••9977, `simulated: true` |
| Entry artifact | validated by `qca-handoff` — `tea.qca_decision --check` prints ACCEPTED |
| Reconciliation | no open or unexplained position before the first order |

`v4_auto` re-asserts `trading_enabled` in memory after checking the activation
record. That convenience does not override the config gate: do not run it while
the file says `false`.

## Start

```bash
python3 -m tea.practice_cli v4-auto \
  --approval logs/decisions/0019-*.json \
  --qca-decision logs/session/<date>-qca-v4-decision-artifact.json \
  --assume-paper-fees
```

It loops only during 09:30–16:00 ET on weekdays until `valid_until`, and stops
itself with `status: STOPPED` on any of: `RECONCILIATION_REQUIRED`,
`RECONCILIATION_STALE`, `ORDER_OUTCOME_UNRESOLVED`,
`OVERNIGHT_STATE_REQUIRES_REVIEW`, `TRADING_DISABLED`, `KILL_SWITCH`,
`BROKER_ORDER_REJECTED`, `EXECUTION_ALREADY_RUNNING`. A stop is terminal for the
run: diagnose, record, and get a fresh approval. Do not restart into the same
condition.

Supervised exit watch (only while a position is open and a human is present):

```bash
python3 -m tea.practice_cli watch-exits --supervised --duration-seconds 120
```

It is bounded to 300 s, polls, and ends with `RUN_WINDOW_COMPLETE`.

## Outputs to record

- One cycle JSON per cycle on stdout (`at`, `cycle`, per-symbol results, reasons).
- The durable ledger (`data/practice.db`) — the source for reconcile and status.
- A run record validated against `agents/contracts/run_record.schema.json`.

## Rules

- An order placed here must contain a `coid_…` client order id. A `qca-v6-…` text
  token means the Guard placed it — a different plane; stop and reconcile before
  any further order.
- Two planes must never run the same session. If QCA is scheduled and active,
  this plane stays off.
- Never edit the approval, activation, policy or risk file to clear one of the
  stop reasons above. Log the block and escalate.
- Never retry a rejected order. Once is a result.
