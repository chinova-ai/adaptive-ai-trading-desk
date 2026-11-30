"""Trading Execution Agent — competition build.

Safety posture: nothing in this package can place an order unless
`config/risk_limits.json` has `trading_enabled: true` AND the caller passes
AccountGuard, RiskEngine and the duplicate guard. Default is fully offline.
"""

__version__ = "0.1.0"
