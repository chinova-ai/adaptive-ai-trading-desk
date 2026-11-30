# 11 — Competition Handbook Analysis

Source: <https://moomoo-qoder-challenge-rgkelnyuzbm.qoder.website/> (Participant Handbook,
Rules, Judging, FAQ, Disclaimer). Retrieved 2026-11-17. Facts below are quoted from the
handbook; anything marked **delta** is a difference against this repo.

## 1. Official facts

| Item | Handbook says |
|---|---|
| Trading window | 17–28 Nov 2026 (development + trading) |
| Submission deadline | **30 Nov 2026, 11:59 PM SGT** |
| Finals | 8 Dec 2026, top 10 present |
| Account | Dedicated **“Qoder AI Trading Agent Challenge Paper Trading Account”** (moomoo → Discover → Paper Trade → Competition → Ongoing). Trades in any other paper account **do not count** |
| Initial balance | USD 100,000 virtual |
| Instruments | U.S.-listed **stocks, ETFs and options**; futures excluded |
| Hours | 4:00 AM – 8:00 PM ET (pre-market, regular, after-hours) |
| Margin / short | Available: 50%/40% long margin, 60%/50% short, 4.8% / 6.0% p.a. interest |
| Eligibility floors | Price ≥ **$1**; market cap ≥ **$500M** |
| Order limits | ≤ **200 executed orders/day** (cancels/amendments excluded); ≤ **100 positions**; single stock/ETF exposure ≤ **40% of total initial account assets** (i.e. $40,000 on $100,000). Exempt when exceeded by price movement or option exercise; no new buying while above 40%. Options are **not** counted in the 40% |
| Forced liquidation | If remaining liquidity < 0 during hours |
| Matching | Simulated trade-by-trade. A price touch is **not** a fill; needs market volume. If market volume × 20 < order qty, the order **may partially fill** and the remainder stays pending |
| Fees (stocks) | Commission $0; platform **$0.99/order**; activity **$0.000166/share sold**, cap $8.30/trade |
| Settlement | Final ranking uses **regular-session close on the final competition day**; final-day after-hours trades excluded |
| Reset cards | Prohibited; use = disqualification |
| Prizes | > S$8,500 cash/vouchers/credits; Pro plan + 1,500 credits for participants |
| Deliverables | Qoder-generated **presentation deck** + **runnable trading-agent package**: strategy, risk limits, decision log, fills and results, demo of what worked/failed/why |

## 2. How the rubric is actually read

Weights are unchanged (25 / 30 / 30 / 15), but the 30% Qoder/QCA line explicitly names
**multi-agent orchestration, automation, dashboards, reports and reusable skills**. The
handbook adds two scoring levers we had not planned:

1. **Channels** — routing agent output to Slack “is what counts towards the automation
   half of the usage score”. Configured per **Template → Channels → Create Bot**.
2. **Dashboard** — “the judging rubric explicitly rewards dashboards and reports”; build
   locally from Moomoo MCP/skills, then read Cloud Agents sessions with a **PAT**
   (`Authorization: Bearer`, server-side only, `.env` git-ignored). A screen capture is a
   bonus.

Section 8 also prescribes practices we already have (researcher / executor / risk
auditor split, rejection logging, fixed evaluation prompts), plus two we should adopt:
**export each cloud agent config to `AGENTS.md` with retrieval timestamp, agent ID and
cloud version**, and **pin skill versions** so an upload cannot change behaviour mid-run.

## 3. Deltas against this repo

