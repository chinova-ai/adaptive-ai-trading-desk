# 0008 — Real-history replay of S1/S2/S3 (2026-11-18)

**Status:** COMPLETE — gate FAILED; no live strategy is approved by this result.
**Data:** Moomoo CLI v0.5.0 `history-kline`, 5-minute bars, `ktype=6`, forward-adjusted,
regular hours only. 20 complete sessions (2026-10-19 → 2026-11-13), 78 bars/session,
all 10 allowlisted symbols. Files: `data/raw/US_<SYM>_5m.jsonl`, manifest in
`data/raw/manifest.json`. No credentials or account identifiers are stored.

## What ran

`tea.cli backtest` (2 bps slippage, 100k start equity, config sizing = 0.25% risk)
for S1 `orb`, S2 `vwap_reversion`, S3 `momentum_pullback` on each symbol, plus a
pre-registered parameter grid split in-sample (Oct 19 – Nov 2) / out-of-sample
(Nov 3 – Nov 13).

## Bug found and fixed before scoring

The evaluator never cleared `pos` after a signal-driven EXIT, so a closed trade kept
re-crediting proceeds on every later bar. Synthetic tapes masked it: results showed
+208% return with 0.07% drawdown and profit factor 0.82 — mutually impossible.
Fixed in `tea/backtest.py` (one line), regression test
`tests/test_strategies.py::BacktestTests::test_equity_equals_realized_pnl_across_sessions`
added. 136 tests pass.

## Results after the fix (2 bps, 20 sessions, all symbols)

| Strategy | Trades | Win % | Avg R | Total return |
|---|---|---|---|---|
| orb | 17 | 29.4 | −0.33 | −0.06% |
| vwap_reversion | 116 | 23.3 | −0.45 | −0.35% |
| momentum_pullback | 150 | 27.3 | −0.30 | −0.74% |

At **0 bps** (no slippage at all): orb −0.25 R, vwap −0.24 R, momentum −0.13 R.
So the failure is not friction; the entry rules themselves have no edge on this tape.

Regime split (OR width / prior-day range): ORB only marginally better on TREND days
(2 trades, −0.01 R); VWAP was *better* on TREND days (+0.04 R) than on RANGE days
(−0.39 R) — the opposite of the §2 thesis, so the current regime classifier is not
selecting what it claims. 54 TREND / 61 RANGE / 54 AMBIGUOUS symbol-days.

Diagnostics:
- ORB: 1,731 bars cleared the price trigger but failed the 1.3× opening-range volume
  filter, versus 9 entries — the volume gate suppresses S1 almost entirely.
- VWAP: 546 entry signals; the 2σ-below-VWAP stretch reverts to VWAP within 30 bars
  only ~23% of the time with a 1σ stop, so R:R 2:1 cannot pay for it.

## Gate outcome (docs/05 §7.3)

Required: ≥20 trades, session DD ≤1%, avg R ≥ +0.15, hit rate ≥45%/55%, no session
worse than −1.5R. **All three strategies fail avg R and hit rate.** Per §7.3 the
consequence is: do not trade these rules on the competition account.

## Tape context (why every long-only rule lost)

The window was a risk-off tape: SPY −1.6%, QQQ −5.4%, NVDA −25.0% (TSLA +6.0%).
A long-only intraday system with no short side cannot escape that drift, so the
negative averages are partly the sample, not only the rules. This is exactly why
the next validation extends to Sep 21 – Oct 15 (a second regime) before any rule
is benched permanently.

## Redesign attempt (same window, all symbols, 2 bps + per-symbol half-spread)

VWAP reversion with a volatility floor (stop = min(1σ, 0.35–0.5 × ATR20 of 5-min
bars), z entry 2.5, minimum R:R 1.5) was tested in-sample / out-of-sample:

| Variant | IS n / win / avgR | OOS n / win / avgR |
|---|---|---|
| V0 baseline | 60 / 16.7% / −0.69 | 56 / 30.4% / −0.23 |
| V1 ATR 0.35σ, z 2.5, rr 1.5 | 52 / 15.4% / −0.64 | 47 / 19.1% / −0.55 |
| V2 ATR 0.5σ, z 2.5, rr 1.5 | 52 / 15.4% / −0.64 | 47 / 19.1% / −0.54 |
| V3 ATR 0.35σ, z 2.0, rr 1.2 | 60 / 16.7% / −0.69 | 56 / 30.4% / −0.23 |

Wider stops and a stricter stretch do not restore the edge; the hit rate falls
further. Worst symbol-day was −11R cumulative, which the portfolio-level controls
(2 concurrent positions, 1% daily halt) would have cut short but not turned positive.

Also tested without a strategy framework: unconditional long 10:00→12:00 was the
only positive bucket (+0.086% avg over 200 trades), while 10:00→15:55 was −0.197%.
That is a property of this tape's weak afternoons, not a tradable rule.

## Decision

1. `config/risk_limits.json` stays `trading_enabled: false`.
2. No S1/S2/S3 entries on the scored sessions under current rules.
3. Next work (in order): realistic per-symbol cost model; redesign of S1/S2 with a
   walk-forward over a larger sample before any entry; session runner dry-run so the
   wiring is provably correct while strategy work continues.

## Open questions

- 20 sessions is a small sample; a redesign must be validated on ≥40 sessions with
  an out-of-sample holdout, otherwise it is curve-fitting.
- Slippage assumption: 2 bps is very conservative for SPY (1¢ spread ≈ 0.013 bps) but
  closer to reality for NVDA/TSLA. Cost model should be per-symbol, not global.
