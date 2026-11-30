# 16 — Historical Competition Plan — November 18, 2026

> **Historical planning record — superseded during the competition.**
> This document describes an earlier local-execution design, preliminary strategy
> constraints and submission plans. It is not current operating guidance or trading
> authorization. See the [repository README](../README.md) for the final QCA-native
> architecture and results, and the [reusable-agent guide](../agents/reusable/README.md)
> for Scout and Portfolio Guard setup.
>
> The original planning text below is preserved as historical evidence. Its “ACTIVE”
> status, approvals, options restrictions and execution instructions applied to that
> earlier plan, not the final implementation or any new run. Numerical and scheduling
> inconsistencies are retained as part of the original record.

## Original planning text

Status: ACTIVE. v4 dip recovery is approved (0019); every entry still needs a same-day
QCA Forward decision artifact. Owner: human approves and dispatches; host agent executes
and records evidence.

## 1. Where we actually stand

| Fact | State |
|---|---|
| Score weights | 25% risk-adjusted return · 30% Qoder+QCA usage · 30% strategy & risk design · 15% reusability/docs |
| Sessions left | Nov 19 · 20 · 23 · 24 · 25 · 27 (half-day, 13:00 ET close); Nov 26 closed. Nov 18 was also a competition session — we stayed flat in it |
| Ranking basis | Final ranking uses the regular-session close on Nov 27; final-day after-hours excluded |
| Account | Competition paper ••9977, $100,000, 0 positions, 0 fills as of Nov 18 11:35 ET |
| Runner | v4 dip recovery, approval 0019, entries 09:35–15:30 ET; each entry additionally gated by that day's QCA artifact |
| Decision desk | QCA Forward session `sess_00vvu3jent2bktykqtfw` (2026-11-18): NO_TRADE, return leg −4.76% |
| Measured edge | Small and in-sample: 25 entries 2020–2026, 77% winners, +1.35% mean, 9.4% max drawdown |
| Native broker stop | None. The 5% exit is polled; a gap can fill below it or leave the limit unfilled |

**Blunt read:** the rule is selective — at most one SPY position, entered only after a
confirmed dip, held up to five sessions. Return therefore depends on whether the dip
confirms this week and whether mean reversion follows. Design, QCA usage and
documentation are still the heavier 75% of the score, and they must be airtight.

## 2. The return problem, quantified

At `per_trade_usd 30,000` and `max_position_usd 35,000`, a v4 entry is ~41 shares near
730 (35% of equity). Stop risk is 5% ≈ $1,500 (1.5% of equity). Target is SMA(20),
roughly +3–4% from a dip close at these levels, so a winner is +$900 to +$1,300 after
fees and a loser is about −$1,500.

| Outcome this week | Account effect |
|---|---|
| No qualifying dip (rule stays flat) | 0%; a legitimate result for a selective rule |
| One winner at target | +0.9% to +1.3% |
| One stop-out | −1.5% |
| One winner + one stop-out | −0.2% to −0.6% net |

Realistic range for the remaining sessions is **−2% to +2%**, with the in-sample 77% hit
rate suggesting the upside skew. The honest deck statement: one trade, tightly capped,
with a documented edge that is small and not guaranteed.

Options stay off: the paper option path is unverified, there is no approval and no
allowlist revision, and an unverified sleeve would add execution risk to the 25% return
score without defensible evidence.

## 3. Strategy v4 — the trading rules (active)

Policy file: `config/competition_v4.json`. The intraday ORB family (and every
VWAP-reversion variant) measured negative on 39 real sessions (0008/0009) and is
benched, NOT QUALIFIED. v4 is a multi-session dip-recovery rule on SPY only:

1. **State.** 20-session return ≤ −5% and the last completed daily close below
   SMA(50). Today's unfinished bar is excluded; the state is evaluated on completed
   closes only.
2. **Entry.** Session after a qualifying close, LIMIT at the ask, 09:35–15:30 ET.
   Entry price = last completed close; deterministic proposal_id from
   `sha256("dip|SPY|<last daily ts>")`.
3. **Protection.** Stop exactly 5% below entry (floored to the cent), target = SMA(20)
   of daily closes, maximum 5 held sessions, flatten before the 2026-11-27 11:30 ET
   early close. No broker-native stop: exits are polled every session.
4. **Overnight.** Positions may carry overnight only under a signed run approval with
   `allow_overnight: true`; the day rollover re-checks that approval before carrying.
5. **Halts.** Kill switch, daily loss $2,500, drawdown $6,000, reconciliation and
   duplicate-order rails unchanged. Max 1 position, 10 orders/day, 1 entry/symbol/day.
