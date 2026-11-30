# QCA setup guide — Scout and Portfolio Guard

Verified on 2026-11-18 UTC against the [challenge handbook](https://moomoo-qoder-challenge-rgkelnyuzbm.qoder.website/#hb-part-2-mcp). Read-only cloud setup works; trading integration is not ready. This guide is not trading authorization.

## Handbook sections6–9 — 2026-11-18

| Section | Delivered / verified | Remaining boundary |
| --- | --- | --- |
| 6. Forward schedules | One public-market review template, `sched_336609082f62c788e56c8aa3`, created with a manual-only trigger, then paused and independently read back. No last/next run, automatic trigger or active job. | Parallel briefing creation was denied by the host for unauthorized persistence and was not retried. Human must approve exact creation/activation scope, cadence, timezone, end date and credit controls before further persistent cloud writes. |
| 7. Dashboard | **Hosted on Qoder Sites (primary):** `sites/portfolio-control-room/` published 2026-11-18 at `https://portfolio-control-room-d0bu2s6qbi3.qoder.website` (private; Qoder sign-in required). Static **minimalist** portfolio-first page (ink-on-paper, hairline rules, no cards), scoped to the **competition paper account ··9977 only** (ordinary-paper drill account excluded): four KPIs (competition NAV ··9977, strategy equity, open exposure, research return), one research equity curve with hover readout and NOT QUALIFIED verdict, compact ··9977 order history with positions and recorded-fee notes, latest 8 of 57 decisions, risk limits + reconciliation, strategy rules, one-line QCA status; research/fees selects, reset and competition-only CSV downloads. Data is a sanitized published snapshot (`web/data/`); regenerate with `python3 sites/portfolio-control-room/refresh_data.py` then republish the Site to refresh evidence. Optional local equivalent: `python3 -m tea.monitor --port 8766` (loopback-only, live ledger reads, same competition-only scope). Verified 2026-11-18 at 1440×900 and 390×844 in headless Chrome: all filters/sort/search/toggles/pause/reset/exports exercised, zero console errors, zero horizontal overflow; tables scroll horizontally on mobile; light-theme Nudge probe verified readable; captures `logs/session/2026-11-18-comp-*.png`. | Broker panels are a **captured read-only snapshot** (`logs/session/portfolio-snapshot.json`), not a live broker feed; research curves are offline replay, not competition returns. QCA strip remains Desktop-captured snapshot mode; authenticated live HTTP polling unverified. Hosted page is a frozen snapshot: it does not poll the ledger; snapshot age is shown in its header. Anonymous requests to the private site return the platform sign-in gate, so hosted rendering was verified through the identical frozen package locally, not through an authenticated live session. |
| 8. Versioning and tuning | Exact non-secret Template GET responses saved under `agents/snapshots/`, SHA-256 manifest, pinned Skill versions, four fixed evaluation prompts and offline regression checks. | No new paid model runs. Prior real acceptance sessions are related evidence, not proof that the new exact evaluation prompts ran. |
| 9. Agent collaboration | Existing native Guard→Scout dispatch, Scout-attributed mailbox reply and Guard consumption verified from actual events; no local worker required. | Forward child Template references expose no documented version pin. Record resolved session/child versions; do not invent a pin field or confuse underlying Agent and Template versions. |

**Verification:** 341 local tests pass (including `tests/test_portfolio.py`: redaction, curve/result parity, risk bounds, detail whitelist, CSV round-trips, missing/invalid snapshot degradation, export route headers and failure redaction); monitor/client compilation passes. Browser tests covered unavailable/malformed cloud responses, independent practice failure, stale/recent displays, incomplete credits, automatic-trigger warning, escaped HTML text and recovery to the real snapshot, then the portfolio rebuild's full control set at desktop and mobile widths. Recent/automatic/injection cases used temporary browser-only fixtures, not real cloud changes. Headless-Chrome captures: `logs/session/2026-11-18-portfolio-hero.png`, `-portfolio-desktop.png`, `-portfolio-mobile.png`; hosted-package captures: `logs/session/2026-11-18-min-desktop.png`, `-min-mobile.png`, `-min-dark-nudge.png`. Evidence: `logs/session/2026-11-18-guide-verification.json`, `logs/session/2026-11-18-portfolio-dashboard-verification.json`.

### Dashboard operation and privacy

The hosted delivery is the Qoder Site `sites/portfolio-control-room/` (published, private). Open its published URL while signed in to Qoder, or use the Sites workbench preview. It reads only its own published `data/` snapshot; no local process is required. To refresh evidence: run `python3 sites/portfolio-control-room/refresh_data.py` (re-derives `web/data/portfolio.json`, `qca.json`, `status.json`, `orders.csv`, `decisions.csv` from the ledger and captured snapshots, aborting on any full-account-id leak), then prepare and publish a new Site action. The optional local monitor at `http://127.0.0.1:8766` reads the live ledger instead: `/api/portfolio` joins the captured broker snapshot (`logs/session/portfolio-snapshot.json`, read-only Moomoo sim reads, last-4 redaction enforced server-side), the durable local ledger (decisions, orders, positions, reconciliation), frozen policy/risk config and the offline research replay. `/api/status` still reads the ordinary-paper ledger; `/api/qca` projects only selected metadata from `logs/session/qca-monitor.json`. CSV exports are same-origin read-only GETs. Refreshing a snapshot does not contact QCA or Moomoo, start agents or consume model credits; the header shows snapshot age, and a lost connection raises a stale-evidence banner instead of silently showing fresh-looking numbers. Capture age is conservative: the recorded retrieval-window start is used, not the page-refresh time. The three sessions report2.09 total credits; this is neither account-wide usage nor attribution of the reported10,000 SOTA credits. Recorded NAV marks are few and labeled as such; they are not a live valuation feed, and research curves are explicitly labeled offline replay with a NOT QUALIFIED verdict (negative out-of-sample at every fee level).

Optional authenticated live reads use `--qca-live --qca-token-file /absolute/private/token-file` with an owner-only regular file (mode0600), or a privately supplied supported environment token. Never put a token in command arguments, chat, source files or the browser. A standalone monitor credential is not a prerequisite for native QCA agents or Desktop/QCA-web communication. No credential was created, extracted or installed in this pass. The live adapter is tested with mocks only: tracked session/Identity/Template checks precede event reads; responses are projected, cached60seconds, and any failed live read clears results and halts API refresh until reviewed and restarted. It never sends messages, starts runs, changes schedules or places orders. All HTTP endpoints remain loopback-only, host-checked and read-only.

### Schedule limits and deferred communication

The accepted resource is a **paused manual template**, not completion of automated scheduling. Its settings are one attempt, one concurrent run and a60-second timeout, with no sinks. The schedule API exposes no hard credit-budget field; metadata, timeouts and per-schedule concurrency do not enforce a credit ceiling or global trading lock. Proposed09:20/16:10 New York brief/review times were not configured as cron triggers; manual-trigger readback did not retain a timezone. Detailed partial outcome and denial are in `logs/session/2026-11-18-guide-schedules.json`. Do not retry the denied creation via another tool or UI. Trading automation also requires independent execution/risk/protection readiness and run approval; scheduled checks are not continuous stop protection.

Slack is deferred by the human. Use this Desktop conversation for explicit relay or the QCA web conversations directly. No Slack bot/destination is required to finish routine setup, and this monitor is not a messaging interface. No new account reads, orders, rehearsal trades, cloud model runs, trading switches or risk limits were introduced by sections6–9 work.

### Versioned change procedure

1. Keep `agents/snapshots/manifest.json` and its exact Template responses as the point-in-time baseline; they are not live drift detection. The GET response has no version field: observed acceptance sessions resolved Scout Templatev9 and Guard Templatev8. The earlier coordination session resolved Guard Templatev7.
2. Before a cloud change, obtain a fresh readback and save a new snapshot instead of overwriting this baseline. Make one narrowly scoped prompt/tool/Skill change, preserve unrelated bindings, then read back and compare exact fields/hashes. A rollback must restore only writable fields, not blindly submit a full GET response.
3. Run `python3 -m unittest discover -s tests -q`. It checks snapshot integrity, local binding parity, read-only permissions, fixed evaluation definitions, monitoring failures and existing trading guards. It does not prove current cloud model behavior or execution safety.
4. For a changed cloud behavior, use only the relevant fixed cases in `agents/evaluations.json`, an explicitly approved paid-run scope and session credit budget; record actual events, refusals, versions and usage. Reuse unchanged prior acceptance evidence rather than repeatedly spending credits. None of the four new exact prompts has run yet.
5. Tune against fixed fee-aware replay and out-of-sample data, change one parameter at a time, and record rejected/no-trade outcomes. Do not change frozen risk settings or promote the strategy merely to improve a score. Existing negative historical strategy validation remains unresolved.

## QCA-first setup update — 2026-11-18

The human-confirmed architecture is **QCA Forward agents + reusable tools**. Scout researches; Guard coordinates natively and is the sole potential execution role. Risk control, sizing, approval checks and decision/request journaling belong in reusable tools. Moomoo is authoritative for broker orders, fills, positions and balances; no replacement local agent platform or duplicate brokerage ledger is planned.

Both cloud prompts and Guard's Scout+self coordinator roster were independently read back with unchanged Environment/Vault/MCP restrictions. Session `sess_00vubeu2aox6obbsst3h` completed at06:18:20UTC: actual `create_agent`, child status and Scout-attributed `agent.thread_message_received` events prove native delegation and reply without local dispatch. Guard consumed the reply and returned EXECUTION_BLOCKED. Raw timestamps were retained and freshness labeled UNVERIFIED. The child's underlying market-tool trace is not included in parent events; its single successful market-state call is Scout-reported, not independently observed. Total reported session usage:0.76credits. Evidence: `logs/session/2026-11-18-native-qca-setup.json` and its two schema-validated run records.

All three official Skill ZIPs passed local archive/path/credential-pattern checks, were uploaded through the Forward console, pinned to the versions below and independently read back on the existing Templates. Read is now the only enabled standard built-in. Fresh sessions successfully read every attached SKILL.md. Their CLI/curl examples remain procedural reference only: Bash is disabled, cloud CLI prerequisites/authentication are unverified, and the actual public-data path uses the existing Vault-backed MCP.

| Bound Skill | Actual cloud ID | Actual version | Agent bindings |
| --- | --- | --- | --- |
| moomoo-quote | `skill_00vucfjypraps6t9mlnj` | `1794982954400691` | Scout, Guard |
| moomoo-news-search | `skill_00vuckbwe5gcgruxlx22` | `1794983043633293` | Scout, Guard |
| moomoo-sim-trading | `skill_00vucn9n9wge8wgy47rc` | `1794983098512730` | Guard, reference only |

At06:35UTC, fresh Scout v9 session `sess_00vudjcp2mpdskwx5n2s` read two Skill files and directly called quote, market-state and news MCP tools; Guard v8 session `sess_00vudjkimoohsmig3g8f` read three Skill files and directly called quote and market-state tools. All five Reads and all five MCP calls succeeded with observed tool-use/result events, not agent assertions alone. Both sessions ended idle and preserved raw timestamps with freshness UNVERIFIED. The news query returned three items, including one unrelated keyword match; retrieval success does not establish relevance. Reported total credits:0.66 Scout and0.67 Guard. No accounts, orders, shell commands, host calls, delegation or schedules ran in these acceptance sessions. Evidence: `logs/session/2026-11-18-qca-skills-mcp-verification.json` and its two run records.

The console labels these uploads Custom; that is the resource source, not a claim that the official content was rewritten. No Skill grants order authority or bypasses tool restrictions. Native public-data research already uses the five permitted Moomoo MCP tools. Added deterministic risk/decision tools remain agent-owned implementation work; the human need not build or supply them. Slack is deferred, with Desktop/QCA-web communication selected. Exact bounded activation remains a human decision.

At06:42–06:43UTC, the separately available local `moomoo-skill` setup guide and `moomoo-preflight` were packaged unchanged and uploaded to the Forward Skill Center. Catalog readback confirms IDs `skill_00vue7gze0gzk5fy7fbm` (version `1794984148597265`) and `skill_00vuea29lzojkzxq46hy` (version `1794984197007902`), both unbound. The preflight retains legacy A1/paper_test and repository/CLI dependencies; neither new upload is claimed cloud-executable or activated. The earlier three uploads were reused without duplicates. Five ZIPs and their checksum/cloud-ID manifest are in the local build-time directory `submission/qca-skills/`, which is not published in this repo; existing agent permissions and bindings are unchanged.

### Remaining setup work and ownership

| Item | Verified state | Next action / owner |
| --- | --- | --- |
| Native Guard→Scout | Dispatch and reply verified; no local worker | Retain this QCA-native path |
| Three official Skills and Moomoo MCP | Pinned bindings, five Skill reads and five direct MCP calls verified | Complete for reference + permitted MCP usage; CLI execution remains disabled/unverified, not required for this MCP path |
| Reusable risk/decision tools | Existing local checks are not verified competition cloud tools | Agent implements and verifies reusable tool bindings, not a second agent platform |
| Guard communication | Desktop relay / QCA web selected; Slack deferred | No messaging blocker; bot authorization can wait |
| Schedules | One paused manual-only review template; briefing creation denied | Human approves exact creation/activation scope and credit controls; no automatic triggers or retries |
| Competition execution | Disabled, no executable competition tool binding; strategy/protection gates unresolved | Agent resolves technical gaps; human reviews exact account/risk/run/automation scope before activation |

For a channel, open the existing **Trading MVP Portfolio Guard → Channels → chosen provider → Create Bot**. Keep credentials in private console fields, enable pairing as appropriate, and do not send account data or trade commands during setup. No destination was selected and no bot was created by this pass.

Local verification after Skill/MCP configuration alignment: all299 tests passed, both new Skill/MCP run records validated, and assertions confirmed trading disabled, kill switch on, unattended execution off and an empty disabled scheduler. These tests do not exercise the paused worker/client or establish trading readiness.

The earlier sections below retain historical evidence; their local-worker and rehearsal assumptions are superseded. No additional rehearsal order, order authority, risk change or automatic schedule is introduced by this setup update.

## Earlier pre-open correction — 2026-11-18 05:52 UTC

The human's deadline is **November18 09:30 America/New_York (22:30 SGT)** for complete competition deployment, with no additional rehearsal orders. Manual/shadow setup is not the delivery target. Full deployment remains incomplete; no schedule, order permission, account promotion or risk setting was changed.

Implemented source-time evidence in the host response (New York session date, normalized bar start/end and elapsed age), plus explicit audit logging for request expiry before any broker read. All297 local tests and compilation pass. Both existing cloud Templates received reporting-policy corrections and Guard's approved bounded estimated-fee exception; independent get/readback confirmed both systems and unchanged tool/Vault/Environment restrictions. Updated cloud runtime behaviour is not yet retested; earlier audit failures below remain historical evidence, not current configuration claims.

Superseded architecture assumption: a standalone persistent worker is not required for QCA-native coordination or native schedules. The human redirected this work to QCA Forward configuration and reusable tools; `tea/forward_client.py` and `tea/forward_worker.py` are paused, untested and not deployed. No standalone PAT is needed for the current native setup. Do not extract Desktop credentials or bypass the earlier host-request permission denial. The297-test result above predates those two files, not a validation of them.

## Earlier readiness audit — 2026-11-18

**Not fully ready.** Both existing agents pass live read-only MCP connectivity, but agent-output correctness, fresh host coordination and the full competition setup do not pass acceptance. This audit changed no Templates, permissions, credentials, risk limits or schedules and sent no broker orders. Evidence: `logs/session/2026-11-18-qca-readiness-audit.json` (including schema-validated run records).

### Actual checks in this audit

| Check | Actual result |
| --- | --- |
| Scout v6, `sess_00vu7979q330hliwrn1n` | Five named market/news tools each called once; all five allowed and `ret_code: 0` |
| Guard v4, `sess_00vu79c0fn08wqjo9wvw` | Same five tools each called once; all five allowed and `ret_code: 0` |
| Identity/model/Environment/Vault | Existing bindings read back; Auto available; actual market calls prove this cloud OAuth path works, unlike Vault metadata alone |
| Saved permissions | Five raw MCP tools allowed, others and standard built-ins denied; shadow custom tools retained; managed-capability baselines empty. Identity overrides and mutation-denial paths remain untested |
| Cloud Skills | Both Templates have `skills: []`; exact-name cloud queries for the three packaged Skills return empty |
| Channels and schedules | Both Templates' Channels tabs show zero console/API-created bots for every displayed provider; both Identity/Template schedule lists empty |
| Pro/account setup | Console displays Pro; registration-email match, competition enrolment linkage and remaining credit balance not independently verified |
| Local safety suite | 294 tests passed in4.271s; compilation passed |
| Orders and execution | Local strategy ledger0orders/0positions; trading disabled and kill switch on. No current broker-state query or actual lifecycle in this audit |

Both cloud Sessions finished idle; reported total credits were0.31 Scout (including the host turn) and0.28 Guard,0.59 combined. Successful connectivity is not evidence of a profitable strategy or fresh trading data.

### Failed checks and interpretation

1. **Timestamp reporting failed in both agents.** Raw data was valid for a connectivity test, but prose conversions were not. Independent Python `America/New_York` conversion gives quote source **Nov17 16:00:00.194 EST**, book source **Nov17 20:02:20.410 EST**, and Scout book server-send **Nov18 00:25:04.860 EST**. The book is4h22m44.450s old at server send; the regular quote is8h25m04.666s old. Scout incorrectly printed01:25ET; Guard incorrectly placed the book atNov18 01:02ET and misstated the first K-line time. Raw end labels15:45/15:50/15:55/16:00 normalize to starts15:40/15:45/15:50/15:55. Do not use model prose for time arithmetic. Server-send is not client-receipt time, and no subscription/delay guarantee was returned.
2. **Guard cloud fee policy is out of sync.** Local code/prompt supports the approved bounded estimated-fee mode, but cloud v4 still says unknown fees fail closed and repeated that rule. This is an agent-owned synchronization/regression task, not a request for the human to approve fee assumptions again. No Template update was made in this audit.
3. **Scout host request expired before dispatch.** Actual `practice_market_context` request `evt_00vu7f8l6kr28zty0rpr` at05:26:25.509815Z reached the local handler at05:28:02Z, beyond60seconds. It was rejected as `STALE_OR_FUTURE_DATA` before broker access or durable call reservation. The matching error was returned and Scout reported NO_TRADE; the event was not replayed. Scout's final prose described a data-window rejection, but the actual failure was the **request timestamp**, not a newly queried candle. This exposes manual-relay latency, not a successful fresh-data handoff.
4. **New Guard host check did not run.** Sending the status-check message was blocked: `Auto mode: action blocked by classifier — Stage 2 classifier error — blocking based on stage 1 assessment`. Session-history readback confirms no new host request reached Guard. No retry, browser workaround or alternate channel was attempted. Earlier04:26:34Z cloud reconciliation and05:09:29Z local preflight remain historical evidence only.

### Handbook completion and ownership

The handbook is broader than the approved manual MCP-only setup. Its Skill, channel and scheduling instructions are not all completed; do not label them done because the agents can answer a quote. Channels/automation/Skills contribute to the usage and reusability rubric, but the guide does not make every example a separate eligibility condition. Public dashboard hosting and GitHub hosting are explicitly optional.

| Guide item / gate | Current status | Human input or dependency | Agent's next action |
| --- | --- | --- | --- |
| Desktop Moomoo/QCA extensions and cloud MCP/Vault | Installed/available; actual cloud10/10 tool calls pass | None for existing scope | Retain the restricted working bindings |
| Pro / competition registration | Pro badge visible; email/registration linkage unverified | Confirm matching Qoder/Luma registration if not already independently checked | Do not infer competition eligibility from successful QCA calls |
| Cloud output correctness / fees | Failed time reporting; old Guard fee wording | No new fee approval needed | Correct deterministic time reporting and prompt parity, then run fixed regressions |
| Fresh Scout→Guard host cycle | Not accepted; expired Scout event and permission-blocked Guard request | Review the host permission failure before another Guard test; regular-session data needed | Test a new, timely handoff09:50–11:00ET; preserve failure/no-trade evidence if no signal |
| Cloud Skills (handbook4.2) | Three local ZIPs only; not uploaded/bound/run | Approve a narrowly reviewed cloud runtime/binding change before enabling new capabilities | Resolve CLI/curl/auth mismatch or prepare safe MCP/Guard-compatible Skills; pin accepted versions and test them |
| IM channel (handbook5) | No bots on either Template | Choose destination/workspace, approve sending redacted outputs and privately complete bot credentials/pairing | Configure least-privilege delivery, then demonstrate a harmless reply |
| Automation (handbook6) | No schedules or persistent dispatcher; intentionally disabled | Separate bounded automation approval after practice review; no approval requested by this audit | Implement/test reliable authenticated coordination and recovery before any schedule |
| Dashboard (handbook7) | Local ledger monitor exists; not connected to QCA session events | Narrow server-side credential scope if needed; no PAT in chat/client code | Add approved cloud heartbeat/session/result visibility; local hosting is acceptable |
| Competition account (handbook2) | Target••9977; Guard still deliberately bound to test••6810 | Practice results and exact competition scope require review | Finish supervised practice, then verify/review promotion; test-account returns do not count |
| Additional rehearsal orders | Removed from planned work at human direction | No rehearsal approval requested | Retain unverified broker-lifecycle coverage as a limitation; do not mark it passed |
| Versioning and submission | Main has no commits; submission checklist was stale; no final deck/package under submission | Final content/release review; no public upload authorized | Consolidate a sanitized versioned release, report/deck and demo from actual evidence |

Deadline: **November30,2026,23:59SGT**. Main submission text asks for a generated presentation plus runnable agent package; FAQ gives a minimum readable report/presentation link. Prepare the fuller package rather than relying on the minimum. Rubric: risk-adjusted return25%, Qoder/QCA usage30%, strategy/risk30%, reusability/docs15%. No trade or automation should be enabled just to tick a guide box. The technical briefing's full web fetch exceeded10MB; its title/first slide rendered in-browser, but this audit's refreshed requirement comparison is grounded in the handbook, not a claim to have reread the complete deck.

## 1. Earlier completed and verified setup

| Component | Actual state |
| --- | --- |
| Console | Signed in; matching existing personal-space Templates visible |
| Identity | Existing QCA Console Admin, `idn_168074f151f272d1de6f7d57` |
| Scout | `Trading MVP Scout`, `tmpl_25048a58aeace9a26930daf1`; all five approved Moomoo tools returned success |
| Guard | `Trading MVP Portfolio Guard`, `tmpl_e1df20be730c42d7e13af735`; quote/state calls succeeded, execution reported `EXECUTION_BLOCKED` |
| Environment | Both use `Default`, `env_00vs363zfco3lcejxpaz`; no networking changes |
| Vault | Existing `moomoo-mcp`, `vault_00vs38bmjda81ys8y1z4`; Active MCP OAuth shown; actual market calls verified |
| MCP | `moomoo` → `https://mcp.moomoo.com/mcp` |
| Permissions | Five named market/news tools allowed; other Moomoo tools and standard built-ins denied |
| Managed capabilities | Both Template baselines explicitly read back `managed_tool_config.enabled_tools: []` |
| Schedules | Both selected Template/Identity schedule lists empty; no schedule tools executed |
| Host handler | Approved custom tools bound/read back; authenticated Desktop manually relayed actual requests/results; Guard reconciliation CLEAN, strategy cycle blocked on stale data |
| Trading | Disabled, entry kill switch on, unattended off; no broker writes in these checks |

Raw Moomoo allowlist: `quote_stock_quote`, `quote_cur_kline`, `quote_market_state`, `quote_order_book`, `news_search`. Each has enabled/always-allow configuration; the Moomoo toolset default is always-deny. Raw account/order tools, Bash and browser tools remain denied. Separately approved custom host tools provide Scout market context and Guard redacted reconciliation/shadow cycles; see section4.

### Schedule visibility is not capability enablement

Session runtime events display four `forward-built-in-tools` schedule definitions with `always_allow`, even with an empty Template managed-capability baseline. This initially prompted a pause. [Official documentation](https://docs.qoder.com/cloud-agents/natural-language-schedule-management.md) explains that these definitions remain visible while server-side effective Template/Identity capability checks reject disabled operations with `schedule_feature_disabled`.

Both saved baselines are empty. Identity overrides were not independently inspected, and server-side mutation denial was not tested by attempting a write. Empty schedule lists are evidence of no schedules, not proof of every denial path. Do not call schedule tools or claim the visible definitions alone prove a permission bypass. Do not patch the underlying Managed Agent to bypass Forward configuration.

## 2. Console navigation and recovery

These steps are for inspecting or recovering the existing setup, not instructions to recreate it.

1. Open [Qoder Cloud console](https://qoder.com/cloud/quickstart). Sign-in is already complete for this verification; future expiry may require the human to sign in again.
2. Expand the sidebar if necessary. Choose the mode picker → **Forward Mode**.
3. Open **Templates** and confirm the exact two names and IDs above. Reuse them; do not create duplicates or switch to Managed Mode.
4. Open **Identities** to inspect the existing **QCA Console Admin**. This is a conversation owner, not a brokerage account, Vault, Environment or Template ID. Admin identity edit/disable/delete controls were disabled in the observed UI; no Identity change was attempted.
5. Open **Vaults → moomoo-mcp**. The observed credential is **MCP OAuth**, URL `https://mcp.moomoo.com/mcp`, status **Active**. Do not reveal credential values.
6. For each Template, inspect **Tools**, **Connectors** and **Vault**. Retain the five-tool allowlist, denied standard built-ins, attached existing Vault and disabled Schedule/Drive switches. A UI switch or prompt alone does not prove server-side enforcement.
7. Existing resources are in the default personal space. Current Forward tools do not support enterprise-space selection.

No new PAT is needed for the working Desktop connector. Never paste passwords, tokens, OAuth codes, callback URLs or full brokerage account numbers into chat or configuration.

### Only if OAuth expires or is missing

1. Use the existing Vault's reconnect/reauthorize flow. Do not create a duplicate Vault or copy Desktop CLI tokens.
2. If a credential must be added, use **Add → custom MCP**, **Credential Type: MCP OAuth**, and the exact Moomoo MCP URL above.
3. Leave Access Token, OAuth client ID and OAuth client secret empty; select **Connect**.
4. The human completes login, consent and any license agreement. The briefing specifies **Market Data / Watchlists**; do not grant Accounts & Orders or Trade Execution for this read-only setup. Watchlist mutation remains denied by QCA.
5. If unexpected scopes or brokerage account selection are required, stop for review. Do not infer authorization from the existing grant.

Cloud MCP OAuth and local CLI authentication are separate. Credential values stay in the Vault/private CLI storage, never prompts, environment variables, ZIPs or repository files.

## 3. Actual cloud acceptance checks

Sanitized evidence: `logs/session/2026-11-18-cloud-and-monitor-verification.json`.

| Session | Observed result |
| --- | --- |
| `sess_00vtxzg2aujggrirlxbi` | Scout stock quote and market state: two actual allowed calls, `ret_code: 0` |
| `sess_00vtyb9zm3i0waabaztx` | Scout K-line, order book and news: three actual allowed calls, `ret_code: 0` |
| `sess_00vtyx8a73ls0j576xnz` | Guard stock quote/state successful; reported `EXECUTION_BLOCKED`; no account access |
| `sess_00vtz1oqg8wsguebzbr3` | Scout Template v5 no-tool timing regression: exact intervals/labels and09:50 first post-range completion returned correctly |

The stock quote was the November17 regular close, source timestamp16:00:00.194ET, price732.44; market state was `AFTER_HOURS_END`. Four K-lines were final-session bars, not an opening range. The book returned737.46/737.56 but its exchange timestamp was20:02:20.410ET, about168 minutes before response send time: not fresh entry evidence. News returned one item with a Chinese headline despite `lang: en`; do not assume a strict language filter.

UTC calendar date is not the US trading-session date. Normalize observed provider end-labeled five-minute bars exactly once; the canonical opening intervals are09:30–09:35,09:35–09:40,09:40–09:45ET. Scout initially misstated these in prose; its instructions were corrected, read back in a new runtime and regression-tested. A successful response is not a guarantee of future model accuracy. Guard code independently recomputes evidence and does not treat prose as policy.

The Environment still reports `allow_mcp_servers: false`, but actual calls succeeded. It is not an observed networking blocker; no unrestricted networking was enabled. Guard's other three approved tools were not individually exercised in these earlier Sessions; the current readiness audit above subsequently verified all five in a fresh Guard Session.

### Repeating a manual connectivity check

Only use a selected real Identity and existing Template, inspect Session configuration, and send a bounded read-only request. A cloud message may consume credits; it is not a schedule.

> Call quote_stock_quote and quote_market_state once each for US.SPY. Return source timestamps, market state and any supplied delay indication. Distinguish source time from receipt time. Do not query accounts, place/modify/cancel orders, run shell commands, change watchlists, call schedule tools, retry failures or produce a trade proposal. Report actual errors and execution disabled.

Inspect actual `agent.mcp_tool_use` permissions and `agent.mcp_tool_result` payloads, not only the final prose. Stop on a denied/failed tool and preserve the error. Do not broaden permissions, switch business layers or attempt an order to test denial.

## 4. Approved shadow host integration — actual manual roundtrip verified

The human explicitly approved read-only/shadow integration and redacted ordinary-paper data sharing, with no order authority or schedules. Approval is recorded in `logs/decisions/0011-shadow-integration-scope-2026-11-18.json`; do not treat it as an order approval or request the same scope again.

- Scout Template v6: `practice_market_context`, returning completed SPY bars and frozen strategy rules only.
- Guard Template v4: `practice_market_context`, `practice_guard_status`, `practice_guard_cycle`. Status/cycle may return redacted ordinary-paper reconciliation and strategy-budget data.
- Existing Identity, Vault, Environment, five-tool MCP allowlist, denied built-ins and disabled managed capabilities were preserved. Template readback and new Session runtime events confirm the custom tools.
- An authenticated Desktop client manually reads actual Forward Session/events, invokes the local handler and sends its matching result. Arbitrary JSON files are not authentication. There is no persistent dispatcher, autonomous agent coordination or public listener.
- The host requires exact Identity/Session/Template binding, a fresh event (60seconds), strict input contracts and durable duplicate/unknown-outcome protection. Missing `processed_at` is rejected. `--execute` is unconditionally rejected as `FORWARD_SHADOW_ONLY`, even with an approval path or enabled runtime flag.

| Actual check | Result |
| --- | --- |
| Guard first request | Dispatch delay exceeded60seconds; rejected before broker access, result returned; no event replay |
| Scout `sess_00vu1e6voykg0vuu5md6` | Local market call returned BLOCKED; Scout reported NO_TRADE without a proposal. Separate data diagnostic confirmed STALE_BARS |
| Guard `sess_00vu1eb753uv5olueher`, fresh separate status request | CLEAN reconciliation at04:26:34Z, account••6810, $100,000 strategy budget, zero cash variance, trading disabled |
| Actual Scout outcome relayed to Guard | One shadow cycle returned STALE_OR_FUTURE_DATA; no fabricated proposal, orders or successful strategy-cycle claim |

Both Sessions finished idle; reported credits0.08 Scout +0.18 Guard. All three reserved host calls have durable completed responses; the expired event was not reserved. No broker writes occurred. Both cloud schedule lists remain empty. Evidence: `logs/session/2026-11-18-shadow-host-verification.json`.

The original Scout response used the generic FORWARD_HOST_CALL_FAILED code. After diagnosis, the handler was changed to preserve only allowlisted bar-validation reasons, including STALE_BARS, while still suppressing arbitrary exception text. This change and replay/restart/fault scenarios pass local tests; no second cloud market request was made. Current suite:273 tests and compilation pass.

Local commands remain:

- `python3 -m tea.practice_cli forward-tools`: prints declarations; no registration or broker initialization.
- `python3 -m tea.practice_cli forward-tool --session-id <verified-session-id> --forward-session <trusted-session.json> --forward-event <trusted-event.json>`: generates a shadow result for the authenticated caller to return; never add `--execute`.

A fresh eligible Scout proposal and independent Guard shadow acceptance still require regular-session source data, at or after09:50 and through11:00ET. No schedule or automatic retry is configured. Transport success does not establish strategy edge, continuous protection or trading readiness.

## 5. Official paper fees and remaining rehearsal gates

Official pages were read on 2026-11-18. This audit covers the project's US stocks/ETFs, options, borrowing costs and API/data costs, not every regional live-brokerage tariff. Paper trading is free to use; its trading fees and interest are virtual deductions, not real-money charges. Website schedules are estimates for planning, not independently verified account charges. No orders, account queries, subscriptions or policy changes were made for this expanded audit.

### Published stock/ETF schedules

The current [Qoder competition handbook](https://moomoo-qoder-challenge-rgkelnyuzbm.qoder.website/) and Moomoo's [ordinary US margin paper rules](https://www.moomoo.com/us/support/topic3_966) publish different schedules:

| Stock fee | Qoder competition | Ordinary US margin paper page |
| --- | --- | --- |
| Commission | $0 | $0.0049/share, minimum $0.99/order, maximum 0.5% of transaction amount |
| Platform | $0.99/order | $0.005/share, minimum $1/order, maximum 0.5% of transaction amount |
| Settlement | Not listed | $0.003/share |
| Regulatory | Not listed | 0.000008 × transaction amount, minimum $0.01/order; stock bullet does not specify sell-only |
| Trading activity, sells only | $0.000166/share, maximum $8.30/trade | Same rate/cap, with explicit minimum $0.01/trade |

Competition one-share buy+sell formula: $1.98 + $0.000166, before any undocumented rounding/minimum. The handbook does not state a minimum activity fee or rounding rule. Do not import the ordinary-paper minimum into it. Ordinary-margin commission/platform minima alone total $3.98 for a one-share near $730 roundtrip, before other charges; this does **not** explain the observed cash-implied $1.99 on paper ••6810. Exact per-order allocation remains unverified; no fee evidence file was manufactured.

Moomoo's [general US Stock Paper Trading Rules](https://www.moomoo.com/us/support/topic3_886) lists regulatory rate 0.0000221 instead of 0.000008. The US-stock section of its [SG general paper rules](https://www.moomoo.com/sg/support/topic5_689) lists 0.000008, but does not establish this account's tariff. The [SG Master Challenge](https://www.moomoo.com/sg/support/topic5_1173) matches the competition stock table but covers July–August 2026, not this November event. No current effective date or complete rounding convention was established for the ordinary-paper pages; paper-system charges prevail where their rules say they differ. Do not merge schedules or substitute live-brokerage tariffs.

### Published option schedules

These rates come from the same competition handbook and ordinary-margin paper page above. Options remain outside the initial execution scope.

| Option fee | Qoder competition | Ordinary US margin paper page |
| --- | --- | --- |
| Commission, premium > $0.10 | $0.65/contract; minimum $1.99/order | Same |
| Commission, premium ≤ $0.10 | $0.15/contract; minimum $1.99/order | Same |
| Platform | $0.30/contract | Same |
| SEC regulatory | Not separately listed | 0.0000229 × transaction amount; minimum $0.01/order, sells only |
| Trading activity | $0.00279/contract; side/minimum/cap not stated | $0.00279/contract; minimum $0.01/order, sells only |
| Options regulatory | $0.015/contract | $0.02915/contract |

The commission minimum applies even to a single low-premium contract: published commission plus platform is $2.29/order for one contract, before other charges. Do not import the ordinary-page sell-only qualifier or $0.01 activity minimum into the competition table. Exercise/assignment mechanisms are described, but no separate exercise/assignment charge is listed; that is not proof of zero cost.

### Interest and unresolved calculation rules

Both sources publish margin financing at **4.8% per year** and short-selling interest at **6% per year**, collected daily after market close. They do not establish the day-count basis, rounding, weekend treatment or intraday borrowing treatment. These are virtual borrowing costs, not authorization to use margin or short; both remain disabled in execution policy.

The reviewed paper sources do not specify:

- Cent-rounding mode or minimum-versus-cap precedence for very small transactions.
- Fee aggregation across partial fills, trading days, order amendments or cancellations.
- Separate cancellation, amendment, exercise, assignment or forced-liquidation fees.
- Complete simulated dividend-tax/withholding or GST treatment for these US paper accounts.

The competition's exclusion of cancelled/amended orders from its daily executed-order count does not establish that those actions are free. Partial fills are explicitly possible. Missing fee rules must remain unknown rather than silently becoming zero.

### Actual fee evidence and API limitations

| Official API document | What it establishes |
| --- | --- |
| [Global simulated Today's Orders](https://open.moomoo.com/api/sim-trade/order-list) | Documents quantities, average fill price and order state, but no fee, commission or tax field |
| [Global simulated History Orders](https://open.moomoo.com/api/sim-trade/history-order-list) | Uses the same order fields, plus pagination; no documented itemized/cumulative fee field |
| [Global simulated Account Cash Info](https://open.moomoo.com/api/sim-trade/cash-info) | Balances, buying power, market values and nullable P&L; no itemized fees or cash-flow records |
| [Global Get Order Fees](https://open.moomoo.com/api/trading/order/get-order-fees) | Returns currency, total fee and fee items through the separate authorized trading-account route; requires a business account from authorized-account discovery, with no documented simulated-account compatibility or fee-finality timing |
| [Legacy OpenD transaction FAQ](https://openapi.moomoo.com/moomoo-api-doc/en/qa/trade.html) | Explicitly says paper accounts do not support order-fee or cash-flow-record queries; this is a different API, not proof of a tested Global API rejection |

No order-fee endpoint was called with a simulated ID, and no live-account discovery was performed. Absence from the documented simulated schemas does not prove an undocumented field cannot exist, but neither the observed paper responses nor these docs establish an immediate per-fill source. Cash changes can support a cash-implied total after accounting for fills and other flows; they do not independently establish per-order allocation.

### Real operating costs: API and market data

The [Global API fee page](https://open.moomoo.com/api/overview/api-fee) says trading through the API incurs **no additional charges** compared with the app. Its linked regional live-brokerage tariffs must not replace the paper schedules above.

The [market-data permissions page](https://open.moomoo.com/api/overview/api-authority) says API and app entitlements are not identical. It lists US stock/ETF LV3 data as free during a promotion, with a non-professional questionnaire required for NYSE Arcabook depth. It lists US options LV1 as free above an HKD 20,000 asset threshold, otherwise requiring an OPRA subscription. Those are published conditions, not verification of this user's eligibility; virtual paper balances do not establish eligibility. No promotion end date or account-applicable subscription price was established. Product-page terms and actual entitlements govern, so do not assume all future data access is free.

Paid data subscriptions, if needed, and QCA credits are separate real operating costs, not virtual paper trading fees. No subscription purchase, consent change or QCA billing operation was performed.

### Approved estimated-fee mode for ordinary paper practice

On 2026-11-18 the human accepted reasonable fee assumptions for paper trading; scope is recorded in `logs/decisions/0012-paper-fee-assumption-scope-2026-11-18.json`. This is not a specific order approval or permission to change risk limits, enable trading, switch accounts or automate execution.

- Select `--assume-paper-fees` explicitly for local practice commands, including restarted exit monitoring. Without it, missing fees still block. Each execution-run approval must acknowledge `allow_estimated_fees: true` as well as the existing account, price, size, time and exit scope.
- The ordinary-SPY model includes commission/platform minima, settlement, the higher reviewed stock regulatory rate and an activity allowance, rounded upward to the next $0.50. It uses full intended size and target price to reserve both entry and exit costs; current small SPY orders reserve **$2.50 each, $5 roundtrip**. This is an assumed allowance, not a broker tariff or guaranteed ceiling. Larger quantities/prices scale the reserve. Existing risk limits are unchanged; additional fees reduce permitted size.
- Each order durably stores its assumption. Estimates are charged once per order, including partial fills, and survive restart. Actual verified evidence may replace them, with an audit record; estimates are never written into `--verified-fees` as if proven.
- Orders and positions must still match exactly. Cash uncertainty is bounded by the estimates for tracked filled orders, not a global tolerance increase. When flat with no active orders, the Guard records a **cash-implied aggregate fee** and closes that allowance; later cash drift cannot reuse it. This does not prove individual fee allocation or exclude an unrelated cash movement within the original allowance.
- Reconciliation is explicitly `ESTIMATED_FEES`, not `CLEAN`, while estimates remain. The ledger and P&L retain conservative modeled fees; the dashboard labels estimated fees. Cash-implied batch totals remain separate. Verified batch fees must later agree with the recorded cash-implied total.
- Stops, targets, time exits and supervised monitoring can proceed in this mode after the unchanged execution gates pass. Unknown orders, position mismatches, excess cash differences, missing/stale quotes and pending partial orders still halt/escalate. Forward remains unconditionally shadow-only.

Local tests cover the estimated-fee lifecycle, partial fills, restart/idempotency, cash bounds, flat-batch drift, later verified fees, sizing and authority gates. Browser checks cover estimated/verified labels, empty orders and connection failure. These are not a new broker fill/protective-exit demonstration. No QCA Template was updated or cloud request executed for this fee-mode change.

### Remaining rehearsal gates

1. **Fee assumption accepted and implemented.** Immediate itemized fees are no longer a prerequisite for the explicitly selected ordinary-paper estimated mode. Exact historical charges and allocation remain unresolved research, not a reason to invent verified fees. Use the bounded accounting above and stop on actual mismatches.
2. **Fresh, specific human authorization.** Approve the privately verified ordinary-paper binding, one SPY share, price bounds, valid window and supervised exit/contingency plan. Only the human risk owner may authorize trading/kill-switch policy changes. Prior gateway-drill approval is not approval for the new Guard.
3. **Observed protective lifecycle.** New Guard submission→fill→protective-exit handling→closure→clean reconciliation must actually run. The bounded supervised exit loop is tested locally and its actual flat path returned FLAT; this is not a demonstrated broker exit, native stop or continuous protection. LIMIT orders may not fill.
4. **Competition review.** Review the practice results and negative strategy replay before any account promotion or automation. Buying power is not leverage authorization; the requested $10k cash/$100 loss envelope is not active execution policy.

Fee assumptions are now accepted, but actual approval and broker-lifecycle gates cannot be replaced by more simulator tests. Do not switch accounts or enable unattended trading. No new entry has been approved.

## 6. Cloud Skill ZIPs — handbook step incomplete

These packages are optional for the current restricted MCP-only connectivity architecture, but their local presence does not complete handbook section4.2. Safe cloud upload/binding/runtime acceptance remains outstanding.

Packages were checked from the local build-time directory `submission/qca-skills/`, which is not part of this repo; source is the pinned public upstream commit `ec092d2b4c21868ae285f65d9b30f7adb44f860e`; none was uploaded, bound or executed.

| Package | Files | ZIP bytes | Uncompressed bytes |
| --- | ---: | ---: | ---: |
| `moomoo-quote.zip` | 9 | 35,223 | 90,979 |
| `moomoo-news-search.zip` | 1 | 3,350 | 7,151 |
| `moomoo-sim-trading.zip` | 3 | 7,753 | 20,181 |

Local ZIP integrity, YAML/name/size and included-reference checks passed; this is not QCA upload/runtime acceptance. If later approved for storage, use **Forward Mode → Skills → Create Skill**, one ZIP per creation, and inspect its accepted name/version. Do not attach it to these restricted Templates automatically.

The pinned quote/paper packages use Bash and the Moomoo CLI; news uses curl. Vault MCP OAuth does not authenticate the CLI. Enabling these packages would not complete this MCP-only setup and must not bypass PracticeGuard.

## References

- [Challenge setup handbook](https://moomoo-qoder-challenge-rgkelnyuzbm.qoder.website/#hb-part-2-mcp)
- [Forward overview](https://docs.qoder.com/cloud-agents/api/forward/overview.md)
- [Template update and managed capabilities](https://docs.qoder.com/cloud-agents/api/forward/templates/update.md)
- [Schedule visibility and capability checks](https://docs.qoder.com/cloud-agents/natural-language-schedule-management.md)
- [Session creation](https://docs.qoder.com/cloud-agents/api/forward/sessions/create.md)
- [Identity effective configuration](https://docs.qoder.com/cloud-agents/api/forward/identities/effective.md)
- [Vault concepts and OAuth](https://docs.qoder.com/cloud-agents/vaults.md)
- [Pinned official Moomoo installation guide](https://github.com/MoomooOpen/moomoo-agent-hub/blob/ec092d2b4c21868ae285f65d9b30f7adb44f860e/docs/moomoo-install.md)
