---
name: session-cycle
description: Run one competition session in the fixed order reconcile, halts, exits, entry eligibility, evidence. Use at the start of a session and again after the close. Prepares local bars, dip state, candidate and tape, and reads the QCA run reports. Never loosens a rail and never submits an order.
---

# Session Cycle

One session, one order of work. The QCA Forward Guard executes; this skill
prepares the evidence, reads what the Guard did, and records the outcome. It
never submits, cancels or prices an order.

## Order of work

1. **Reconcile** — positions, cash and today's orders against the ledger. Any
   unexplained position stops the session.
2. **Halts** — kill switch, daily loss, drawdown, open orders. A halt means
   flatten new risk, not "check again in fifteen minutes".
3. **Exits** — only when a position is open, and before any entry.
4. **Entry eligibility** — the 15:45 ET cycle only, and only inside the
   decision-0019 window.
5. **Evidence** — the cycle report, the artifact, the tape.

## After the prior close (local, writes files only)

```bash
python3 -m tea.practice_cli v4-refresh-daily   # writes data/daily/US_SPY_1d.jsonl; an unfinished bar is withheld
python3 -m tea.practice_cli v4-state           # writes logs/session/<date>-dip-state.json
python3 -m tea.practice_cli v4-candidate       # deterministic proposal, or NOT_IN_DIP_STATE
```

`v4-state` reports `DIP_CONFIRMED` or `NOT_IN_DIP_STATE` with the close, the
t−20 baseline and the SMA. `v4-candidate` is the same rule the Guard applies, so
a disagreement between the two is a finding worth recording, not a tie to break
by preference.

After the close, also capture the tape:

```bash
python3 -m tea.practice_cli v4-tape            # writes data/raw/US_SPY_5m_<date>.jsonl
python3 -m tea.practice_cli status             # ledger snapshot
```

## During the session (QCA plane, read-only here)

- Read the schedule runs and take each `cycle_report` JSON as the operating
  record. A `reason_codes` entry of `OUTSIDE_ENTRY_WINDOW` before 15:45 ET is
  correct behaviour, not a fault.
- Reconcile fills from the broker order history, not from a message. A `text`
  token of `qca-v6-…` or `qca-v6e-…` is the Guard's; `coid_…` is the local
  runner's and belongs to a different plane.
- A missing or stale cycle report means no trade for that cycle. Log it.

## Local fallback plane (off)

`practice_cli v4-auto` exists and is fully gated, but it is not started under
the QCA-first mandate. If a human re-enables it, the gates are:

```bash
python3 -m tea.practice_cli v4-auto \
  --approval logs/decisions/0019-*.json \
  --qca-decision logs/session/<date>-qca-v4-decision-artifact.json \
  --assume-paper-fees
```

It additionally requires the 0016 activation record, `allow_overnight: true` in
the run approval, and a validated artifact (see the `qca-handoff` skill). Halt
reasons it will refuse on include `RECONCILIATION_REQUIRED`,
`ORDER_OUTCOME_UNRESOLVED`, `TRADING_DISABLED`, `KILL_SWITCH`,
`BROKER_ORDER_REJECTED`, `OVERNIGHT_NOT_APPROVED` and
`ACTIVATION_APPROVAL_REQUIRED`. Every one of them is a stop, not a retry.

## Data-prep failure codes

| Code | Meaning |
|---|---|
| `DAILY_HISTORY_INVALID` | fewer than 60 closes, a duplicate day, or a bar whose OHLC/volume is impossible |
| `SESSION_TAPE_EMPTY` | no 5-minute bars for today; tape was not captured |
| `NOT_IN_DIP_STATE` | (not an error) the rule does not qualify today |

## Rules

- Never reorder the loop to make an entry possible.
- Never modify the policy, approval or activation file to clear a block.
- A blocked cycle is a logged finding; the next cycle re-evaluates from scratch.
- One cycle report per session per plane. Duplicates mean two planes ran — stop
  and reconcile before anything else.
