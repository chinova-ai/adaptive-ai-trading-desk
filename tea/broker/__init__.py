"""Broker adapters.

- `MoomooMCPClient`: real connector transport. READ-ONLY in this build.
- `PaperBroker`: deterministic local simulator for lifecycle drills and tests.

Order submission against the real broker is intentionally not implemented yet.
It stays blocked until the paper lifecycle test in docs/04 is approved and run.
"""
from .mcp_client import MoomooMCPClient, MCPUnauthorized, ReadOnlyViolation, TradingDisabled
from .paper_broker import PaperBroker

__all__ = ["MoomooMCPClient", "MCPUnauthorized", "ReadOnlyViolation",
           "TradingDisabled", "PaperBroker"]
