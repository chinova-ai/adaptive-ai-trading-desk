---
name: research-harness
description: Run pre-registered rule studies on local daily bars and emit a research_proposal artifact for the execution side. Use when proposing, measuring, re-checking, or handing off a strategy change. Research only - never places, modifies or cancels an order, and never edits a live rail.
---

# Research Harness

One measured answer to "should we change the rule?" — declared before the run,
reproducible afterwards, and structurally unable to trade.

The execution side (Portfolio Guard) never reads this output. A proposal is
input to a human decision in `logs/decisions/`, and only that decision changes
a rail.

## When to use

- A rule change is proposed and needs a number, not an opinion.
- A past claim needs re-checking before it goes into a deck or a report.
- The competition window is over and a new sleeve needs a first measurement.

Do **not** use it to search for a rule that fits: a study chosen after seeing
the results is fitted, and the artifact records that it was in-sample.

## Steps

1. **Declare the rule first.** Write a spec (or copy a preset) with `family`,
   `universe`, and explicit `params`. `normalise` rejects unknown keys so a typo
   cannot silently become a default.
2. **Run it.**
   ```bash
   python3 -m tea.research_harness --list
   python3 -m tea.research_harness --preset dip_base_daily_halt \
       --out logs/session/$(date +%F)-dip_base_daily_halt.json
   ```
   The output records the normalised spec verbatim, the sample window, a
   `data_sha256` over the bars used, all trades, and mandatory caveats.
3. **Read the window block, not the headline.** For a six-session contest the
   decision inputs are `window_mean_pct`, `window_worst_pct`, `window_best_pct`
   and `window_positive_pct` on `window_sessions: 6`. A high total return with
   a worse six-session tail is not an improvement for this use.
4. **Emit the handoff artifact.**
   ```bash
   python3 -m tea.research_harness --preset dip_base_daily_halt --emit-proposal
   ```
   Writes `logs/session/<date>-research-proposal-<study_id>.json`, validated
   against `agents/contracts/research_proposal.schema.json` by
   `tea.contracts.check_research_proposal`.
5. **Verify, do not trust.** Anyone can re-run the artifact against the bars:
   ```bash
   python3 -m tea.research_harness --verify logs/session/<...>-research-proposal-<id>.json
   ```
   It recomputes from `study_spec`, re-hashes the bars and compares the full
   result block. Anything different is `DATA_CHANGED` or `PROPOSAL_ID_MISMATCH`.

## The handoff contract

`research_proposal` (schema in `agents/contracts/`) carries:

| Field | Meaning |
|---|---|
| `authority` | always `NONE`; no field in this artifact can authorize an order |
| `broker_writes` | always `0`; a study that reached a broker is not research |
| `study_spec` | the exact normalised rule, so the artifact is self-verifying |
| `data_sha256` | hash of the bar files used |
| `results` | per-trade stats plus the six-session window distribution |
| `caveats` | at least three, emitted by the harness itself |
| `recommendation` | `KEEP_CURRENT`, `PROPOSE_CHANGE`, or `REJECT` |
| `requested_change` | only with `PROPOSE_CHANGE`, and `requires_human_decision` is fixed `true` |

A `PROPOSE_CHANGE` proposal is a request for a decision, never the decision.
The execution agent must refuse a proposal as order input, and the Guard's
rails change only through a numbered decision record.

## Families and presets

| Preset | Family | What it measures |
|---|---|---|
| `dip_base_daily_halt` | dip_recovery | deployed dip sleeve, halt = prior close − $2,500 (approved wording) |
| `dip_base_absolute_halt` | dip_recovery | same, halt = absolute $97,500 floor (prompt wording) |
| `dip_trend_daily_halt` | dip_recovery | dip plus "SPY above its SMA(50)" entry gate |
| `trend_spy_sma200` | trend_follow | long SPY above SMA(200) |
| `trend_qqq_sma50` | trend_follow | faster trend variant, kept for comparison |

`dip_base_absolute_halt` sets `decompose_overnight: true`, which splits each
trade into its close→open and open→close legs.

## Fill model (fixed, stated per artifact)

Entry at the signal close + `slippage_bps`, stop checked before target, a gap
through a stop fills at the open, exit at the level or at the close on the hold
cap, $0.99 per order plus $0.000166 per share sold. A live stop polled every 15
minutes can fill worse; that is caveat two, not a modelling option to tune.

## Rules

- Offline only: reads `data/daily/US_<SYM>_1d.jsonl`, contacts nothing.
- Never edit `config/`, `agents/snapshots/`, a decision record, or a live
  template from this skill. If a study argues for a change, write the proposal
  and stop.
- Never drop a caveat because it weakens the pitch. The harness emits five
  fixed ones; extra caveats are additions, not replacements.
- A `REJECT` is a useful result. It closes a question.
- Re-run the reference check before quoting a number that has already been
  reported: `python3 -m unittest tests.test_research_harness`.

## Reference outputs

`reference/<preset>.json` holds the committed result block and bar hash. The
test compares against it only while the bars still end on the reference date, so
a data refresh shows up as a skip rather than a false failure.
