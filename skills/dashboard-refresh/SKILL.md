---
name: dashboard-refresh
description: Refresh the published portfolio dashboard snapshot from the ledger and captured QCA cycle reports, then republish the Qoder Site. Read-only against the broker; aborts on a full-account-id leak. Use after a session or a cycle batch.
---

# Dashboard Refresh

The dashboard is a snapshot, not a live feed. It reads its own `data/` files
and shows capture age. Refreshing contacts neither QCA nor Moomoo, starts no
agent and spends no credits.

## Refresh

The published page only ever shows the last `qca_capture.json` that was built, so
"republish" alone re-renders old evidence. Capture first, then build:

```bash
# 1. export the schedule runs (QCA tools)      -> data/runs-export.json
# 2. reports that missed a run's stream timeout -> data/run-extras.json
# 3. read positions/cash/orders (Moomoo sim)    -> data/broker-snapshot.json
python3 sites/portfolio-control-room/capture_runs.py
python3 sites/portfolio-control-room/build_snapshot.py
```

`capture_runs.py` merges the cycle reports with the broker block, so the account
panel shows fills that landed after the cycle report was written. It exits with
`REDACTION_FAILURE` if an account id or a 15-digit token reaches the capture;
that is a stop, not a warning — check what introduced it before rerunning.

The local-ledger variant (`refresh_data.py`) is only for the fallback plane; it
does not read QCA and will make the QCA dashboard stale.

## Republish

Publishing is a manual human step. Prepare the site, review the preview, then
publish through the Sites workflow. Do not auto-publish on a schedule: a publish
is the moment the evidence becomes visible to judges and to the user.

## Order of work

1. Close the session (fills reconciled, cycle reports captured).
2. Refresh the snapshot.
3. Confirm the header's capture age matches the session just closed.
4. Republish.
5. Note the publish time next to the session in the run log.

## Rules

- Never hand-edit `web/data/*.json`; if a number is wrong, fix the source and
  regenerate.
- Never widen the account scope to make a panel populate.
- A stale banner is honest output. Leave it rather than backdating a capture.
- The dashboard grants no authority: it displays positions, orders and decisions,
  and cannot place, modify or cancel anything.