6. **Sizing.** min(per-trade $30,000, SPY instrument cap $35,000) with 5% stop risk;
   ~48 shares at 730. Simulated account only.
7. **QCA decision gate.** Every v4 entry requires a decision artifact exported from
   a real Portfolio Guard Forward session (`tea/qca_decision.py`); the host re-validates
   the proposal deterministically and rejects missing, stale, foreign-template or
   mismatched artifacts (`QCA_DECISION_*`). Exits stay host-protective and do not
   require a session artifact.

Evidence (research, not a guarantee): 25 history entries 2020–2026, 77% winners with
the 5% stop, +1.35% mean per trade, 9.4% max drawdown; 5-session forward return after
a dip 65.8% up (n=120).

## 4. Risk and operations architecture

| Control | Value (`config/competition_v4.json`) | Notes |
|---|---|---|
| Per-trade budget | $30,000 | ~41 shares near 730; the $35,000 instrument cap binds first |
| Open stop-risk cap | $30,000 | 5% stop → ~$1,500 per full-size entry |
| Daily loss halt | $2,500 | Flatten and stop for the day |
| Drawdown halt | $6,000 | Stop the run, human review |
| Gross exposure | $35,000 | One position maximum |
| Orders/day | 10 | 1 entry per symbol per day |
| Stop mechanism | 5% LIMIT exit, polled | No broker-native stop; an overnight gap can fill below it or leave the limit unfilled |

**Every-session loop (owner: host agent):**
1. After the previous close, refresh `data/daily/US_SPY_1d.jsonl` from the Moomoo daily
   klines (`python3 -m tea.practice_cli v4-refresh-daily`; an unfinished session's bar is
   withheld), record the dip state (`v4-state`), and capture the 5-minute tape (`v4-tape`).
   The runner recomputes the dip state from completed closes only, so an unfinished bar
   can never qualify.
2. At ~09:36 ET compute the deterministic candidate
   (`python3 -m tea.practice_cli v4-candidate`). If it returns `NOT_IN_DIP_STATE`, log the
   skip and stop; that is a valid outcome.
3. Open a Portfolio Guard Forward session with the candidate and quote evidence. Scout
   returns market evidence; Guard validates the rules independently and emits ENTER or
   NO_TRADE with an ISO `decided_at_utc`.
4. Export `logs/session/<date>-qca-v4-decision-artifact.json` with the real session ID,
   template IDs and event IDs.
5. Start `tea.practice_cli v4-auto --approval logs/decisions/0019-... --qca-decision
   <artifact> --assume-paper-fees`. It re-prices at every poll and submits only if the
   artifact still matches: same proposal ID, same target, entry within 25 bps.
6. If a position is held overnight, a 09:25 ET protector run next session reconciles and
   re-registers the exit before new risk.
7. After the close: run `v4-refresh-daily` → `v4-state` → `v4-tape`, update the
   dashboard, and record the QCA session ID next to the fills.

## 5. Session-by-session plan (ET)

| Date | Run window | Plan |
|---|---|---|
| Nov 18 | session, no orders | Flat by design: readiness (baseline pin, templates, 0019) completed only after the close. QCA session `sess_00vvu3jent2bktykqtfw` returned NO_TRADE. Close tape captured |
| Nov 19 | 09:35–15:30 entries, 15:50 flat check | Dip confirms if the Nov 18 close is ≤ 734.43 (t-20 baseline 2026-10-21 = 773.09) and below SMA(50): candidate → QCA ENTER → first v4 entry |
| Nov 20 | 09:35–15:30 | Hold management or a new candidate only when flat; mid-point review after the close |
| Nov 23–25 | 09:35–15:30 | Continue polling exits; 5-session cap applies; no threshold loosening |
| Nov 26 | closed | Package draft, decision-log export, final replay |
| Nov 27 | entries to 12:30, flat 11:30 | Half-day; **final ranking at 13:00**; no overnight risk |
| Nov 28–29 | closed | Freeze results, sanitize the release, finalize deck |
| Nov 30 | — | Submission 23:59 SGT |

## 6. Go / no-go gates

- **G1 (Nov 18 close):** official close written into the daily file; dip state computed
  and recorded as confirmed or invalidated. Either result is acceptable evidence.
- **G2 (Nov 19 09:36):** candidate computed, QCA artifact exported, approval 0019 active,
  `v4-auto` starts cleanly. Any failure is a logged block, not a reason to bypass the gate.
