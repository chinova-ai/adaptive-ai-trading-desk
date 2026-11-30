# Qoder Repository Guidance

These instructions guide Qoder and other coding agents working in this repository.
They do not deploy agents or grant broker permissions.

## Scope

These rules and the code they govern were written for one event — the Moomoo × Qoder paper-trading
challenge (18–27 November 2026) — and every rail, threshold and decision record here is sized to
that $100,000 simulated book. Forking and reusing them elsewhere is welcome, and that
responsibility transfers with them: re-derive the limits for your own venue, jurisdiction, broker
terms and capital before anything you run can place an order. Nothing in this repo is investment
advice, or a system built or certified for real-money trading.

## Current authority and architecture

The competition has ended. Decisions 0019/0020 and other competition approvals are
historical evidence, not current authorization. Opening, cloning, reviewing or testing
this repository grants no permission to place orders, start paid QCA runs, enable
schedules or deploy agents. Those actions require fresh, explicit human authorization
for the specific scope; a paper-trading run must also have a new decision record.

The solution uses QCA-native Scout and Portfolio Guard execution with Moomoo MCP
(the execution-plane decision is recorded in historical decision 0021).
Local Python utilities support agent engineering, quantitative research, testing and
reproducibility. Earlier local-runner and fallback descriptions are historical designs,
not instructions to activate local trading.

## Repository work

- Read `README.md` for the submission overview, then `agents/reusable/README.md`
  for reusable Scout/Guard setup. Consult historical decisions only as needed.
- Preserve historical prompts, deployment snapshots, hashes, fills and performance
  evidence. Do not rewrite past results to match later implementations.
- Label post-competition work separately; never attribute it to historical returns.
- Do not modify strategies, risk policies, agent prompts or QCA configurations as part
  of documentation cleanup. Such changes require a separately authorized task.
- Run relevant offline tests for implementation changes. Full suite, from the repository
  root: `python3 -B -m unittest discover -s tests -q`. Test success is not evidence of
  cloud deployment, broker acceptance or profitable trading. For documentation-only
  changes, check references and `git diff --check`.

## Hard constraints

- **Never** place, modify or cancel an order from a repository-maintenance task.
  Separately authorized paper execution belongs to QCA Portfolio Guard under the
  approved run scope, verified account and enabled sim-trade tool restrictions.
- **Never** trade an account where `accounts.json → accounts.<key>.simulated != true`.
- **Never** trade a symbol absent from `config/instruments.json`.
- **Never** use market orders; LIMIT only, with a price.
- **Never** print, log, commit, or echo: account credentials, API keys, access/refresh tokens,
  session cookies, OAuth codes, or full account numbers. Account IDs go in `config/accounts.json`
  only after human verification, and are redacted to last-4 in logs.
- **Never** modify `trading_enabled`, risk limits, or the allowlist to get past a rejection.
  A blocked order is a finding, not an obstacle.
- **Never** loop or retry a rejected order. Historical decision 0046 permitted one
  bounded same-cycle retry: a §5 dip LIMIT entry rejected with a broker-side backend error (`ret_code` -5 class)
  and no order with that token on the book may be resubmitted once — same cycle, same token,
  revalidated price, all gates passing, before the 15:48:30 ET deadline. A second rejection or
  any other rejection class: log it, stop, escalate. This historical exception grants no
  current authority and must not be generalized to other orders or runs.

## Team definition

Historical roles, tool bindings, schedules and abort codes are recorded in
`agents/team.json`; per-role instructions are in `agents/prompts/`. Scout researches
and has no execution authority. Portfolio Guard is the sole QCA execution role.
The competition's standing dispatch and waiver of per-order approval have expired.

Pausing or archiving a Forward schedule prevents future scheduled dispatch; it does
not establish that running sessions have stopped, pending orders are cancelled or
positions are flat. Verify each separately within the authorized scope; do not infer
broker state from a schedule toggle or the local `trading_enabled` flag.

`agents/contracts/run_record.schema.json` defines the local run-record contract.
Do not assume every QCA cycle exported or passed that validator without supporting
evidence. Missing, stale, malformed or duplicated required handoff evidence must block
new entries and produce a logged reason; preserve documented runtime limitations.

## Execution requirements to preserve

These are requirements for separately authorized execution and its engineering tests,
not permission to trade or a claim that every historical cycle demonstrated them.

- Every order intent gets a deterministic identifier: `client_order_id` locally
  (`tea/ledger.py`), and a deterministic `text` token in the cloud (the paper API has no
  client order id).
- Pre-trade checks run in fixed order: account guard → instrument allowlist → data freshness →
  risk limits → duplicate guard. Failure at any step aborts the order.
- All decisions (enter, skip, exit, halt) append an audit record with a reason code.
- After any fill, reconcile broker positions against the applicable execution records
  before the next order; the broker is authoritative for orders, fills and positions.
- During repository work, stop and report stale data, connection loss or unexpected
  account state. Do not improvise a flatten or other broker action. Any protective
  action belongs to separately authorized Guard policies.
- Any prompt or policy change that ships to a trading plane passes the competition T&C
  compliance tests first: `tests/test_tc_compliance.py` run against the exact artifact text
  (per-name 40%-of-initial-assets cap, price/mcap floors, order/position ceilings, options
  exclusion). A diff that fails these tests is a finding, not a deployable change — decision
  0048's lesson: the $45k sizing (0044) exceeded the $40,000 T&C rail for a full session
  because no test checked the competition rules before deploy.

## Escalation

Stop and ask a human when: an account field is missing or unexpected, `simulated` is false,
buying power differs from expectation by >10%, an order partially fills and remains open past
the session cutoff, or reconciliation shows any unexplained position.
