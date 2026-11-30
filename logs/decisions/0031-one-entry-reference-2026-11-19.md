# 0031 — Dip entries unblocked through 2026-11-27 under the existing formulas

Status: **approved by the user; deployed 2026-11-19T16:56:30Z**
Date: 2026-11-19 (ET)
Author: host (Qoder Desktop), on user instruction

## Decision

`NEW_ENTRIES_BLOCKED_CALCULATION` (§4b, decision 0030) is lifted **for new dip entries
only**, from this deployment through the close of the 2026-11-27 session, and for no other
purpose. It returns after that close.

No cloud calculator is built or required. The Guard computes ret20, SMA50 and SMA20 with
the §5 formulas directly on the bars it retrieves, and records the inputs with every value:
symbol, raw adjustment, ordered dated closes, excluded current bar, provisional input,
formula version and exact output. An underivable value is `null` + `CALCULATION_UNVERIFIED`,
never an estimate and never a market-order fallback.

Today's 15:45 ET cycle additionally carries a host cross-check for two symbols only;
a computed trigger, gate or target that differs means `CALCULATION_MISMATCH` and no entry.
The cross-check expires at the 2026-11-19 close and is not carried forward.

## What this does and does not change

| Unchanged | Changed |
|---|---|
| 10-symbol universe; ETF −5% / equity −7% dip thresholds; close < SMA50 | §4b no longer blocks new **dip** entries before the 2026-11-27 close |
| $30,000 per-trade / $30,000 per-symbol tier / $120,000 gross / 4 positions / 170 shares | — |
| 5% stop floored to the cent, LIMIT-only at the ask, target = SMA20 incl. provisional close | — |
| $2,500 daily halt, $97,500 floor, $94,000 hard halt; duplicate guard; no-retry rule | — |
| Scout equity earnings gate, liquidity and freshness gates, 15:45 ET single entry window | — |
| Event sleeve caps and windows (decision 0024) | — |
| `trading_enabled` stays false for the local runner | — |

It cannot widen exposure, add a symbol, raise a cap, change a threshold or authorize any
order the pre-existing rules would reject. A value the Guard cannot derive blocks that
order.

## Basis

- Human authorization, 2026-11-19: remove
  `NEW_ENTRIES_BLOCKED_CALCULATION` for new dip entries for the remaining competition
  sessions, same unchanged rails.
- Earlier same day, human approval retained the existing calculation methods; the Guard uses the §5 formulas already in the prompt.
- QCA remains the primary execution plane (decision 0021); standing dispatch 0019/0020 and
  all risk rails remain in force.

## Inputs and verification

`Moomoo quote_cur_kline`, `ktype: 2`, `num: 60`, `autype: 0` (raw, unadjusted), completed
closes through 2026-11-18. Generator: `tea/cycle_ref_20261119.py`. Enumerated band table:
`logs/session/2026-11-19-guard-reference.txt` (host evidence only, not deployed).

Anchor check: the generator reproduces `qqq-reference-0030` exactly — last close 659.51 at
20261118, last-20 window from 20261022, integer-cent sum 13725.99, SMA20 686.2995.

Cross-check embedded for the 2026-11-19 cycle:

| Symbol | close[-19] base | ret20 trigger | SMA50 gate | SMA20 target |
|---|---|---|---|---|
| US.NVDA | 210.96 (20261023) | ≤ 196.19 | < 210.1388 (49-close sum 1029680) | 186.10 at 153.45 |
| US.GOOGL | 320.21 (20261023) | ≤ 297.79 | < 324.8076 (49-close sum 1591557) | 293.02 at 289.18 |

Screen at fetch (~11:40 ET): NVDA rank 1 (153.445, ret20 −27.69%), GOOGL rank 2 (289.175,
−10.81%); QQQ excluded as already held; the other seven not near their triggers.

## Deployment

- Template `tmpl_e1df20be730c42d7e13af735`; `system` sent inline from
  `agents/prompts/portfolio_guard_p0.txt`.
- Readback at 2026-11-19T16:56Z: all 0031 markers present; non-system configuration
  identical to the 0030 snapshot (3 pinned skills, moomoo MCP, 14 tools, Read-only built-in,
  Scout+self coordinator, vault, environment, model).
- Snapshot: `agents/snapshots/2026-11-19-guard-after-0031.json`; manifest updated.
- `python3 -m unittest tests.test_qca_p0_patch -v` — 8/8 pass.
- Scout prompt and template untouched.

## Residual risks

- **Guard arithmetic is model arithmetic.** The §5 formulas are instruction text, not code.
  Today's cross-check bounds two symbols once; after today there is no independent verifier,
  so a miscomputed SMA50 or SMA20 would show as a wrong decision, not an error. The prompt
  requires recorded inputs so the report is auditable after the fact.
- **Cross-check is today-only.** NVDA or GOOGL outside the stated trigger/gate means no entry
  with `CALCULATION_MISMATCH`; it does not fall back to another symbol.
- **NVDA earnings.** NVDA still passes the Scout gate; if earnings fall inside 10 calendar
  days the cycle rejects `EARNINGS_IN_WINDOW` and moves to GOOGL.
- **Date-bounded lift.** The prompt states the block returns after the 2026-11-27 close, but
  enforcement is the Guard reading the date. A deploy on or after 2026-11-28 should restore
  the unconditional block explicitly.
- **One-sided risk.** Long-only beta; a concurrent QQQ position keeps the book one factor.

## Next action

Observe the 2026-11-19 15:45 ET cycle report: confirm the computed values against the
cross-check, that inputs were recorded, and that any entry is one $30k dip name with a 5%
stop. On failure, no entry and the containment block stays in force for the rest of the
window.
