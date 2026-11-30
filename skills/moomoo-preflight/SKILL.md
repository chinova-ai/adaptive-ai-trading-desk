---
name: moomoo-preflight
description: Verify Moomoo MCP connectivity, OAuth state, quote freshness, and account safety before any trading session. Use at the start of every session, after a connector change, or when quotes look stale. Never places orders.
---

# Moomoo Preflight

A read-only readiness check. Run it before A1 classifies a session. It never
places, modifies, or cancels orders, and never prints credentials.

## Steps

1. **Config integrity**
   - `python3 -m tea.cli preflight` must report `valid: yes`.
   - Confirm `trading_enabled` matches the intended state for this session, and
     that it is recorded in `logs/decisions/`.

2. **Runtime identity**
   - Record whether the run is QCA Forward (`config/runtime.json →
     primary_runtime`) or Desktop local. If QCA is expected but the run has no
     cloud run id, stop; the runtime is wrong.

3. **Connector**
   - Unauthenticated probe: `python3 -m tea.cli preflight --network`.
     Expect HTTP 401 with a Bearer challenge. A timeout means a network problem;
     a 200 without auth would be surprising and should be investigated.
   - In-session: tool discovery must return quote, history, account, position,
     and order-status tools. Zero tools means the agent runtime predates the
     connector install — restart Qoder and open a new chat.

4. **Freshness**
   - Request a quote for each allowlisted symbol.
   - Pass: all symbols return, max age < 120 s during regular hours.
   - Fail: write `BRIEF_ABORTED` to the session log and stand down.

5. **Account safety**
   - Resolve `paper_test`. `simulated` must be `true` and the id must match
     `config/accounts.json`.
   - Confirm `live_do_not_touch` is refused by `AccountGuard` (negative test).
   - Never display the full id; use last 4.

6. **Reconciliation baseline**
   - Read positions and open orders. They must match the last session's close-out
     (usually empty/zero). Any unexplained position is a stop condition.

## Output

Append one record to `logs/session/<date>-preflight.json`:

```json
{
  "ts": "...", "runtime": "qca-forward|desktop-local",
  "config_valid": true, "trading_enabled": false,
  "tools_found": ["..."], "quote_age_max_s": 0.0,
  "account_alias": "paper_test", "account_id_last4": "0001",
  "guard_negative_passed": true, "positions": {}, "open_orders": 0,
  "verdict": "READY | BLOCKED:<reason>"
}
```

## Rules

- On any failure: fail closed. Do not trade, do not "try once more" with a
  different account, do not relax a threshold.
- A 401 is not a bug to work around; it means consent is incomplete.
- Never paste a token into chat or a file. If a token is needed locally, read it
  with `read -s` and keep it in the environment only.
