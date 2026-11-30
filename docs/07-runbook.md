# 07 — Runbook: Setup, Daily Operations, Incidents

Menu labels are from Qoder Desktop 0.5.11; wording may shift between builds.
Where a label is uncertain it is marked **(confirm in UI)**.

---

## 1. Connect the Moomoo MCP (Desktop) — do this first

### Why it is currently not working
The connector was installed *after* the agent process started, so the running
agent loaded 0 MCP servers (`docs/01`). Separately, the endpoint requires OAuth.

### Steps
1. **Reload the agent runtime.** Quit Qoder completely (Cmd-Q) and reopen. A new
   chat alone may reuse the old worker, so prefer a full restart.
2. **Authorize the connector.**
   - Open **Settings → Connectors** (confirm label) and find **moomoo OpenAPI**.
   - Click **Connect / Authorize**. A browser tab should open at
     `https://webapi.moomoo.com/oauth2/authorize/confirm`.
   - Sign in with the **paper-trading** moomoo identity and approve the requested
     scopes. The token stays inside Qoder; do not copy it anywhere.
3. **Verify tools exist.** In a new chat, ask for the Moomoo tool list. You should
   see tools for quotes, history, accounts, positions, and orders.
4. **Verify data.** Ask for a SPY quote. Confirm a timestamp and that it is inside
   regular hours and fresh (< 60 s).
5. **Record** the tool names and schemas in `docs/03` Q1.

### If it still fails
| Symptom | Check |
|---|---|
| Still `count=0` in a new run log | connector not bound to `agent:default`; re-open Connectors and enable it for the default agent |
| 401 persists after consent | consent not completed or wrong moomoo account; retry the authorize flow |
| CORS / browser never returns | try a different browser; disable blockers; retry |
| Endpoint unreachable | `curl -sI https://mcp.moomoo.com/mcp` → expect 401, not a timeout |
| Tools exist but quotes empty | entitlement/region issue; check data subscription in moomoo |

**Never** paste a token into chat, a file, or a shell history entry. If a token
must exist for a local script, export it in the shell only:
`read -s MOOMOO_MCP_TOKEN` (no echo, no history).

---

## 2. Provision QCA Forward Mode — separate control plane

QCA is **not** the Desktop connector. Nothing is registered today
(`qoder-data.v1.json` has only the local runtime).

### Steps
1. Confirm the plan includes **Cloud Agents** (entitlement check).
2. In Qoder, open the Cloud Agents / Runtimes area **(confirm label)** and
   authenticate with a **PAT** (personal access token). Keep it in the platform's
   credential store.
3. Create a cloud **environment** with access to this repository. Record its id.
4. Register/enable a **Cloud Agent runtime** and bind it to this project.
5. Bind the **moomoo connector** to the cloud agent as well — local binding does
   not carry over.
6. Write the environment id into `config/runtime.json → qca_forward.environment_id`
   and set `status` to `READY` only after a successful test run.