| # | Handbook | Repo today | Consequence |
|---|---|---|---|
| D1 | Scored account is the competition paper account | `paper_test` is the drill account; `competition` alias exists but unverified | Scored runs must target `competition`; drills stay on `paper_test`. Add an account precondition to A2 |
| D2 | Final trading day 27 Nov is a **half-day** (13:00 ET close); window ends 28 Nov | `flat_all_by 15:55` assumes a 16:00 close | **P0 bug**: on 27 Nov we would still hold at the close. Need early-close calendar: no entries after 12:30, flatten by 12:50 |
| D3 | Price ≥ $1, cap ≥ $500M | No price floor in guards | Add `MIN_PRICE` check (allowlist is all mega-cap, so cap is satisfied by construction; document that) |
| D4 | Fees: $0.99/order + $0.000166/sh sold | Backtest has slippage only, no fees | Fee drag must enter backtest and reports. At `min_order_notional 50`, round trip ≈ 2% — fees dominate |
| D5 | Partial fills are normal | Design language says “fill-or-fail”; PaperBroker can partially fill but A2 logic assumes terminal fills | Treat WORKING/PARTIAL as a state to manage: cancel/replace discipline, no duplicate resubmission while pending, exits must handle partial positions |
| D6 | 200 orders/day, 100 positions, 40% single-name | 20 / 5 / 15% | Ours is far stricter — safe, but see §4 on caps binding |
| D7 | Extended hours 4:00–20:00 ET allowed | Regular session only (09:35–15:30 entries) | Compliant subset. Deliberate choice: no extended-hours trading; state it as a risk decision, not an omission |
| D8 | Margin and short allowed | Both prohibited | Allowed to be stricter; keep. Mention in deck as a deliberate constraint |
| D9 | Submission 30 Nov (2 days after window) | Docs assumed submission on the final session | Two extra days for the deck and packaging; update milestones |
| D10 | QCA setup goes through a **Vault** for Moomoo OAuth; cloud skills are per-skill ZIPs; Desktop needs the **Qoder Cloud Agents plugin** | We had no vault/plugin path documented; `skills/` are Desktop-format | Update runbook: install plugin, create vault, package skills one ZIP each (top-level folder = SKILL.md `name`, <50 MB) |

## 4. Risks our current config creates for *this* account size

The risk file was calibrated for a small account and is now over-tight for $100k:

- `max_order_notional = 2,000` is **2% of equity**. With `risk_per_trade_pct = 0.25`
  ($250) and a 2% stop, the intended notional is ~$12,500 — the order cap binds every
  trade, so realised risk per trade collapses to ~$40 (0.04%). Safe, but the 25%
  risk-adjusted-return score is unlikely to move.
- `max_entries_per_symbol_per_day = 1` plus 5 positions gives at most 5 entries/day;
  the handbook allows 200 orders. Fine for a selective thesis; just be explicit that
  this is a choice.
- `min_order_notional = 50` is fee-hostile: two $0.99 platform fees on a $50 trade is 4%.
  Recommend ≥ $500.
- Daily loss cap 1.0% of equity ($1,000) and drawdown 3% ($3,000) are sensible for a
  scored return; no change proposed.

**Applied 2026-11-17 with Risk Owner approval (ADR 0005):**

| Field | Was | Now | Why |
|---|---|---|---|
| `max_order_notional_usd` | 2,000 | **10,000** | Matches 10% position cap; lets risk-based sizing bind |
| `min_order_notional_usd` | 50 | **500** | Keeps round-trip fees under ~0.4% |
| `max_open_positions` | 5 | **4** | Concentrate; 4 × 10% = 40% gross deployed |

**Also applied (amendment, same approval):** per-symbol caps in
`config/instruments.json` scaled to **tier 1 = $10,000** (SPY, QQQ), **tier 2 =
$5,000** (IWM, AAPL, MSFT, AMZN, GOOGL, NVDA, META), **tier 3 = $2,500** (TSLA),
with tier labels realigned. Effective sizing at $600 with a 2% stop: SPY 16 sh
(risk $192), AAPL/NVDA 8 sh ($96), TSLA 4 sh ($48). The 10% position cap is now
the structural ceiling; the $500 minimum no longer excludes any allowlisted name.
TSLA at the old $500 cap could not buy a single share — that is why this was
needed.

