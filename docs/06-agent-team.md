# 06 — Agent Team Design (v2)

Design decisions (human Risk Owner, 2026-11-17):

1. **Autonomy:** autonomous within hard caps. Agents trade unattended; every cap is
   deterministic code or schema-validated config, not prompt text.
2. **Roster:** three runtime agents on QCA Forward + one offline research workflow.
3. **Runtime:** all runtime agents on QCA Forward Mode; Desktop local is the fallback.

Machine-readable source of truth: [`agents/team.json`](../agents/team.json).
Prompts: [`agents/prompts/`](../agents/prompts). Schemas: [`agents/contracts/`](../agents/contracts).
Enforcement code: [`tea/contracts.py`](../tea/contracts.py) — validated by
`tests/test_contracts.py` and `tests/test_team_design.py`.

## Team

| ID | Agent | Runtime | Schedule (ET) | Artifacts | Orders? |
|---|---|---|---|---|---|
| A1 | Session Analyst | QCA Forward | 09:35, 09:50 | `brief.json`, run record | No |
| A2 | Execution Trader | QCA Forward | `*/5 9–15` (first actionable 09:35, last new entry 15:30, flatten 15:50) | audit JSONL, order + run records | Yes — only through `OrderPipeline` |
| A3 | Auditor / Reconciler | QCA Forward | 12:00, 16:10 | `recon.json`, `report.md` | No |
| W1 | Research / Backtest | Desktop local (manual) | pre-session only | `logs/research/*` | No |

Human **Risk Owner**: the only party who may edit `config/risk_limits.json`, flip
`trading_enabled`, approve the lifecycle drill, or change a strategy. No agent can
do any of these; `tests/test_team_design.py` proves there is no path in the configs.

## Autonomy contract — what "autonomous within hard caps" means

| Layer | Decided by | Cannot be influenced by an agent |
|---|---|---|
| Which account | `AccountGuard` + `config/accounts.json` | Account must resolve, be simulated, be allowlisted |
| Which instruments | `InstrumentGuard` + `config/instruments.json` | Allowlist, hard exclusions, asset classes |
| Which regime / which strategy family | `tea/regime.py` thresholds | 0.50 / 0.35 cut-offs live in code |
| Position size | `tea/sizing.py` + risk % from config | Risk per trade, caps, min/max notional |
| Whether to send | `OrderPipeline` guard → risk → duplicate | Guard order is fixed in code |
| Whether to keep trading | `RiskEngine.halts()` | Daily loss, drawdown, streak, stale data |
| Whether the run is allowed at all | `runtime_policy` + preconditions | Lock, brief freshness, recon verdict |

The agent chooses *whether the setup in front of it is worth taking*, and nothing
else. Any skip is logged with a reason code; a no-trade cycle is a successful cycle.

## Roles

### A1 — Session Analyst (09:35, re-run 09:50)

- Waits for the opening range to complete; reads quotes and 5-min bars.
- Computes ATR(14), OR width, `ratio = (high−low)/atr`, classifies via
  `tea.regime.classify`: `TREND ≥ 0.50`, `RANGE ≤ 0.35`, else `AMBIGUOUS`.
- Writes `logs/session/<date>-brief.json` per `brief.schema.json`, including
  `verdict` (`READY` / `BLOCKED`) and `active` strategy list.
- Aborts (no brief) on: stale quotes (`BRIEF_ABORTED_STALE_QUOTES`), fewer than 4
  opening bars (`BRIEF_ABORTED_FEW_BARS`), non-monotonic bars
  (`BRIEF_ABORTED_NON_MONOTONIC`). A `BLOCKED` verdict is a valid output, not an abort.
- Re-run at 09:50 overwrites only if the earlier file validates; `latest_brief`
  refuses when two different briefs exist for one date.

### A2 — Execution Trader (`*/5` in the session)

The only order-capable agent. Each cycle, in order:

1. Acquire `AgentLock` (`O_EXCL`, never steals; `NO_TRADE_LOCK_HELD` on conflict).
2. Load and validate the brief: schema + ≤10 min old + date match
   (`NO_TRADE_BRIEF_MISSING` / `NO_TRADE_BRIEF_STALE`).
3. Refuse `AMBIGUOUS` (`NO_TRADE_REGIME_AMBIGUOUS`); refuse outside
   `["09:35","15:30"]` for entries (`NO_TRADE_OUTSIDE_WINDOW`).
4. Refuse if last recon is `MISMATCH` (`NO_TRADE_RECON_MISMATCH`); require
   `trading_enabled` + approval record.
5. Evaluate only the regime-enabled strategy; size via `tea/sizing.py`; run
   `OrderPipeline.propose` → `execute` (LIMIT only, deterministic `coid_`).
6. Duplicate intent → `NO_TRADE_DUPLICATE`; any risk block → `HALT_RISK` or the
   specific cap code. Never retries a rejection.
7. Exits and stops are **always allowed** during risk halts (reducing risk is
   never blocked); new entries are not. 15:50 flatten, 15:55 flat verification.

### A3 — Auditor / Reconciler (12:00, 16:10)

- Pulls positions and open orders, runs `tea.ledger.reconcile`, writes
  `recon.json` per `recon.schema.json`: `CLEAN` only if `problems` is empty;
  `MISMATCH` requires at least one problem.
- Post-close `report.md`: trades, realized P&L, R multiples, drawdown, rejections
  by code, data-quality incidents, halt states.
