# Demo — read-only walkthrough

Nine captures: five pages of the agents' own dashboard, built from the QCA Forward
cycle reports, the local ledger, and the broker reads captured before the 11-27
close, plus four QCA-side artifacts (the schedule run log, both cloud template
pages, and one live Guard cycle transcript).
Everything here is a snapshot of the competition account after the final session:
flat, all cash, **NLV $107,216.99**, `account_last4 9977`.

Open the PNGs in this folder at full size (the dashboard pages are 1440 px wide,
the QCA captures are native screen resolution). The same
read-only pages are served from this package by
`python3 -m tea.monitor --port 8765` -> `http://127.0.0.1:8765/`, which renders
`logs/session/portfolio-snapshot.json` and the local ledger; there is no live
broker connection behind them.

| File | Page | What it proves |
|---|---|---|
| `01-overview.png` | Overview | Final NLV and the 7-session curve; the read band states the verdict and the signal math |
| `02-trades.png` | Trades | All 9 round trips with order price, time, and P&L; the +$9,080 call carries the month |
| `03-strategy.png` | Strategy | 5 sleeves, 3 retained rails, and the sleeve-level live record |
| `04-audit.png` | Audit | 11 money decisions and the reason-code trail of the 205 Guard cycles |
| `05-automation.png` | Automation | Guard v17.20 / Scout v22, the archived schedule, and the 6 research briefs |
| `06-qca-ops.png` | QCA run log | The 259 scheduled Guard runs (99.2 % completed, ≈71 s average) and the 11-27 cycle-by-cycle actions behind the entry, holds and flatten |
| `07-qca-console.png` | Guard template | The live QCA Forward template page: the reusable core plus the generated run-spec section, as deployed |
| `08-scout-console.png` | Scout template | The research template on the same architecture — briefs only, no order tools |
| `09-guard-agent-execution-log.png` | Guard session | One real cycle as the cloud ran it: account list → market state → cash/position/order reconciliation → quotes → the agent's own reconciliation line, then idle |

The four QCA captures are screenshots of the live console, not dashboard renders.
In `09-guard-agent-execution-log.png` the account id is masked to last-4
(`"acc_id":"***9977"`) in all three tool rows — the same redaction this package
applies everywhere else.

## What worked

**One measured edge, sized properly, on the last day.** The dip sleeve is the only
backtested edge (+0.92 %/trade over 655 signals, 65.6 % win). It cannot reach a
double-digit return in one half session, so decision 0057 authorized one QQQ 0DTE
call on the 11-27 gap-fade, capped at $40,000 by the competition T&C. The entry
fired at the 10:30 ET look: **order 3082500**, 40 × `US.QQQ261127C638000` LIMIT
4.96, filled **4.88** (10:31:19 ET, token `qca-v7a-20261127-QQQ-1`). Exit at the
bid under **decision 0059** (`HUMAN_CLOSE`): **7.15** at 11:01 ET =
**+$9,080 (+46.5 %)** — the month's margin.
The day closed **+9.17 %**, the account **+7.22 %** since $100,000.

**Rails that fired live, not on paper.**
- 11-25 15:45 ET scheduled flatten: filled 10:01 ET, realized −$1.6 k, freed the book
  exactly as designed before the bear sleeve entered.
- 11-25 bear-fade put (§5e, decisions 0053/0054): **order 3080658**, 2 × QQQ 0DTE put
  @ 4.21; the 0.5×/2× ladder and the 11:16 ET bid exit (**order 3080926**, 8.61) took
  **+$880 (+104 %)** — the first live options round trip.
- 11-24 daily halt: new entries blocked for the rest of the session, so the 11-25
  open was taken flat instead of adding into the gap.
- T&C rail (0048/0049): every NOTIONAL computation clamps at `min($40,000, 40 % × NAV)`
  (`SIZE_REDUCED_BY_TC_CAP`). The 11-27 order's 40 contracts ≈ $19.5 k of premium
  stayed under the rail by design.

**The audit trail.** 205 Guard cycles, 581 tests, 60 numbered decision records, and a
deterministic token on every order. The audit page shows the reason-code trail that
reconstructed each of the outcomes below after the fact — including the ones we did
not want.

## What failed, and why

**1. The gate cost us the entry price, not the idea.** The fade line was
0.995 × session open = 642.2526; the 09:45–10:15 looks printed 640.02, 639.59,
637.49, 640.78 — **$0.098 below the line every time**. Decision 0058 moved the line
to 0.985 × (635.80) for the 10:30 look only, and the entry then filled at 642.155
spot with a 4.96 ask that had decayed to 4.36 two minutes later. Lesson: a
strict binary threshold plus a once-per-cycle look turns a design rail into a
coin flip; the four-look window was the right fix, and it should have been in v1.

