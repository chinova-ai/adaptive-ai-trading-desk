# 0006 — APPROVED LIFECYCLE DRILL (paper_test) + competition order-path check

- UTC: 2026-11-17T15:48:25Z (10:48 ET)
- Approval source: human operator selected "Wire adapter + full drill" in the
  Qoder Desktop session. The agent executes; it did not approve itself.
- Approval phrase: **APPROVED LIFECYCLE DRILL**

## Scope

| Item | Value |
|---|---|
| Drill account | alias `paper_test`, `***6810`, label `US Margin Account [Paper Trading]` |
| Verification account | alias `competition`, `***9977`, label `Moomoo x Qoder AI Paper Trading Agent Challenge` |
| Instrument | `SPY` only |
| Quantity | 1 share per order |
| Order bound | ≤ 5 broker orders on `paper_test`; 1 passive order on `competition` |
| Order type | LIMIT only; `order_trade_time_type=1` (intraday only) |
| Window | 2026-11-17 10:00–15:00 ET (drill); competition check immediately after |
| Strategy tag | `lifecycle_drill` |
| `trading_enabled` | `true` **only** for this window; revert to `false` immediately after |

`paper_test` and `competition` are distinct accounts and are not mixed.

## Procedure

Execute `docs/04-paper-lifecycle-test.md` cases L1–L6, L8–L10 on `paper_test`;
L7 is skipped because it requires 2 shares and the approved bound is 1 share.
Then place one passive 1-share SPY LIMIT on `competition`, confirm it rests,
cancel it, and reconcile to zero.

## Abort criteria

Any status outside the allowed state machine, any position/cash mismatch, any
duplicate broker order, quote age > 120 s, connection loss, or two consecutive
rejections: stop, flatten with a marketable limit, revert `trading_enabled`, and
escalate.

## Sign-off

- [x] Approval phrase present
- [x] Drill L1–L6 and L8–L10 PASS; L7 skipped (1-share bound) — evidence:
  `logs/drill/lifecycle-20261117-a/`, `logs/audit/`
- [x] Competition order-path check PASS (`logs/drill/competition-path-20261117-a/`)
- [x] `trading_enabled` reset to `false` after the drill