Keep: 1 order/symbol/day, 20 orders/day, 1% daily loss, 3% drawdown, no
margin/short.

## 5. Fee and fill model to implement (P0 before first scored session)

1. Add `fees.us_equity = {platform_per_order: 0.99, activity_per_share_sold: 0.000166,
   activity_cap: 8.30}` to config; apply in backtest P&L, daily report and dashboard.
2. Model partial fills: an entry that fills < qty must either cancel the remainder or keep
   it working with a hard cutoff at 15:50 (12:50 on half-days). No second intent for the
   same symbol while one is live (`duplicate_guard_seconds` already helps; pending state
   must also count as duplicate).
3. Add an **early-close calendar** (2026-11-27, 13:00 ET) used by `is_regular_session`,
   `entry_window`, flatten and A2/A3 timestamps.
4. Re-run the offline suite plus the synthetic backtests with fees on, and record the
   delta in `logs/research/`.

## 6. Setup steps now confirmed by the handbook

Desktop:

1. Extensions → Connectors → **moomoo OpenAPI** → Install → OAuth → enable in the chat
   MCP selector → verify with a quote.
2. Extensions → Skills → **moomoo-skill** → Install to Qoder (quotes, news, sentiment,
   unusual activity, simulated trading, grid).
3. Extensions → Plugins → **Qoder Cloud Agents** (Qoder) → installs `qca` connector +
   `qoder-cloud-agents` skill; restart.

Cloud (QCA):

4. Console → Forward Mode → **Vault** → Create → Add → MCP OAuth →
   `https://mcp.moomoo.com/mcp` → Connect → approve Market Data / Watchlists /
   Accounts & Orders / Trade Execution. Attach the vault to every agent — a session
   without it silently has no Moomoo tools.
5. **Skills** → Create Skill → upload one ZIP per skill (top-level folder must equal the
   SKILL.md `name`; max 50 MB).
6. Template → **Channels** → Slack bot (Pairing mode) → counts toward usage score.
7. Template must have **Schedule capability** enabled. Cron is 5-field; API requires an
   explicit `timezone`; natural language defaults to `Asia/Shanghai` — always state
   `America/New_York`. `*/5 9-15 * * 1-5` is the supported form for our A2 cadence.
8. PAT at qoder.com/cloud/pat-keys for the dashboard, server-side only.

## 7. Calendar and milestones (corrected)

Trading days inside the window: Nov 17, 18, 19, 20, 23, 24, 25, **27 (half-day)**;
Nov 26 closed (Thanksgiving); Nov 28 window ends (no session); submission Nov 30.

- M4 lifecycle drill → `paper_test`, then M5 QCA, M6 shadow, M7 first scored session on
  **competition** account. Targets shift by at most one session.
- M8 becomes “submission package by **30 Nov**”, including the Qoder-generated deck;
  finals prep (8 Dec) only if shortlisted.

## 8. Decisions needed

1. ~~Approve §4 calibration~~ — **approved and applied** (ADR 0005), including the
   tier-cap amendment (10k/5k/2.5k). No open sub-items; sizing verified in
   `tests/test_risk.py::test_tier_caps_scale_with_equity`.
2. Approve adding a **pre-open risk clearance** run by A3 (09:20) so the executor has an
   explicit auditor approval, as the handbook recommends — this adds one cron entry and
   one artifact.
3. Whether to add the Slack channel (needs your Slack app tokens; scored under usage).
4. Confirm we stay **regular-session only** and **no margin/short**, accepting the
   opportunity cost.

## 9. The "minimum 3 tickers" question — settled 2026-11-20

`docs/05-strategy-plan.md:89` and ADR 0009 both carry a second-hand note that "the official
rules mention at least 3 distinct tickers". The handbook was re-read on 2026-11-20 to settle
it. **There is no minimum-ticker requirement.** The sentence appears in the Moomoo Paper
Trading Account Terms & Conditions, §3 *Trading and Position Limits*, as an illustration of
the 40% cap, and the document says so explicitly in its own counter-bullet.

