# Adaptive AI Trading Desk

**Research. Adapt. Execute. Govern.**

### [View competition presentation — Google Drive](https://drive.google.com/file/d/1XyIJIrwgYNZsOmPu4V_X9T7Yfak1T6_u/view?usp=sharing)

[Interactive demo — AI Trading Control Room](https://moomoo-trading-agents.pages.dev/) · [Demo walkthrough](demo/demo.md) · [Written report](deck/narrative-report.md)

Final submission for the **Moomoo × Qoder AI Paper Trading Agent Challenge**, 18–27 November 2026 (US Eastern Time).

Adaptive AI Trading Desk is a configurable, risk-governed paper-trading framework built using **Qoder Desktop & Chat, Qoder Cloud Agents (QCA) Forward Mode and Moomoo MCP**. It combines quantitative research, backtesting, scheduled agent execution and human–AI collaborative decision-making.

## Competition results

| Net return | Annualized Sharpe | Max. closing-value drawdown |
| :---: | :---: | :---: |
| **+7.22%** | **4.37** | **2.90%** |

**$100,000 → $107,216.99** in simulated capital · Seven scored daily returns · Final portfolio flat and all cash.

Sharpe uses recorded daily end-of-day net liquidation values, with a zero risk-free rate. The short paper-trading period does not establish a persistent trading edge. See [recorded NLV data](logs/session/eod-nlv.jsonl) and [calculation code](tea/eod_nav.py).

## Two reusable QCA agents

### [Scout — Research Agent](agents/reusable/scout_core.md)

**Reusable Markdown prompt:** [`scout_core.md`](agents/reusable/scout_core.md)

Research-only market intelligence, news, opportunity analysis and structured research briefs. Its reusable research templates support external-factor analysis, similar-situation study requests, peer-strategy analysis and pre-market briefs. Quantitative studies may require external computation. Scout has no order authority.

### [Portfolio Guard — Trading Agent](agents/reusable/guard_core.md)

**Reusable Markdown prompt:** [`guard_core.md`](agents/reusable/guard_core.md)

Portfolio assessment, strategy evaluation, risk checks, authorized simulated order execution, protective actions and broker reconciliation. Guard is the only order-capable agent role.

These are the reusable **source prompts**. The research and run specifications bind campaign-specific parameters when the prompts are rendered for QCA Forward. The [historical competition Guard prompt (v17.20)](agents/prompts/portfolio_guard_p0.txt) and [deployment manifest](agents/snapshots/manifest.json) are preserved separately as evidence.

## Quick start — Run the agents in QCA

**Clone → Open in Qoder → Configure → Generate & validate → Deploy to QCA → Run**

Prerequisites: Qoder Desktop, access to QCA Forward, an authorized Moomoo paper-account connection through MCP, and the required external Moomoo skills. Python 3.11+ supports the supplied rendering and offline validation utilities.

1. **Clone this repository.** Use GitHub's **Code → HTTPS** clone URL (or download the ZIP). Open the repository root folder in Qoder Desktop.
2. **Configure a new campaign.** Use the [research and run specifications](agents/reusable/runs/) to set your own simulated account, instruments, strategies, research scope and risk limits. Do not reuse expired contracts, historical approvals or account bindings.
3. **Generate and validate the agents.** Use Qoder Chat and the supplied renderers and tests to prepare the configured Scout and Portfolio Guard prompts.
4. **Deploy to QCA Forward.** Follow the setup guide and runbook in [docs/](docs/). Configure your own QCA identity, Moomoo MCP connection, skills and role-specific tool permissions. Create the Forward templates with the rendered prompts and verify their deployed content. Manual console steps may be required.
5. **Run both agents.** Begin with a one-off Scout research session and a read-only Guard evaluation session. Scout produces a `research_brief`; Guard produces a `cycle_report`. Disable order submission and cancellation in the actual evaluation template permissions. Any trading-enabled paper campaign or recurring schedule requires separate validation and explicit authorization.

### Suggested Qoder Chat prompt

> Review this README, the reusable Scout and Portfolio Guard Markdown prompts, their specifications and the QCA setup documentation. Help me configure a new paper-trading campaign with my own authorized Moomoo MCP connection. Render and validate both prompts, guide me through deployment to QCA Forward, and run one research session and one read-only portfolio evaluation. Identify missing prerequisites. Do not enable order execution, cancellation or recurring trading schedules without my explicit approval.

The submitted package defaults to trading disabled. Historical QCA identifiers are not portable credentials. Native execution requires the external connections above; deployment in another tenant may require manual configuration and has not been independently verified here.

## Interactive demo and submission evidence

The [AI Trading Control Room](https://moomoo-trading-agents.pages.dev/) is an interactive, read-only historical snapshot. It presents competition performance, trading records, strategy and risk information, and agent operations without exposing brokerage access. It is not a live trading interface.

| Deliverable | Open |
| --- | --- |
| Presentation (24 slides) | [Google Drive](https://drive.google.com/file/d/1XyIJIrwgYNZsOmPu4V_X9T7Yfak1T6_u/view?usp=sharing) · [PDF](deck/competition-deck-submission.pdf) · [PPTX](deck/competition-deck-submission.pptx) |
| Demonstration | [Walkthrough](demo/demo.md) · [QCA and dashboard captures](demo/) |
| Trading decisions and fills | [Decision index](logs/decisions/INDEX.md) · [QQQ entry and exit record](logs/decisions/0059-human-close-2026-11-27.json) · [Manual NVDA entry and Guard exit record](logs/decisions/0060-owner-manual-nvda-order-2026-11-27.json) |
| Trading results | [Recorded daily NLV](logs/session/eod-nlv.jsonl) · [Interactive trade history](https://moomoo-trading-agents.pages.dev/trades) |
| Strategy and risk | [Strategy dashboard](https://moomoo-trading-agents.pages.dev/strategy) · [Decision index](logs/decisions/INDEX.md) |
| Agent operations | [Agent audit](https://moomoo-trading-agents.pages.dev/audit) · [QCA operations](https://moomoo-trading-agents.pages.dev/qca) · [QCA run summary](demo/qca-runs.json) |
| Supporting report | [Narrative report](deck/narrative-report.md) · [Speaker notes](deck/competition-deck-submission.notes.md) |

The walkthrough and genuine console captures complement the interactive dashboard with evidence of QCA configuration and execution. See the presentation and decision records for successful operations, failures and their causes.

## How to read the trading evidence

The files under `logs/` are the submission's recorded evidence. Their scope differs:

- **Decisions and approvals:** [the decision index](logs/decisions/INDEX.md) distinguishes
  included records from index-only summaries. The records document strategy changes,
  risk limits, approvals, execution findings and failures.
- **Trade fills:** selected decision records include broker order IDs, quantities, fill
  prices and timestamps. For example, [decision 0059](logs/decisions/0059-human-close-2026-11-27.json)
  records the final QQQ call entry and exit; [decision 0060](logs/decisions/0060-owner-manual-nvda-order-2026-11-27.json)
  distinguishes the human's manual NVDA entry from the Guard's subsequent exit.
  These are recorded broker observations, not a complete raw broker export.
- **Results:** [daily NLV records](logs/session/eod-nlv.jsonl) contain seven scored session
  values and their source notes, including reconstructed observations. Run
  `python3 -m tea.eod_nav report` to reproduce the reported return and Sharpe.
- **Session and deployment context:** `logs/session/portfolio-snapshot.json` and
  `logs/session/qca-monitor.json` are November 18 snapshots, not final-session portfolio
  or full-campaign cycle exports. The separate [QCA run summary](demo/qca-runs.json)
  contains 259 scheduled run records; [deployment snapshots](agents/snapshots/)
  preserve prompt and configuration evidence.

No consolidated order/fill CSV or `evidence/` directory is included in this repository.
Use the records above alongside the [demo walkthrough](demo/demo.md) and dashboard;
individual approvals, research results and deployment records should not be mistaken
for executed trades.

## Strategy and risk governance

The campaign evolved from a quantitative dip-recovery baseline through alternative strategy evaluation, small-scale options experiments and a final-session options allocation. Significant strategy and risk changes were subject to human approval.

The competition agents used account and instrument allowlists, data freshness checks, exposure limits, working-order reservations, duplicate detection, LIMIT orders, protective exit instructions and broker reconciliation. The historical risk policies and approved exceptions are documented in the [decision records](logs/decisions/) and competition prompts; they are not recommended defaults for a new account.

Protective stops were evaluated by scheduled cycles rather than guaranteed continuous broker-native stops. The final options position carried the risk of losing its entire premium.

## What worked, what failed and why

| Worked | Findings and improvements |
| --- | --- |
| Quantitative research and strategy evaluation | Weak strategy variants were rejected rather than automatically deployed. |
| Controlled options experiments | Demonstrated automated target and protective exit handling, not a proven long-term edge. |
| Scheduled QCA execution and broker reconciliation | Demonstrated governed trading operations through Moomoo MCP. |
| Interactive Qoder research and human-directed execution | Supported approved strategy changes and the final confirmed exit. |
| Equity and ETF strategy losses | Prompted strategy reassessment; performance was sensitive to market conditions. |
| Broker-rejected equity order | Revealed a cap-validation gap, leading to stronger validation and regression tests. |
| Concentration of returns | The final QQQ options trade accounted for more than the net campaign profit; explicit profit-taking rules merit further study. |
| Research orchestration and runtime controls | Autonomous Scout delegation was not exercised during the campaign. Cross-session state, tool-level telemetry and deterministic enforcement need further validation or development. |

## Reusability and architecture

**Qoder is the agent engineering environment. QCA Forward is the execution environment.**

```mermaid
flowchart TD
    A[Qoder Desktop and Chat: research and engineering] --> B[Reusable Scout and Guard cores]
    C[Research and run specifications] --> D[Render, test and approve]
    B --> D
    D --> E[QCA Forward: configured agent templates]
    E --> F[Scout: research only]
    E --> G[Portfolio Guard: governed execution]
    F -. Research evidence .-> G
    F --> H[Moomoo MCP]
    G --> H
    H --> I[Market and paper brokerage data]
    E -. Operational records .-> J[AI Trading Control Room: read-only]
    I -. Recorded results .-> J
```

The diagram shows the intended architecture, including conditional research delegation; it does not imply that every configured workflow was exercised during the competition.

| Reusable component | Source |
| --- | --- |
| Agent intelligence | [Scout core](agents/reusable/scout_core.md) · [Guard core](agents/reusable/guard_core.md) |
| Campaign configuration | [Specifications and schemas](agents/reusable/) · [Run examples](agents/reusable/runs/) |
| Prompt generation | [Guard renderer](tea/runspec.py) · [Scout renderer](tea/scoutspec.py) |
| Governance and deployment | [Runtime configuration](config/runtime.json) · [Deployment manifest](agents/snapshots/manifest.json) |
| Validation | [Tests](tests/) · [QCA setup and runbook](docs/) |

The reusable cores are designed to support new configurations within their supported capabilities without rewriting the whole prompt. New strategy archetypes or research capabilities may require implementation changes. Generated deployment prompts contain concrete campaign bindings. Historical competition prompts are retained separately; rendering a historical specification does not alone prove byte-exact or behavioral equivalence to the original deployment.

## Supporting technical details

<details>
<summary><strong>Offline validation and performance reproduction</strong></summary>

Run from the repository root with Python 3.11+. These commands use the standard library and require no brokerage credentials or QCA connection.

```bash
# Reported test baseline: 585 tests, 6 skipped
python3 -m unittest discover -s tests

# Render configured agent prompts
python3 -m tea.runspec render --spec agents/reusable/runs/competition-2026-11-18.json
python3 -m tea.scoutspec render --spec agents/reusable/runs/competition-research-2026-11-18.json

# Reproduce the reported performance metric
python3 -m tea.eod_nav report
```

The render commands use historical example specifications, not new trading authorizations. Local Python utilities support engineering, simulation and validation; they are not the competition execution plane.

</details>

<details>
<summary><strong>Execution scope and historical safety boundaries</strong></summary>

QCA Forward was the competition agent runtime. Guard operated every 15 minutes plus a minute-50 deadline wake under decisions 0019–0022. The schedule was archived on 27 November 2026. Human-directed agent execution and the manually initiated NVDA entry are distinct from autonomous execution.

The local practice fallback was outside scored competition execution. Two pre-window SPY probes on 17 November were unfilled. The shipped fallback is configured as `MANUAL_FALLBACK_ONLY_NO_ORDERS`, with `trading_enabled: false` in `config/risk_limits.json`.

The offline shadow cycle lacks original five-minute tapes and fails closed with `NO_TRADE_BRIEF_MISSING`. The redacted practice-account binding blocks its preflight with `ACCOUNT_BINDING_CHANGED`. Use `python3 -m tea.cli preflight` for the offline package-side report.

</details>

<details>
<summary><strong>Repository contents</strong></summary>

| Path | Contents |
| --- | --- |
| [agents/](agents/) | Agent cores, historical prompts, specs, contracts, policy pack and deployment readbacks |
| [config/](config/) | Risk, account and runtime configurations |
| [tea/](tea/) | Renderers, research, risk, validation and monitoring utilities |
| [tests/](tests/) | Offline tests and compliance checks |
| [logs/decisions/](logs/decisions/) | 36 included decision records and an index covering all 62 decisions |
| [logs/session/](logs/session/) | Recorded NLV, portfolio snapshot, QCA summary and replay fixtures |
| [data/daily/](data/daily/) | Daily bars used for backtesting |
| [docs/](docs/) | Architecture, QCA setup, runbook and supporting documentation |
| [deck/](deck/) | Presentation, notes and written report |
| [demo/](demo/) | Demonstration guide and captures |

</details>

<details>
<summary><strong>Evidence limitations and redactions</strong></summary>

- Raw QCA transcripts are not shipped. `logs/session/qca-monitor.json` is an early
  November 18 session summary; `demo/qca-runs.json` is the separate scheduled-run summary.
- The full deployment archive, five-minute tapes, one-off research drivers, earlier deck iterations, third-party Moomoo Skill ZIPs and public dashboard web source are excluded. Required external skills are referenced in `config/runtime.json`.
- Of 62 decision records, 36 are included in full subject to documented redactions. The remaining 26 are summarized in the decision index.
- Account identifiers are reduced to last-4. Private chat quotations in decision records have been replaced with factual approval
  summaries; see [REDACTIONS.md](REDACTIONS.md).
- The historical Guard run specification omits `v4-` from the filename of standing-dispatch decision 0020. The artifact is retained to preserve recorded integrity evidence.

Deployment governance includes rendering, testing, human approval, SHA-256 readback and decision logging. Consult individual records for the evidence of each deployment. This package is not a complete archive of every original runtime input or invocation.

</details>

## Disclaimer

All competition trading was conducted using simulated capital. The reported results reflect a limited paper-trading period and do not guarantee future performance or establish long-term strategy effectiveness.

The prompts, source code, configurations and research workflows are provided for educational, research and experimental purposes. The framework has not been validated for real-money trading. Users should independently review strategies, risk limits, execution controls and applicable broker and regulatory requirements. Historical competition risk settings are not recommended defaults for other accounts.

Trading securities and options involves financial risk. Stop-loss instructions do not guarantee execution prices, and long 0DTE options may lose their entire premium. Nothing in this repository constitutes investment advice, a recommendation to trade or a guarantee of financial returns.
