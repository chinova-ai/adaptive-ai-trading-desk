# 09 — Prioritized Plan Mapped to Judging Criteria

> Historical document: written 2026-11-17 before the campaign ran. The statuses
> below ("runtime blocked", "135 tests", "spec (not built)") are the plan of that
> day, not the final state. For final results and submission evidence, see the
> [repository README](../README.md) and [demo walkthrough](../demo/demo.md).
> The [November 18 competition plan](16-competition-playbook.md) is also historical,
> not a source of final results or current operating guidance.

## Score model we are building against

| Criterion | Weight | How we earn it | Current coverage |
|---|---|---|---|
| Risk-adjusted return | 25% | Few trades, hard loss caps, flat nights, regime gating | Risk engine + config done; edge unproven |
| Qoder + QCA usage | 30% | QCA Forward Mode cron runtime, 3 agent team + research workflow, schemas, skills, decision logs | Team designed + tested; runtime blocked |
| Strategy & risk design | 30% | Testable rules, invalidation, reconciliation, guard chain, contract validation | Implemented + 135 tests |
| Reusability & docs | 15% | Package, configs, runbook, ADRs, offline suite | Strong; dashboard pending |

## Priority order (highest expected score per hour)

### P0 — Unblock the data plane (done 2026-11-17)
1. ~~Complete Moomoo OAuth; install `moomoo-skill` and QCA plugin.~~ Done in
   Desktop; reads and paper orders verified.
2. ~~Run `docs/03` smoke tests; record tool names and entitlements.~~ Quotes,
   account/position/order reads verified; history depth/rate probes remain.
3. ~~Verify `paper_test` and the competition account separately.~~ Both
   verified; order path exercised on both.
4. Apply the remaining P0 fix from `docs/11` §5: **fee model** (confirmed
   ~1.99 USD per 1-share SPY round trip) and partial-fill handling. Early-close
   calendar done 2026-11-17.

*Why first:* nothing else can be validated without data, and 55% of the score
depends on actually trading well and demonstrating it.

### P1 — Prove the order path (done 2026-11-17)
4. ~~Execute the approved lifecycle drill (M4) on `paper_test` only.~~ PASS;
   competition path also verified with a canceled passive order.
5. ~~Fix whatever the real connector disagrees with.~~ Status codes mapped
   (2=resting, 4=filled, 5=canceled); fee drift recorded.
6. ~~Re-run the suite after any adapter change.~~ 135 tests pass.

*Why:* a wrong order path can lose the competition on day one. Also a strong
"risk design" artifact.

### P2 — Provision QCA Forward Mode (session 2–3)
7. Register cloud runtime + PAT; bind connector; write `environment_id`.
8. Bind the five cron jobs from `config/runtime.json` (a1 ×2, a2, a3 ×2).
9. Run one scheduled read-only job (a1 or a3); confirm the cloud run record.
   Enable a2 only after the lifecycle drill is approved and `trading_enabled` is
   flipped by the human.

*Why:* 30% criterion, and cron-based runs produce the cleanest audit evidence.

### P3 — Validate the strategies on real history (session 3)
10. Pull ≥ 20 sessions of 5-min bars into `data/raw/`.
11. Replay S1 and S2 with the acceptance thresholds in `docs/05` §7.
12. Decide: trade both, one, or none. Record in `logs/decisions/`.

*Why:* refusing to trade an unvalidated strategy is itself a risk-design win.

### P4 — Shadow sessions (sessions 3–4)
13. Run A1→A2 in dry-run (`trading_enabled=false`). Compare decisions to a
    manual read of the tape.
14. Fix false positives/negatives before risking score.

### P5 — Scored sessions with graduated size (sessions 5–8)
15. Session 5: 2 positions max, half notional cap. Session 6+: full config size.
16. Daily A3 report; weekly review; no rule changes mid-session.

### P6 — Submission package (deadline 30 Nov 2026, 11:59 PM SGT)
17. Daily reports, decision log, architecture diagram, test output, demo video,
    and a Qoder-generated deck (built with the Presentations skill).
18. Honest limitations section (tiny sample, paper fills, fee drag).
19. 8 Dec finals deck only if shortlisted (top 10).

## Concrete next 90 minutes

1. **User:** restart Qoder and complete Moomoo OAuth (5 min).
2. **Agent:** on a fresh session, enumerate Moomoo tools and run Q1–Q4.
3. **Agent:** fill `docs/02` evidence table for `paper_test`.
4. **Agent:** present the lifecycle drill for approval; do not execute.
5. **User:** confirm which account is the competition account.

## Monitoring dashboard — spec (not built)

Purpose: one screen the judge can read. Static HTML generated from files, no
server, no extra dependency.

Panels:
1. **Header**: date, runtime (QCA/local), `trading_enabled`, account alias + redacted id.
2. **Session**: regime, OR/ATR ratio, active strategy, quote age max.
3. **Positions**: symbol, qty, avg price, market price, unrealized P&L, stop.
4. **Orders**: time, symbol, side, qty, limit, status, fill, reason code.
5. **Risk**: day P&L %, drawdown %, orders used/20, halts active.
6. **Reconciliation**: clean/mismatch, last run time.
7. **Audit tail**: last 20 JSONL events.

Data sources: `logs/audit/<date>.jsonl`, `logs/session/<date>-brief.json`,
`logs/session/<date>-recon.json`, a positions snapshot.

Acceptance: renders offline from a fixture, matches audit line count, shows
`UNVERIFIED` instead of guessing when a file is missing.

## What we deliberately do not do

- No parameter sweep to chase a backtest number (overfitting, and weak on
  "risk design").
- No shorting/leverage to amplify a 25%-weighted return at the cost of the 30%
  risk-design score.
- No claims of edge from synthetic data.
