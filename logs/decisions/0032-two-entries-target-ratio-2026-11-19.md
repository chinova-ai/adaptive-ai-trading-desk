# 0032 — Two dip entries per cycle and a 3% minimum target ratio

Status: **approved by the user; deployed 2026-11-19T17:11:21Z**
Date: 2026-11-19 (ET)
Author: host (Qoder Desktop), on user instruction

## Decision

Two changes to the dip sleeve, both inside the existing §4 limits, adopted after the
win-vs-comply review of the remaining four entry cycles:

1. **Two dip entries per cycle.** In each 15:45 ET cycle the Guard walks the ranked
   survivor list and may enter the first name the duplicate guard clears and then a second,
   each only after the previous entry is confirmed, reconciled and reserved. It still stops
   at 4 positions or $120,000 gross. A rejection, unknown outcome or blocked reconciliation
   ends entries for the cycle.
2. **Minimum target ratio 3%.** A dip entry requires `target >= entry * 1.03` in addition
   to `stop < entry < target`. A target that clears entry but offers less than 3% is refused
   with `TARGET_TOO_CLOSE`; the Guard moves to the next ranked name rather than taking the
   thin trade.

The user also reviewed a third proposed change — lowering the $2,500 daily loss halt to
3.5% of equity — and **did not select it**. The halt stays at $2,500.

## What this does and does not change

| Unchanged | Changed |
|---|---|
| 10-symbol universe; ETF −5% / equity −7% dip thresholds; close < SMA50 | up to **two** dip entries per 15:45 cycle |
| $30,000 per-trade / $30,000 per-symbol tier / $120,000 gross / 4 positions / 170 shares | entry refused when `target < entry * 1.03` (`TARGET_TOO_CLOSE`) |
| 5% stop floored to the cent; LIMIT-only at the ask; target = SMA20 incl. provisional close | — |
| $2,500 daily halt, $97,500 floor, $94,000 hard halt; duplicate guard; no-retry rule | — |
| Scout equity earnings gate, liquidity and freshness gates, 15:45 ET single entry window | — |
| Event sleeve caps and windows (decision 0024); event stop/target `entry × 1.03` | — |
| §4b lift of `NEW_ENTRIES_BLOCKED_CALCULATION` through 2026-11-27 (decision 0031) | — |
| `trading_enabled` stays false for the local runner | — |

It cannot widen exposure, add a symbol, raise a cap, change a threshold or authorize any
order the pre-existing rules would reject. The second entry consumes the same per-symbol,
gross and slot caps as the first.

## Basis

- Human approved two dip entries per cycle and a minimum target ratio of 3% on
  2026-11-19 before the 15:45 ET cycle; the daily-halt change was not approved.
- The rules review addressed the limited remaining entry cycles (Nov 20, 23, 24,
  25; Nov 26 closed; Nov 27 half-day), 3 open slots and $17.7k deployed, while
  GOOGL-class trades risked 5% to make 1.3%.
- All agent prompt changes are made locally in Qoder and then deployed to QCA; only the
  Guard prompt changed. Scout is untouched.

## Deployment

- Template `tmpl_e1df20be730c42d7e13af735`; `system` sent inline from
  `agents/prompts/portfolio_guard_p0.txt` (41,822 chars).
- Readback at 2026-11-19T17:11Z: `updated_at` 2026-11-20T01:11:21+08:00; two-entry rank
  clause, `target >= entry * 1.03`, `TARGET_TOO_CLOSE`, the `entries` report field and the
  §5b "symbol entered today"/"after the dip entries" wording all present; non-system
  configuration identical to the 0031 snapshot (3 pinned skills, moomoo MCP, 14 tools,
  Read-only built-in, Scout+self coordinator, vault, environment, model).
- Snapshot: `agents/snapshots/2026-11-19-guard-after-0032.json`; manifest updated.
- `python3 -m unittest tests.test_qca_p0_patch -v` — all tests pass.
- Scout prompt and template untouched.

## Residual risks

- **Second entry in the same minute.** Both entries are evaluated on the same provisional
  bars; a market-wide fade after 15:45 hits both. Slots remain capped at 4 and the book
  stays one-factor long beta.
- **3% target is a floor, not a forecast.** A passing trade can still stop out at −5% for a
  −3% target on the book; the ratio only removes the structurally negative trades.
- **Distance to target already partly spent.** The screen buys names below SMA50 whose
  target is SMA20; some deep dips give >10% to target, others barely 1%. The new rule makes
  that visible per candidate instead of forcing an entry.
- **Guard arithmetic is model arithmetic** (decision 0031): inputs are recorded per entry
  so a wrong target is auditable after the fact; there is no independent verifier after
  2026-11-19.
- **Date-bounded lift.** The 0031 lift still expires at the 2026-11-27 close and needs an
  explicit restore after that.

## Next action

Observe the next 15:45 ET cycle: confirm each entry's `target >= entry * 1.03`, that at
most two entries were submitted, that each was confirmed and reconciled before the second,
and that the `entries` array is present in the report. On any mismatch, no further entry and
the cycle's findings are reported.
