# 0035 — Make the entry gates verifiable: derived baseline, evidenced cross-session state, explicit token

Status: **approved by the user, 2026-11-19 (ET)**; deployed 2026-11-20T02:27:45+08:00 (2026-11-19 13:27 ET)
Date: 2026-11-19 (ET)
Author: host (Qoder Desktop), on user instruction

## Problem

The 2026-11-19 13:15 ET cycle (`sess_00vzofvpv0y68dyg9ckf`) returned `action: HOLD` with
`state: ENTRY_BLOCKED` and reason codes `DAILY_BASELINE_UNVERIFIED`,
`RISK_STATE_UNVERIFIED`, `OUTSIDE_ENTRY_WINDOW`, `FIELD_UNVERIFIED`. The Guard stated:

> `baseline_source`: "UNAVAILABLE - sim_trade_cash_info returns current total_asset only,
> no prior-session-close equity field; no authoritative cross-session risk record
> retrievable"

Three clauses of the deployed v17.2 prompt asked the cloud runtime for evidence it cannot
produce:

1. **§4a baseline.** `E_prev_close` had to come from a "verified" prior-session close. No
   enabled tool returns prior-close equity, so `DAILY_BASELINE_UNVERIFIED` blocked entries.
2. **§4a cross-session evidence.** An "authoritative risk record" with a covered interval
   and clearance reference was required. The Guard has no persistence, cannot write files
   and cannot add a memory tool, so `RISK_STATE_UNVERIFIED` blocked entries.
3. **§5 token.** The order `text` required the first 6 hex of `sha256(...)` "with an actual
   deterministic digest receipt". `Read` (docs only) is the sole enabled built-in; Bash,
   code execution and file writes are denied, so the digest was unobtainable and the clause
   `TOKEN_UNVERIFIED` would have blocked the order one step later.

Consequence: no qualified dip could be bought in any of the five remaining entry cycles,
independent of market conditions. This is a finding about our own gates, not about the
strategy.

## Decision

Three clause changes, all limited to how an existing gate is verified. No risk limit,
universe, threshold, stop, target, window, sleeve, tool, Skill or authority is changed.

1. **Derived baseline.** `E_prev_close` is derived from reconciled broker state:
   `cash_now - net_cash_flow_today + Σ qty_at_prior_close(s) × prior_close(s)`, using today's
   fills from `sim_trade_history_order_list` and the last completed unadjusted daily bar
   (`autype: 0`). The derivation is accepted only when the fill cash sum, the qty arithmetic
   against the position list and the bar dates all reconcile and
   `abs(E_prev_close − E) ≤ 0.15 × E`. Otherwise `DAILY_BASELINE_UNVERIFIED` still blocks
   entries. No estimate, no `$100,000` default, no first quote.
2. **Evidenced cross-session state.** The Guard re-reads net assets, positions and the whole
   order history every cycle; a prior loss or hard halt leaves traces there. Entries block
   on evidenced breaches (`E ≤ 94,000`, `E ≤ effective_loss_floor`, or history consistent
   with a halt flatten/rejection). Otherwise the missing cross-session record is recorded as
   `RISK_STATE_MEMORY_NOTE` — a reported limitation, not a block, granting no exception.
   Incomplete or unreadable history remains `RISK_STATE_UNVERIFIED` and blocks entries.
3. **Explicit token.** `text = "qca-v6-" + <session YYYYMMDD> + "-" + <SYMBOL> + "-" +
   <last completed bar YYYYMMDD> + "-" + <n>`, e.g. `qca-v6-20261119-QQQ-20261118-1`, with
   `n = 1 + count of orders sharing the four-part prefix`. Every component is verified;
   `noHash`, hashes, clocks and random suffixes are forbidden. Duplicate detection is exact
   text equality plus the existing two-entries-per-symbol-per-day cap. Event tokens:
   `qca-v6e-<session>-<SYMBOL>-<event date>`.

## Arithmetic check on the live account

Today's derived baseline reproduces the independently recorded value:
`cash 82,207.09 + 27 × 659.51 (QQQ 2026-11-18 raw close) = 100,013.86`, which matches
`logs/session/eod-nlv.jsonl` (row 2026-11-18, derived from `sim_trade_cash_info` plus the
official raw close). `daily_floor = 97,513.86`; `effective_loss_floor = 97,513.86`.

## Verification

- Local source rebuilt from `agents/prompts/portfolio_guard.md` plus the §-level constants;
  466 tests pass, 4 skipped. The only failing subtest is the pre-existing Scout snapshot
  mismatch, unrelated to this change.
- `update_forward_template` succeeded; a `list_forward_templates` readback was diffed
  against the local file: **byte-identical, 44,045 chars, sha256 `346ad664…58e24`**.
- Non-system fields (tools, Skills, vault, MCP server, model, coordinator roster) are
  identical to the 0030/0032 snapshots.
- Snapshot `agents/snapshots/2026-11-19-guard-after-0035.json` and the manifest hashes are
  updated; `tests/test_prompt_contracts.py` and `tests/test_qca_p0_patch.py` pass for the
  Guard role.

## What this does not relax

- The $2,500 daily-loss halt, the $97,500 retained floor and the $94,000 hard halt are
  unchanged; the derived baseline only makes the daily leg computable.
- Entry requirements are unchanged: 15:45 ET only, two entries per cycle, 3% target floor,
  5% stop, $30k/name, 4 committed slots, $120k gross, earnings gate, duplicate guard.
- A rejection or unknown outcome still ends entries, and no order is retried.

## Residual risks

- **Derivation error.** A mis-reconciled fill sum would move the daily floor. Mitigated by
  the three reconciliation conditions and the 15% sanity band; the retained $97,500 floor
  bounds the error to at most $2,500 of extra room above the fixed floor.
- **Forgotten prior hard halt.** Without persistence, a hard halt is inferred from state and
  history only. A halt that left no trace in either is undetectable; the fixed floors and
  the per-session loss check remain in force.
- **Token collisions.** Removal of hashing means duplicate detection is textual; the
  per-symbol daily cap and the exact-match check are the guards, as before.

## Next action

First run under 0035 is the 2026-11-19 15:45 ET cycle. Verify that `risk_state.state` is
`NORMAL`, `baseline_source` names the derived inputs, `RISK_STATE_MEMORY_NOTE` appears, and
that any entry uses the new token format. Record the closing NLV in
`logs/session/eod-nlv.jsonl` after the 16:00 ET close.