**2. We sized for the downside, not the edge.** Decision 0057 allowed 80 contracts
at the $40k cap; we took 40. At the 10:47 ET peak the app marked **$110,293.50**;
the post-exit read at 11:16 ET printed **$107,214.78**. The gap is the take-profit
we never wrote: size was the only lever on the right tail, and loss-anchored sizing
cut it in half. This is the anti-pattern the post-mortem (decision 0060 notes, deck slide 6)
names explicitly.

**3. The top-up missed its gate by $0.43.** Decision 0055 sized a second put lot on
the QQQ-610.80 bounce gate. At the 11:30:38 ET cycle QQQ printed 611.23 — open —
then flickered to **610.775** exactly at the Guard's evaluation. No lot 2 token was
ever written. Expected cost of the conservatism: roughly $5.5–6 k against a ~$7 k
maximum, on a sleeve that had already banked +$880. A tolerance band and hysteresis
(measured in the same session, decision 0056 notes) would have taken it.

**4. The goal sleeve was the right shape, wrong time.** Decision 0056 (1 ×
`QQQ261125P624000` @ 2.65, **order 3081105**, 13:00 ET) stopped at 0.5× —
**order 3081132**, 1.29, 13:31 ET, **−$136 (−51 %)**. The afternoon bounce never
faded. The stop worked exactly as written; the entry window did not have a fade in
it. That is the honest cost of a one-shot.

**5. A human order we could not explain, caught in 9 minutes.** At 11:42 ET, 12
minutes after the scheduled flatten, an unexplained BUY 10 NVDA @ 148.76 (**order
3082627**, empty token, extended-hours type) appeared on the book. The Guard
halted new risk, refused the 11:45 sell (double-sell risk), then flattened it on
the 11:50:54 rail at 149.18 — **+$2.22** net. Precedence rule recorded in decision
0060: a scheduled flatten outranks provenance verification when the alternative is
carrying unverified exposure. The cost of the same-minute ambiguity was ~$1.6 k of
mark disagreement, not the trade.

**6. Evidence gaps we are not hiding.**
- The 11-27 official close is not archived; the dashboard uses the 12:50 ET cycle
  quote (646.02) and says so.
- The rank (#10) is a manual read of the Moomoo app leaderboard; there is no API. The
  screenshot of the ranking screen is not in this package.
- The local 16:20 ET EOD cron missed two slots (11-25, 11-26); those rows were
  reconstructed from the Guard's own broker reads at the 15:45/15:50 cycles and
  cross-checked against the ledger.

## What the demo does not show

- No video: this machine's screen capture of the in-app browser failed
  (`NATIVE_BROWSER_VIEWPORT_UNAVAILABLE`); these headless captures of the same
  local pages are the walkthrough instead.
- No live broker session: the competition account ••9977 was removed from the
  Moomoo paper roster after the 11-27 close (verified with two read-only probes,
  `ret_code 0`). The ••6810 practice account is available and flat, but the Guard
  template is bound to ••9977, so any re-run needs a new run spec — deployment and
  trading are off (`trading_enabled: false`, Forward schedule archived 11-27 15:51 ET).

## Provenance

- Orders and fills: `logs/decisions/` (36 of the 62 records ship in full; `INDEX.md` covers all),
  `/export/orders.csv` on that server (21 order rows) and
  `.../decisions.csv` (205 exported cycle rows); the packaged copies sit under
  `evidence/` at the package root.
- Guard cycle reports: `logs/session/qca-monitor.json`
  (205 cycles, captured 2026-11-27T17:00:31Z) and the broker snapshot
  `logs/session/portfolio-snapshot.json`.
- QCA Forward run export: `demo/qca-runs.json` (259 runs, pulled
  2026-11-30); deck p. 14 is rendered from it by build-time tooling that is not in this package.
  The console captures `demo/07-qca-console.png` and `demo/08-scout-console.png`
  are owner-supplied screenshots of the live QCA template pages, and
  `demo/09-guard-agent-execution-log.png` is the transcript tab of one scheduled
  Guard session on that template (30 Nov 2026).
- Daily NLV: `logs/session/eod-nlv.jsonl` (7 rows, final 107,216.99).
- Decisions 0053–0060: `logs/decisions/`; the narrative version is
  `deck/narrative-report.md` and slides 5–8 of `deck/competition-deck-submission.pptx`, both ship in this package.