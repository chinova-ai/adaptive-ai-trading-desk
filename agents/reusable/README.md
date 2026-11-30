# Reusable agents — core + spec

The competition shipped two hand-written prompts in which the entire run lived in prose: the
Guard carried seven sleeves, nine session dates, seventeen decision numbers and the
final-session floors; the Scout carried the ten-symbol universe, event windows and a budget
line. Both are safe but spent — the Guard's last entry window closed on 2026-11-27, and the
Scout's spec expires with the campaign. Neither was reusable in the sense that matters: a new
run meant rewriting the file.

This directory separates each agent into two halves.

| File | Holds | Changes per run |
|---|---|---|
| [`guard_core.md`](guard_core.md) | role, cycle order, gate order, protection-state math, sleeve procedures, abort codes, report contract, deploy discipline | no |
| [`run_spec.schema.json`](run_spec.schema.json) | the shape of a run: account, validity window, tool binding, universe, rails, strategy screen, sleeves | no |
| [`runs/competition-2026-11-18.json`](runs/competition-2026-11-18.json) | the whole seven-session Guard campaign as data | **yes** |
| [`scout_core.md`](scout_core.md) | research-only authority, brief procedure and ordering, evidence standard, output contract, budget discipline | no |
| [`research_spec.schema.json`](research_spec.schema.json) | the shape of a research run: account context, universe, cadence, event types, budgets, tool binding, brief contract | no |
| [`runs/competition-research-2026-11-18.json`](runs/competition-research-2026-11-18.json) | the campaign's research brief as data | **yes** |

The joins are `tea/runspec.py` and `tea/scoutspec.py`. Each validates its spec (offline,
dependency-free JSON-schema keyword subset plus run invariants), renders it as a canonical
§0 block and substitutes that block at the core's single marker. The deployed prompt is a
pure function of two reviewable inputs:

```bash
python3 -m tea.runspec  validate agents/reusable/runs/competition-2026-11-18.json
python3 -m tea.runspec  render --spec agents/reusable/runs/<run>.json --out /tmp/guard_<run>.md --show-hash
python3 -m tea.scoutspec validate agents/reusable/runs/competition-research-2026-11-18.json
python3 -m tea.scoutspec render --spec agents/reusable/runs/<run>.json --out /tmp/scout_<run>.md --show-hash
```

Same inputs, same bytes, same sha256 — which is what makes the deploy reproducible and a new
campaign one data file instead of a rewrite.

`tests/test_reusable_guard.py` and `tests/test_scout_spec.py` enforce the split: **no calendar
date, decision number, universe symbol, broker tool name or contract series may appear in a
core** (`CoreCarriesNoInstanceData` in each). If one does, the abstraction has leaked and the
next run is a rewrite again.

## Running a new session

1. Copy a spec and edit it. Nothing is inferred: account identity (redacted to last-4),
   `valid_from` / `valid_to`, the universe, every rail, and one row per sleeve with its
   window, trigger, size, stop, exit ladder, hard close and `max_loss_usd`. For research:
   universe, cycles, fast-mode cycle, verdicts, event types with their lookback windows,
   budgets and the enabled tools.
2. Write a decision record in `logs/decisions/` and reference it from the spec.
3. Render and run the mandatory gates:
   ```bash
   python3 -m tea.runspec render --spec <run>.json --out /tmp/guard_<run>.md --show-hash
   python3 -m unittest tests.test_tc_compliance
   python3 -m unittest tests.test_reusable_guard
   python3 -m unittest tests.test_scout_spec
   ```
4. Deploy the rendered file, record the `sha256` readback, and note the hash in the decision
   record. Never deploy a core itself — it has no run bound in.

No part of step 1 touches a core. That is the whole point.

## What the Guard spec enforces mechanically

- Every sleeve window must sit inside the run's validity window, and every stop must name
  exactly one trigger.
- Every sleeve with an option leg must declare `never_hold_into_expiry` and a hard close;
  the exit ladder must sum to 100% and end at or before that close. An unfilled ITM 0DTE
  settles into 100 shares per contract, and paper auto-exercise is an unverified fact — so
  the ladder has to leave nothing to settle.
- Every option sleeve must state whether `max_loss_usd` measures premium paid, the
  stop-bounded loss, or full assignment exposure. Three sleeves in this campaign differ, and
  conflating them is how a floor gets described as protection when it sits below the
  position's worst case.
- A `floor_override` must leave a buffer at least as large as the largest sleeve's maximum
  loss. On 2026-11-27 the $58,000 / $56,000 floors sat $42,000 and $44,000 below the $100,000
  start while the call sleeve could lose $40,000 of premium — so those floors are anomaly
  trips, not protection for that trade. The arithmetic is asserted, not narrated.
- **Adding to a position is never inferred.** A sleeve opens once unless `size.adds` names
  each additional lot with its own decision (0055 was the only such lot in this campaign).
- The 0048 T&C cap is a rendered rail, not a paragraph: `min($40,000, 0.40 × net assets)`
  with `SIZE_REDUCED_BY_TC_CAP`, checked in `tests/test_reusable_guard.py` on the render as
  well as on the frozen artifact in `tests/test_tc_compliance.py`.

## What the research spec enforces mechanically

- Research scope may exceed execution scope — but only through
  `research_only_priorities`, which the validator refuses to see inside `universe` (FUTU is
  a standing research name, never a tradable one).
- Fast mode must name a cycle the run actually has; a fast path on a cycle that never fires
  is a silent downgrade.
- Event types are data: code, window, unit (New York sessions or calendar days), whether
  ETFs may report it, and one sentence of criterion. The reaction-percentage procedure lives
  in the core because it is the same for every event.
- Budgets are numbers, not prose: tool calls, news calls, positioning calls and per-symbol
  cap, target seconds, word cap, evidence cap, opportunity-assignment cap.

## What stays in the cores because it was expensive to learn

- The derived prior-close baseline, since no broker tool returns prior-close equity.
- Exits before entries, and reconcile-before-mutate, with no concurrent submissions.
- The fixed gate order with one abort code per gate.
- "A block is a finding, not an obstacle" and the one bounded same-cycle retry.
- In research: verdicts before analysis, gaps instead of guesses, verbatim timestamps with no
  clock arithmetic, and `NOT_AUTHORIZED` in every brief.
- The deploy lane: T&C test, then the suites, then human approval, then byte-exact readback,
  then a decision record.
