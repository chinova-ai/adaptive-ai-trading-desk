# Architecture

```
                    ┌───────────────────────────────────────────────┐
                    │  QCA Forward Mode  (primary runtime)          │
                    │  cron: premarket / 5-min scan / flatten / EOD │
                    └───────────────┬───────────────────────────────┘
                                    │ read-only market data
                    ┌───────────────▼───────────────┐
                    │ Moomoo MCP connector (OAuth)  │
                    └───────────────┬───────────────┘
                                    │
   A1 Analyst ──brief──▶ A2 Trader ──intent──▶ OrderPipeline
                                    │            │
                                    │            ├─ AccountGuard      (paper only)
                                    │            ├─ InstrumentGuard   (allowlist)
                                    │            ├─ RiskEngine        (halts, caps)
                                    │            ├─ Sizing            (risk-based)
                                    │            └─ IdempotencyStore  (durable CID)
                                    │                        │
                                    │                        ▼
                                    │                 PaperBroker (drill only)
                                    │                 MoomooMCPClient.submit_order()
                                    │                   -> TradingDisabled (today)
                                    ▼
                        logs/audit/*.jsonl  ──▶  A3 Auditor ──▶ recon + report
                                              │
                                    logs/session/*.json  ──▶ dashboard (planned)
```

## Layers

| Layer | Module | Responsibility | Deterministic? |
|---|---|---|---|
| Config | `tea/config.py` | load + validate JSON policies | yes |
| Guards | `tea/guard.py` | account, instrument, order shape | yes |
| Risk | `tea/risk.py` | halts, exposure, count caps | yes |
| Sizing | `tea/sizing.py` | risk budget → shares | yes |
| Ledger | `tea/ledger.py` | audit, CID, idempotency, state machine, reconcile | yes |
| Execution | `tea/execution.py` | orchestration; only path to a broker | yes |
| Regime | `tea/regime.py` | session classification | yes |
| Strategies | `tea/strategies/*` | pure signal functions over bars | yes |
| Backtest | `tea/backtest.py` | offline rule validation | yes |
| Broker | `tea/broker/*` | transport (read-only) + simulator | I/O boundary |

Only the broker layer does I/O. Everything above it is a pure function of
inputs, which is why the suite runs offline and why decisions are reproducible.

## Invariants

1. No order leaves the process without `PreTradeGuard` + `RiskEngine` approval and
   a reserved `client_order_id`.
2. `trading_enabled` is read from config on every check; no cached "on" flag.
3. Exits are risk-reducing and remain allowed during loss halts; only stale data
   blocks them.
4. The real adapter has no order implementation in this build.