The binding rule (verbatim):

> Exposure to stock/ETF may not exceed 40% of total initial account assets. This limit will
> not apply where it is exceeded due to price movements or options exercise

The example that produced the note (verbatim):

> Full Capital Utilization (100% Deployed): Because the limit applies to stock/ETF, you can
> deploy 100% of your $100k capital by splitting it across at least 3 different stocks/ETFs:
> Stock/ETF A: $40k (40%) / Stock/ETF B: $40k (40%) / Stock/ETF C: $20k (20%)
> (Or any split across 3+ tickers where no single ticker exceeds 40%, such as 35% / 35% / 30%,
> or 25% across 4 tickers).

And the counter-bullet, which rules out a holdings minimum:

> Holding Cash is Optional: You do not have to leave 60% in cash. If you only hold 1 stock at
> 40%, the remaining 60% simply sits uninvested until you buy other tickers.

> Holding vs. Just "Having Traded" 3 Tickers: Because the system blocks any single ticker from
> exceeding 40% of your assets, you cannot put 100% of your money into 1 or 2 stocks. To deploy
> your full capital at any given time, you must simultaneously hold at least 3 distinct tickers
> (assuming no single ticker has grown past 40% via price appreciation).

Reading: three tickers is arithmetic, not compliance. With the 40% cap, full deployment simply
cannot be reached in fewer than three names. Holding one 40% position and 60% cash is expressly
allowed.

Consequences for this repo's config:

| Question | Answer |
|---|---|
| Does `competition_v4.json` violate a ticker minimum? | No. No minimum exists. One open position is compliant |
| Does $30,000/name breach the 40% cap? | No — 30% of initial assets, $10,000 of headroom before the wall |
| Does `max_gross_usd: 120000` breach anything? | No — the cap is per ticker, not portfolio. 4 × $30k = 30% each |
| Is the cap recomputed on current NAV? | Headline says *initial* ($40,000 fixed); the nuance bullet says "total account value". Take the stricter: `min(40% of $100,000, 40% of current net assets)` |
| Anything new to enforce? | Yes — see below |

Two gaps the T&Cs create that the config does not yet close:

1. **Eligibility floors apply to the event sleeve.** §3 bars stocks priced **< $1** and issuers
   below **$500M** market cap. The 10-symbol dip universe satisfies this by construction, but
   the E1/E2 event sleeve can select an arbitrary ticker. It needs an explicit price and
   market-cap check before any order (D3 above covers this only for the allowlist).
2. **The 40% ceiling must be dollar-based, not percentage-of-NAV.** Encode `min(40000,
   0.40 × net_assets)` per symbol, measured against cost basis plus working buys.

## 10. Rubric consequence for the open sizing decision

The T&Cs state the ranking is not decided on absolute return:

> Trading performance will be considered as part of the Challenge Rubric, but a participant
> will not be selected as a winner based solely on absolute investment returns, portfolio
> value or leaderboard position.

and the FAQ answers the risk question directly:

> Strong returns do not guarantee a strong overall score. A high-risk approach may score lower
> on strategy and risk management, even if it is profitable.

"Strategy & risk design" is 30% of the score; "risk-adjusted return" is 25%. Raising the daily
loss halt from $2,500 to $4,000 buys at most one extra positional slot and spends credit in the
heaviest subjective category. That settles **Option A** (QQQ + two ~$16k positions, $2,500 halt
unchanged) over **Option B** on rubric grounds, independently of the return math.

## Sources

- Participant Handbook, rules, judging, FAQ, disclaimer:
  <https://moomoo-qoder-challenge-rgkelnyuzbm.qoder.website/>
- Cloud Agents: <https://docs.qoder.com/cloud-agents/define-agent>,
  <https://docs.qoder.com/cloud-agents/api/forward/overview>
