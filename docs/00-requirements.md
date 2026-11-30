# 00 — Requirements, Milestones, Scope

## Objective

Win first place in the Moomoo × Qoder AI Trading Agent Challenge: maximize
risk-adjusted return inside a ~8-session US-equity paper competition, while
demonstrating first-class Qoder/QCA usage, defensible risk design, and reusable
documented components.

## Judging weights → what we optimize

| Weight | Criterion | Our lever | Owner artifact |
|---|---|---|---|
| 25% | Risk-adjusted return | Few, high-conviction intraday trades; hard daily loss cap; flat overnight | `config/risk_limits.json`, `tea/risk.py` |
| 30% | Qoder + QCA usage | QCA Forward Mode as scheduled runtime; Qoder skills; decision logs; agent team | `config/runtime.json`, `agents/`, `skills/` |
| 30% | Strategy & risk design | Testable rules, explicit invalidation, deterministic guard chain, reconciliation | `tea/strategies/`, `docs/05`, `tests/` |
| 15% | Reusability & documentation | Installable package, typed configs, runbook, ADRs, offline test suite | `README.md`, `docs/`, 109 passing tests |

## Non-goals

- No futures, options, crypto, FX, shorts, or margin.
- No live-money trading, ever, in this workspace.
- No unrelated work on the existing AI Investment Platform beyond lift-and-shift
  of components that directly serve this competition (pending compliance review).
- No hidden/black-box trades: every order must be explainable from config + bars.

## Hard requirements

1. Paper-only execution, verified account identity before any order.
2. Deterministic, human-owned risk limits; the agent cannot raise them.
3. Idempotent order submission (no duplicate orders, including across restarts).
4. Full audit trail: intent → guard → risk → submit → fill → reconcile.
5. Intraday only: no new entries after 15:30 ET, flat by 15:55 ET; on early-close
   sessions (13:00 ET, e.g. Nov 27) no entries after 12:30 and flat by 11:30.
6. Scored trades only in the dedicated competition paper account; `paper_test` is for
   drills and never counts toward ranking.
7. Secrets never in chat, code, config, or logs.
8. Reproducible: `python3 -m unittest discover -s tests` passes with no network.

## Milestones

| # | Milestone | Target | Exit test | Status |
|---|---|---|---|---|
| M0 | Workspace + safety core | Nov 16 | 65 tests pass | DONE |
| M1 | Connector authenticated | Nov 17 pre-open | `quotes` return live timestamp | BLOCKED on OAuth |
| M2 | Account verified (paper_test) | Nov 17 pre-open | ID/simulated/balance/BF/positions/orders recorded | BLOCKED on M1 |
| M3 | Read-only smoke tests | Nov 17 | 5 symbols quoted, history depth + freshness measured | BLOCKED on M1 |
| M4 | Lifecycle drill on paper_test | Nov 17 | submit/partial/fill/cancel/reconcile all pass | DEFINED |
| M5 | QCA Forward Mode running | Nov 18 | scheduled job fires, audit line written from cloud run | BLOCKED |
| M6 | 2-session shadow run (no orders) | Nov 18-19 | signals + risk decisions match expectations | PENDING |
| M7 | Competition paper trading | Nov 20 | first scored session on the competition account | PENDING |
| M8 | Submission package | Nov 30 (deadline) | deck + package + decision log + results | PENDING |

Official calendar (handbook, 2026-11-17): trading window **17–28 Nov**; sessions Nov 17,
18, 19, 20, 23, 24, 25, **27 (half-day, 13:00 ET close)**; Nov 26 closed (Thanksgiving);
Nov 28 window ends with no session. Submission **30 Nov 2026, 11:59 PM SGT**; top-10
finalists present **8 Dec**. Initial balance **USD 100,000**.

## Resolved by the official handbook (see `docs/11-handbook-analysis.md`)

- **Competition account**: dedicated “Qoder AI Trading Agent Challenge Paper Trading
  Account” under moomoo → Discover → Paper Trade → Competition. Other paper accounts
  do not count. Account ID still unverified.
- **Window / balance / rules**: 17–28 Nov; USD 100,000; stocks/ETFs/options only;
  4:00–20:00 ET; 200 orders/day; 100 positions; 40% single-stock cap; $1 price floor;
  $500M market-cap floor. Margin/short permitted by the competition (we decline both).
- **Fills**: a price touch is not a fill; volume-constrained partial fills are normal.
- **Fees**: $0.99/order platform, $0.000166/share sold (cap $8.30), $0 commission.
- **Submission**: Qoder-generated deck + runnable package (strategy, risk limits,
  decision log, fills/results, what worked and failed), by **30 Nov 2026 11:59 PM SGT**.

## Still open (blockers in **bold**)

1. **Moomoo tool surface**: exact MCP tool names and schemas for quotes, history,
   positions, orders, order status/cancel — unknown until OAuth completes.
2. **Rate limits** on quotes/history/order endpoints; drives scan cadence.
3. **Data entitlements**: delayed vs real-time quotes on the competition account.
4. **QCA capability on this plan**: Forward Mode console, vault, schedule capability —
   path documented, but nothing verified in this account yet.
5. **Existing AI Investment Platform location**: not found on this machine; repo path and
   licence check needed before any reuse.