- **G3 (Nov 20 close):** mid-point review. Zero entries is a legitimate outcome for a
  selective rule; report the state history rather than forcing a trade.
- **G4 (Nov 23):** any open position verified against the 5-session cap and the Nov 27
  flatten; options stay off (no approval, no allowlist revision).
- **G5 (Nov 27 11:30):** flat, reconciled, final equity recorded.
- **G6 (Nov 29):** deck, package and claims backed by session IDs and file evidence;
  secrets scan clean; `trading_enabled` false in the shipped config.

## 7. The other 75% — usage, design, docs

**Qoder + QCA (30%).** Evidence beats narrative:
- QCA is the decision desk, not decoration: each session runs a Portfolio Guard
  Forward session that delegates to Scout, pulls live Moomoo data, and ends with one
  decision object; the exported artifact (`logs/session/<date>-qca-v4-decision.json`)
  is the only thing that authorizes a host entry. Session ID, template versions and
  event IDs are recorded with the order.
- Daily Forward research session with the session ID recorded; no paid burst without
  approval; no unattended schedule.
- Evidence ledger: 2026-11-18 decision session `sess_00vvu3jent2bktykqtfw` → NO_TRADE
  (2.32 credits), artifact `logs/session/2026-11-18-qca-v4-decision-artifact.json`,
  record `logs/session/2026-11-18-qca-v4-decision.json`; deployed Guard v13 / Scout v14
  with hashes in `agents/snapshots/manifest.json`. A 21-close baseline ambiguity the
  Guard flagged was fixed by pinning the t−20 definition in config and both prompts.
- Dashboard: refresh `sites/portfolio-control-room` from the ledger after each close
  (competition scope only), showing the QCA session ID, host run ID and fills.
- Skill versions pinned in `agents/snapshots/manifest.json`; keep the uploaded ZIPs
  and the tool-call evidence from the readiness audit.
- Channels: Slack stays deferred (decided 2026-11-18); record it as a deliberate
  choice, not a gap.

**Strategy & risk design (30%).**
- One-page rule sheet with invalidation per rule (§3), the guard chain order, the
  rejection-reason taxonomy from the runner logs, and the reconciliation record.
- Qualification replay on 20 captured sessions + the Nov 18–27 live tapes, reporting
  trade count, avg R, hit rate, max DD, and multiple-testing disclosure (how many
  variants were tried before the chosen one).
- A "what failed" section: gap-fade days, NVDA event, fee assumptions, fill model.

**Reusability & docs (15%).**
- README quickstart verified from a clean checkout; package layout documented;
  offline suite (409 tests) as the reproducible proof; runbook for one full day.

## 8. Submission package (30 Nov)

| Artifact | Plan |
|---|---|
| Qoder-generated deck | Presentations skill, 10–12 slides: thesis, rules, risk rails, QCA usage with IDs, results, failures, limits, reproducibility |
| Runnable package | One curated deliverable folder, self-contained and judge-runnable, no account IDs/credentials; `trading_enabled` false |
| Decision log | Export 0005/0012/0016/0017/0018/0019/0020 + every QCA session artifact and run ID |
| Results | Daily reports + final equity, paper fills labeled as paper, fees marked estimated |
| Demo | 3–5 min walkthrough of runner → order → recon → dashboard |
| Limitations | Sample size, no proven edge, structural risk cap, unverified option path, no native stop |

## 9. Decisions locked and still open

**Locked:** SPY-only v4 dip recovery; `hold_overnight: true` with the state pinned in
`config/competition_v4.json`, a 09:25 protector run and a 35% size cap; options off
(no approval and no allowlist revision); no Slack channel (deferred 2026-11-18);
one window approval (0019, Nov 19–27) instead of per-order ceremony; every entry needs
that day's QCA decision artifact; QCA decision-session credits are pre-approved on any
day a candidate exists (human, 2026-11-18).

**Closed 2026-11-18:** the human authorized standing dispatch and autonomous
monitoring (0020): the host starts the runner on any candidate day inside the 0019
window without a per-day naming, spends QCA credits for the decision session, and may
de-risk (skip, cut, exit, halt) on news or conditions. Risk-increasing changes remain
prohibited — limits, stop, target, universe and entry window are frozen for the window.

**Open:** none blocking. The daily loop runs itself; the human receives the fill and
halt reports.

## 10. What we will not do

- No parameter sweep or mid-session tuning to chase a number.
- No size increase after losses; no averaging down; no re-entry loops.
- No ranking or return claims from shadow/test data.
- No presenting estimated fees, hypothetical fills, or cloud-configured-but-unverified
  capabilities as verified facts.
