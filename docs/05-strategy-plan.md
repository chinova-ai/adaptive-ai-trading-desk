# 05 — Strategy Shortlist & Competition Plan

## 1. Constraints that shape strategy choice

| Constraint | Consequence |
|---|---|
| ~8 sessions | No multi-week edges (earnings drift, value). Intraday only. |
| Scored on risk-adjusted return (25%) | Consistency beats a single lucky day. Cap downside hard. |
| Long-only, no futures/options/shorts | Long trend + long mean-reversion only; cash is a position. |
| Paper fills are optimistic | Favor liquid names where limit fills are realistic; 1 share tests first. |
| ~1 trade per symbol per day (config) | Overtrading is structurally prohibited; quality over quantity. |
| 15:55 ET flat | No overnight gap risk; no margin usage. |
| Unknown data entitlement | Design rules needing only 5-min bars + quotes. |

Edge thesis for a short window: **a small number of high-quality intraday
setups, gated by a session-regime filter, with tight risk and flat nights.**
We are optimizing the denominator (volatility, drawdown) as much as the numerator.

## 2. Regime filter (implemented: `tea/regime.py`)

After the 15-minute opening range, compare its width to ATR(14):

| Ratio OR/ATR | Regime | Enabled strategy |
|---|---|---|
| ≥ 0.50 | TREND | `orb` |
| ≤ 0.35 | RANGE | `vwap_reversion` |
| 0.35–0.50 | AMBIGUOUS | **none — stand aside** |

Rationale: breakouts fail on narrow-range chop days; mean reversion gets run
over on trend days. Running both simultaneously invites whipsaw and doubles
costs. An ambiguous day is a no-trade day, which is an acceptable and
risk-adjusted-positive decision.

## 3. Shortlist

| # | Strategy | Regime | Data needed | Complexity | Verdict |
|---|---|---|---|---|---|
| S1 | Opening Range Breakout (`orb`) | TREND | 5-min bars + volume | low | **SELECTED** |
| S2 | VWAP mean reversion (`vwap_reversion`) | RANGE | 5-min bars + session VWAP | low | **SELECTED** |
| S3 | Momentum pullback (`momentum_pullback`) | TREND | 5-min bars + EMA/ATR | low | Bench (overlaps S1; use if S1 too sparse) |
| S4 | ETF relative-strength rotation (SPY/QQQ/IWM) | any | quotes + daily bars | medium | Reserve; low frequency, good diversifier |
| S5 | Gap fade on large caps | RANGE | pre-market data | high | Reject: pre-market entitlement unknown; headline risk |

Selection logic: S1 and S2 are complementary by construction and already tested.
S3 is a drop-in alternative for the same regime if S1 produces too few trades.
S4 is the only idea that adds a second, uncorrelated return stream; only if time
remains after M6.

## 4. Strategy contracts

### S1 — Opening Range Breakout

| Field | Rule |
|---|---|
| Universe | SPY, QQQ, IWM, AAPL, MSFT, AMZN, GOOGL (tier 1) |
| Setup | Opening range = first 3 × 5-min bars (15 min) |
| Entry | Close > ORH × (1 + 5 bps) **and** volume > 1.3 × mean OR volume, 09:35–15:30 ET |
| Stop | `max(ORL, entry − 0.75 × (ORH − ORL))` |
| Target | `entry + 2R` |
| Exit also if | close falls back below ORH (failed breakout); 15:55 ET |
| Invalidation | No breakout by 15:30; or regime flips to RANGE/AMBIGUOUS at classification |
| Max holds | 70 bars |
| Why 8 sessions | Needs no history beyond 1 day; enters on day-local information |

### S2 — VWAP Mean Reversion

| Field | Rule |
|---|---|
| Universe | same tier 1, plus NVDA at half size |
| Setup | session VWAP from bar volume; σ of last 12 closes |
| Entry | `z = (close − VWAP)/σ ≤ −2.0`, bar bullish, close > prior close, before 15:30 |
| Stop | `max(entry − 1.0σ, entry × 0.97)` |
| Target | session VWAP |
| Exit also if | `z ≥ −0.25` (reverted); 15:55 ET |
| Invalidation | Stop; or regime flips to TREND; or VWAP falls below entry (thesis broken) |
| Max holds | 30 bars |
| Why 8 sessions | Pure intraday; exploits daily reversion without carrying risk |

## 5. Sizing and portfolio construction

- Risk per trade: **0.25% of equity** (`config/risk_limits.json`).
- Hard cap: 10 000 USD notional per order; tier caps **tier 1 = 10 000**, tier 2 =
  5 000, tier 3 = 2 500 USD per symbol (ADR 0005).
- Max 1 entry per symbol per day; max 4 open positions; max 60% gross.
- Max 20 orders/day (drill + strategy combined).
- No pyramiding. No averaging down. One position at a time per symbol.
- At most **2 concurrent positions** during the first scored sessions; raise to
  4 only after two clean sessions.