- Raises `INCIDENT_POSITION_MISMATCH` / `INCIDENT_UNTRACKED_ORDER`, recommends
  halt, never trades, redacts account IDs to last 4.

### W1 — Research / Backtest (offline workflow, not an agent)

- Runs on Desktop local only, manual trigger, pre-session.
- Replays `data/raw/*.jsonl` over a **pre-registered** parameter grid; records
  `N` combinations tested alongside every result.
- Denied network, orders, credentials, and config writes. Any parameter change
  needs an ADR + full test suite re-run. No tuning during a session.

## Handoffs — files, not chat

```
A1 brief ──validate/staleness──▶ A2 ──OrderPipeline──▶ PaperBroker / MCP orders
                                  │
                                  └─audit JSONL──▶ A3 recon + report ──▶ human
W1 research ──▶ logs/research/*.md/json ──▶ human decides ──▶ ADR ──▶ config edit
```

| Artifact | Producer | Consumer | Validator | Fail mode |
|---|---|---|---|---|
| `logs/session/<date>-brief.json` | A1 | A2, human | `check_brief` | missing/stale/conflict ⇒ no trade |
| `logs/session/<date>-recon.json` | A3 | A2, human | `check_recon` | `MISMATCH` ⇒ no new entries |
| `logs/audit/<date>.jsonl` | A1/A2/A3 | human, A3 | append-only JSONL | write failure ⇒ abort run |
| `logs/session/<date>-run-*.json` | each run | human | `run_record` schema | missing run record ⇒ visible gap |
| signal lines (`signal.schema.json`) | A2 | A3, dashboard | `check_signal` | invalid ⇒ no submit |

No agent reads another agent's chat. If an artifact is missing, stale, malformed,
or duplicated, the consumer does nothing and logs the code. Schemas set
`additionalProperties: false`; unknown fields are a validation error.

## Least privilege

| Capability | A1 | A2 | A3 | W1 |
|---|---|---|---|---|
| `quotes.read` / `bars.read` | yes | yes | no | local files |
| `account.read` / `positions.read` / `orders.read` | no (denied `account.*`) | status only | yes | no |
| `orders.submit/cancel` | denied | **yes** | denied | denied |
| `orders.market` | denied | **denied** | denied | denied |
| config writes | denied | denied | denied | denied |
| credentials | denied | denied | denied | denied |
| filesystem writes | `logs/session`, `logs/audit` | `logs` (not `config`) | `logs/session`, `logs/audit` | `logs/research` |
| network (other) | denied | denied | denied | denied |

`tests/test_team_design.py` enforces: exactly one order-capable agent, non-traders
deny `orders.*`, no agent can write `config/*` or touch credentials, market orders
are denied everywhere, every prompt exists, every cron field is 5-field, and
research is a workflow rather than an agent.

## Runtime and scheduling policy

- Primary `qca-forward`; fallback `desktop-local` with identical cron and prompts.
- `max_run_seconds: 240`; overlap ⇒ `skip_if_locked`; missed run ⇒
  `log_and_continue` (never backfill orders); 3 consecutive failures ⇒ human
  escalation. A missed 5-minute cycle is safe because the next cycle re-checks
  the same state.
- Each run emits a run record, so a cloud run ID exists for every decision the
  judge can inspect — direct evidence for the 30% Qoder/QCA criterion.
- `config/runtime.json` is the operational switch; it currently records QCA as
  `NOT_REGISTERED`, so the team is *designed and testable offline* but cannot be
  scheduled in the cloud yet.

## Failure modes

| Failure | Response |
|---|---|
| Brief missing at 09:35+ | A2 no-trade with `NO_TRADE_BRIEF_MISSING`; session may be skipped |
| Two briefs for one date | `latest_brief` raises; A2 refuses; A3 flags duplicate |
| Brief older than 10 min | `NO_TRADE_BRIEF_STALE` |
| Regime `AMBIGUOUS` | `NO_TRADE_REGIME_AMBIGUOUS` — by design, not an error |
| Quote age > 120 s | A2 no new entries (`HALT_STALE_DATA`); A3 incident |
| Recon `MISMATCH` | A2 stops new entries; A3 incident; human halt |
| Duplicate intent | `NO_TRADE_DUPLICATE` from `coid_` store, survives restart |
| Lock held (overlapping run) | `NO_TRADE_LOCK_HELD`; stale lock is **never** stolen |
| Agent attempts forbidden tool | Denied by binding; attempt logged |
| 3 consecutive run failures | Escalate to human; keep flat |

## Implementation status (2026-11-17)

| Piece | State |
|---|---|
| `agents/team.json` v2 + prompts + 4 schemas | DONE |
| `tea/contracts.py` (validation, staleness, lock, atomic write) | DONE |
| Structural tests (exactly-one-trader, least privilege, cron shape) | DONE — 38 tests across `test_contracts` + `test_team_design` |
| `OrderPipeline` used by A2 | DONE (paper broker only) |
| QCA Forward registration and job binding | BLOCKED — no cloud runtime/PAT yet |
| Moomoo read tools for A1/A3 | BLOCKED — connector OAuth pending |
| Run-record emission inside a live run | DONE offline; unverified on QCA |

## Open questions for the Risk Owner

1. Competition account alias — needed before any scored session (`docs/08` B2).
2. Approval-record convention for the first live-paper run: signed ADR vs
   `logs/decisions/` entry naming the run window (`docs/08` R3).
3. Whether A1's 09:50 re-run should be allowed to replace a `TREND` brief with
   `AMBIGUOUS` (current: yes, later valid brief wins; A2 then stops).
