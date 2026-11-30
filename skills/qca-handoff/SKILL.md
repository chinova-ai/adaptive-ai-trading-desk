---
name: qca-handoff
description: Build and validate the QCA Forward decision artifact that an entry must carry. Use after a Guard Forward session returns ENTER or NO_TRADE, before quoting the decision or arming any entry. Validates identity, template binding, scope, freshness and proposal shape. Never places or authorizes an order by itself.
---

# QCA Handoff

The decision desk is the cloud Forward session; the artifact is its export.
This skill makes the export checkable: one command says whether the artifact
would be accepted by the execution plane, and which code rejects it if not.

Under the QCA-first mandate the Guard executes in the cloud and the artifact is
the audit record. The artifact is consumed as an entry gate only by the local
fallback (`practice_cli v4-auto --qca-decision`), which stays off unless a human
re-enables it.

## Artifact fields

| Field | Requirement |
|---|---|
| `version` | `1` |
| `source` | `qca_forward_session` |
| `session_id` | `sess_…`, from the real Forward session — never invented |
| `guard_template_id` | must equal `config/runtime.json → qca_forward.templates.portfolio_guard` |
| `scout_template_id` | must equal `…templates.scout` |
| `decision` | `ENTER` or `NO_TRADE` |
| `strategy` / `symbol` | `dip_hold` (or `orb`) and a symbol inside the policy universe |
| `proposal` | required when `decision` is `ENTER`; absent or null for `NO_TRADE` |
| `decided_at_utc` | ISO-8601 UTC, within 6 hours and on the current ET session date |
| `event_ids` | non-empty list of `evt_…`, taken from the session's events |

## Steps

1. **Export.** Write `logs/session/<date>-qca-v4-decision-artifact.json` with the
   fields above, copied from the session — no paraphrase, no re-typed IDs.
2. **Validate.**
   ```bash
   python3 -m tea.qca_decision --check logs/session/<date>-qca-v4-decision-artifact.json
   ```
   `ACCEPTED` prints the session ID, decision, symbol and event count.
   `REJECTED` prints one code and exits 2.
3. **For a replay**, pass the clock explicitly:
   ```bash
   python3 -m tea.qca_decision --check <artifact> --now 2026-11-18T16:30:00Z
   ```
4. **Record** the session ID next to the fill or the skip in the session log.

## Rejection codes

| Code | Meaning | Action |
|---|---|---|
| `QCA_DECISION_UNREADABLE` | file missing or not JSON | re-export from the session |
| `QCA_DECISION_INVALID` | wrong version/source, malformed event id, `ENTER` without a proposal | fix from the session record |
| `QCA_DECISION_SCOPE_MISMATCH` | wrong template, strategy or symbol for this policy | the session ran against a different template — re-run it |
| `QCA_DECISION_STALE` | older than 6 hours or timestamp in the future | the decision no longer matches the market; re-run the session |
| `QCA_DECISION_NOT_CURRENT_SESSION` | decided on an earlier ET date | re-run the session today |

The local executor adds two more: `QCA_DECISION_REQUIRED` (no artifact was
supplied) and `QCA_DECISION_NO_TRADE` (a valid artifact that forbids entry).

## Rules

- `NO_TRADE` is a complete, successful outcome. Export and validate it; never
  regenerate a session hoping for `ENTER`.
- Never hand-edit `decided_at_utc`, `event_ids` or `session_id` to get past a
  rejection. A rejected artifact is a finding.
- Exits never need an artifact; do not create one to justify a protective exit.
- A validated artifact is evidence and, on the fallback plane, an entry gate. It
  is not a decision record and it changes no rail.