- ~~Open item: the official rules mention at least 3 distinct tickers.~~ **Closed
  2026-11-20.** The handbook sets no minimum ticker count; the "at least 3" line is
  an illustration of the 40%-of-initial-assets single-name cap, and the same
  section states holding one 40% position plus 60% cash is allowed. See
  `docs/11-handbook-analysis.md` §9 for the verbatim text. One position is
  compliant, so the note does not change sizing.

Worked example ($100k, SPY at 600, 2% stop at 588):
risk budget 250 USD / 12.00 per share → 20 sh by risk; capped by SPY's 10 000
tier-1 notional (and the 10% position cap) → **16 shares**, notional 9 600, risk
192 USD (0.19%). Tier 2 names cap at 5 000 (8 sh at 600), TSLA at 2 500 (4 sh).
The 10% position cap is now the structural ceiling; the risk budget binds only on
lower-priced names with normal stops.

## 6. Daily risk protocol

| Control | Value | Effect |
|---|---|---|
| Daily loss halt | 1.0% | Stop new entries; hold exits only |
| Trailing drawdown halt | 3.0% | Stop for the day; review |
| Consecutive losses | 3 | Stop for the day |
| Stale data | >120 s | No new entries; exits require fresh quotes |
| Entry cutoff | 15:30 ET (12:30 Nov 27) | No new risk late in the day |
| Flatten | 15:55 ET (11:30 Nov 27) | No overnight positions |
| Max orders/day | 20 | Bounds activity and cost |

## 7. Validation protocol (before real competition orders)

1. **Synthetic smoke** (done): rules fire, stops/targets consistent, suite green.
   *This proves mechanics, not edge.*
2. **Real history replay** (M3+): pull 10–20 sessions of 5-min bars for the
   universe, replay S1 and S2 with 2 bps slippage, per-session P&L. The remaining
   window is short; do not spend it waiting for a 20-session sample.
3. **Acceptance thresholds** to proceed:
   - ≥ 20 trades across the replay window,
   - max session drawdown ≤ 1% of equity,
   - avg R after costs ≥ +0.15,
   - hit rate ≥ 45% for S1, ≥ 55% for S2,
   - no session worse than −1.5R cumulative.
   If thresholds fail → do not trade live. Either bench the strategy or reduce
   to S1 on SPY only.
4. **Two shadow sessions** (M6): generate and log decisions, place no orders.
   Verify decisions match a manual read of the tape.

### 7.1 Result (2026-11-18) — gate failed, strategies benched

Replay ran on 39 real sessions (IS 2026-09-21→10-15, OOS 2026-10-19→11-13,
all 10 allowlisted symbols, 2 bps slippage + half-spread, limits as above).
Every S1/S2/S3 variant had negative avg R in both windows; the best OOS cells
still lost 0.18–0.27 R per trade (details in
`logs/decisions/0008-real-data-replay-2026-11-18.md` and `0009-strategy-bench-2026-11-18.md`).

Consequence: **no live entries under these rules**; `trading_enabled` stays
false. Activity continues as A1 brief + A2 shadow cycles + A3 reconciliation
only. Re-entry into trading requires a rule that passes §7.3 on a 39+ session
set including current-week data, approved in `logs/decisions/`.

## 8. Session-by-session plan (revised 2026-11-17)

Seven sessions remain: six full days plus the Nov 27 half-day. Nov 26 is
closed; the trading window closes Nov 28; submission is Nov 30 23:59 SGT.

| Date | Market | Plan |
|---|---|---|
| Nov 18 | Wed | Done: 39-session replay (gate failed, rules benched per `0009`); A1→A2 shadow + A3 recon wiring green |
| Nov 19 | Thu | Shadow only, no orders. Lifecycle drill on `paper_test` may continue for plumbing |
| Nov 20 | Fri | Up to 2 positions, half size |
| Nov 23 | Mon | Full configured size if Nov 19–20 were clean |
| Nov 24 | Tue | Full size; mid-point review; two negative sessions → cut size 50% |
| Nov 25 | Wed | Conservative; no new entries after 14:00; protect standing |
| Nov 26 | Thanksgiving | Closed — audit logs, update strategy `.MD`, fix bugs |
| Nov 27 | Half day | **No new entries** (config-enforced); flatten by 11:30 ET; closing review only |
| Nov 28 | Sat | Trading window closes |
| Nov 30 | Mon | Submission deadline 23:59 SGT |

## 9. Thesis invalidation (when to stop, not just when to exit)

- S1: if ≥ 60% of breakouts fail back inside the range over 2 sessions, the
  regime filter is mis-calibrated → raise the OR/ATR threshold or bench S1.
- S2: if reversion trades hit stops before reaching VWAP in ≥ 50% of cases over
  10 trades, the market is trending intraday → bench S2.
- Portfolio: two consecutive sessions below −1% → cut size 50%, not increase it.
- Any reconciliation discrepancy → stop trading until resolved. Correctness
  outranks return.

## 10. Honest limitations

- 8 sessions is statistically tiny; results are mostly regime luck. We will
  report that plainly in the submission rather than overfit a narrative.
- Synthetic results in this repo are smoke tests. No performance claim is made.
- Paper fills flatter limit orders; live slippage would reduce S2 more than S1.