7. **Smoke test Forward Mode:** run a trivial read-only task (e.g. "list files in
   this repo"). Confirm you get a cloud run id and that the run did not execute
   from this laptop.

### Acceptance
- A scheduled job fires on time and writes an audit line tagged with the cloud
  run id.
- The cloud run can read config and bars but is still gated by
  `trading_enabled=false`.

Do not enable cron jobs (`config/runtime.json → scheduler`) until M4 passes.

---

## 3. Verify the paper account

Follow `docs/02` exactly. Do not proceed if `simulated` is missing or false.

---

## 4. Daily operating procedure (ET)

| Time | Actor | Action |
|---|---|---|
| 09:00 | Human | Confirm runtime up, config unchanged, `trading_enabled` state intentional |
| 09:05 | A1 | Check universe, quote age, connector health; abort if stale |
| 09:35 | A1 | Classify regime after 3 opening bars; write brief |
| 09:50 | A2 | First entry cycle; log NO_TRADE if ambiguous |
| 09:50–15:30 | A2 | Every 5 min: evaluate, propose, submit only if all gates pass |
| 12:00 | A3 | Midday reconciliation + incident check |
| 15:30 | A2 | Hard stop on new entries |
| 15:50 | A2 | Flatten with marketable limits |
| 15:55 | A2 | Confirm flat; write handoff |
| 16:10 | A3 | Post-close reconcile + daily report |
| Weekly | Human | Review decisions, guard rejections, and thesis validity |

### Local commands (no broker writes)

| Step | Command |
|---|---|
| A1 brief | `python3 -m tea.cli brief --bars data/live/US_SPY_5m.jsonl --date YYYY-MM-DD` |
| A2 cycle (shadow) | `python3 -m tea.cli cycle --account competition --cash <cash> --equity <net> --now-et <ISO> --quote-age-s <s>` |
| A2 cycle (execute) | add `--mode execute --approval logs/decisions/<file>.md`; still requires `trading_enabled: true` |
| A3 recon | `python3 -m tea.cli recon --snapshot logs/session/<date>-paper-accounts.json --account competition --expect-open <cid>` |
| Replay | `python3 -m tea.cli backtest --strategy orb --symbol SPY --bars data/raw/US_SPY_5m.jsonl` |

`cycle` is shadow-only by default: it runs guard/risk/sizing and logs the decision
to `logs/audit/`, builds no connector payload and submits nothing. It caps new
positions per cycle at 2 (docs/05 §5) and refuses entries when the A3 recon for
the day lists any problem.

Live bars: `moomoo kline US.<SYM> --ktype 6 --num 370 --format json` (the CLI in
`~/.local/moomoo/moomoo` is authenticated separately from the MCP connector).


---

## 5. Kill switch

1. Set `config/risk_limits.json → trading_enabled: false`. This blocks new orders
   immediately at the guard layer.
2. Cancel any open orders manually in the moomoo app.
3. Flatten remaining positions with **marketable limit** orders (not market).
4. Run reconciliation and record an `INCIDENT` + decision entry.
5. Do not re-enable until the root cause is written down.

---

## 6. Incident playbook

| Incident | Immediate action | Resolution |
|---|---|---|
| Stale quotes (>120 s) | No new entries; hold exits until fresh | Check connector; if persists, skip session |
| Position mismatch | Halt new entries; recompute from broker truth | Find the untracked order; never silently adjust |
| Duplicate order detected | Halt; cancel the extra; audit | Inspect idempotency store persistence |
| Account/simulated flag unexpected | Halt everything | Re-verify account; treat as live until proven |
| Connector 401 mid-session | Halt new entries | Re-auth; do not queue orders |
| QCA job fails 3× | Fall back to Desktop runtime for reads only | Fix schedule; do not backfill orders |
| Rate limited (429) | Back off; skip cycle | Measure limit, then adjust cadence |
| Bars missing/gappy | Skip symbol for the day | Use only symbols with clean data |

Every incident gets: timestamp, symptom, guard code, action taken, owner.

---

## 7. Secrets policy

- Allowed: platform-managed OAuth/PAT, injected as environment variables at run
  time (`MOOMOO_MCP_TOKEN`, `QCA_PAT`).
- Forbidden: tokens in chat, code, config, commit messages, logs, screenshots,
  shell history, or `docs/`.
- Account IDs: stored once in `config/accounts.json`; everything else redacts to
  last 4.
- `.gitignore` already excludes `.env*`, `secrets/`, and audit logs.
- If a secret is exposed: rotate it first, then write an incident record.

---

## 8. Pre-session checklist (print this)

```
[ ] trading_enabled state is intentional and recorded
[ ] config/risk_limits.json unchanged since last review
[ ] accounts resolve; paper_test.simulated == true
[ ] connector authorized; quote age < 60 s
[ ] brief written for today; regime + active strategies present
[ ] idempotency store writable; audit log appending
[ ] last session reconciled with zero discrepancies
[ ] kill switch procedure known by the operator on duty
```
