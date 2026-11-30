# Main-slide speaker notes

## Slide 1

Paper trading only. Annualized Sharpe is calculated from seven daily returns, assuming a zero risk-free rate. Drawdown uses closing marks, not intraday excursions.

## Slide 2

SPY is a supplementary price benchmark, not an official competition benchmark. Final option trade gross profit $9,080 was approximately 126% of campaign net profit; before 27 Nov the campaign was −1.79%. Benchmark source and calculations in A2. Reported rank #10 was an app read without archived rank screenshot.

## Slide 3

The 23 Nov +2.29% and 25 Nov −2.60% are whole-portfolio session returns, not isolated equity returns. Two option rehearsals demonstrate operational behavior, not a statistically proven edge.

## Slide 4

Appendix A3 contains the baseline entry/exit rules, research families and limitations. The ten intraday variants were rejected after testing; baseline preceded initial paper trading as reported by V5.

## Slide 5

Practice account 6810 option order path also tested. Both competition experiments used under 1% of portfolio value. Results are gross before fees; two trades do not establish a statistical edge.

## Slide 6

Decisions 0057/0058: written exceptions to daily halt and 11:30 flatten. Four looks 09:45 640.02, 10:00 639.59, 10:15 637.49, 10:30 640.78. Entry 4.88; QQQ 642.155; intrinsic ~85% of premium. Merely holding above strike 638 would NOT assure profit: expiry break-even 642.88 before fees. Planned exits 12:30 onward, flat by 12:55 per V5. Options excluded from competition 40% cap per V5 A6; $40k treated as internal sizing budget, not an options rule.

## Slide 7

V5 A4 policy history. Final floors below worst-case NLV of approximately $78.7k, so those anomaly thresholds were not protective for this lot. Full premium loss excludes fees and any post-exercise exposure. Earlier daily halt $2,500; final session explicitly exempted. Rulebook stock cap min($40k, 40% of net assets); options exempt per supplied V5 A6.

## Slide 8

Final-session target ≥5% from $98,212.21 ($103,122.65); overall 5% target $105,000. Both exceeded. Market had a pre-scheduled 13:00 ET early close; human closed position early rather than shortening the exchange session. Exact execution route between desktop and QCA needs repository verification. Actual transcript available in decision 0059; initial ambiguous requests blocked.

## Slide 9

Conceptual architecture. Exact desktop-directed order route requires repository verification. Dashboard reads broker state and agent artifacts; no execution authority. Conditional Scout delegation was configured, not triggered autonomously in competition. Manual orders are secondary.

## Slide 10

205 cycles, 11 placed orders and 194 did not. 19 orders, 18 fills. Scout conditional trigger never fired. No per-tool invocation counts were captured. Full tool inventory in A5. Do not claim autonomous multi-agent delegation was demonstrated.

## Slide 11

Based on V5 research/deployment narrative and decision 0058. No original Qoder app screenshot archived. No fabricated UI or transcript. See V5 evidence map and Qoder session log.

## Slide 12

V5 records 581 tests including six skipped, not 581 passed. Reported fourteen incremental deploys; exact counts and runtime vs offline enforcement require repo verification. Owner intentionally entered NVDA in Moomoo App. Guard applied the standing liquidation policy; no claim of general manual-trade automation. Decisions 0048 and 0060.

## Slide 13

Public dashboard screenshot from the supplied evidence or updated image file. Private dashboard is authentication protected and retrieves latest broker data, as confirmed by the user; no private URL or credentials published. Both read-only. Verify benchmark consistency after dashboard refresh.

## Slide 14

Run log is a faithful render of the QCA Forward schedule run export pulled 2026-11-30 (259 runs, 11/18–11/27; 257 completed, 2 stream timeouts on 11-18/11-19 whose cycle reports were recovered from post-close archives). NLV column is the cycle-report mark, not the app mark. 10:30 ET ENTER = order 3082500 (decision 0058); 11:45 ET row investigated the unexplained NVDA fill (0060); 11:50 ET FLATTEN round-tripped it. Both console captures are owner-supplied screenshots of the live QCA template pages (30 Nov 2026): Portfolio Guard — Execution (demo run spec, decision 0062; schedule archived, no trading) and Scout — v21 Acceptance (0040) (research-only, no execution authority; the in-use Scout — Research template from decision 0063 is a separate live page, not captured here). No original Qoder Chat app screenshot is archived.

## Slide 15

The final option trade generated $9,080 gross, approximately 126% of net campaign profit. Campaign return was −1.79% before the final session. Explicit take-profit rules are a lesson, not a claimed deployed change. Small options experiments validated operational behavior, not statistical edge. The $44,387 broker rejection led to cap validation and regression tests. Scout received one host-directed consultation, zero autonomous consultations during the campaign; the missing per-tool telemetry is an implementation gap, not a QCA or MCP failure. The later demo prompt-transfer issue is not a campaign API failure; campaign deployments reportedly passed hash readback.

## Slide 16

See A6 for test commands and package paths. Reuse may require prompt or code modification; verify actual package and safe defaults. No claim of real-capital readiness. Proposed next step: scheduled Scout research and quantitative tooling; structured recommendations only, with human approval for significant strategy or risk changes. Scheduled research and Quant integration were not demonstrated during the competition. Human-AI workflows are documented through decision records; standalone reusable playbooks have not been verified as packaged.

## Slide 17

Four achievement pillars map to judging dimensions without displaying weights. Actual return is not itself risk-adjusted. Multi-agent delegation remained a designed path, not exercised autonomously in the campaign.