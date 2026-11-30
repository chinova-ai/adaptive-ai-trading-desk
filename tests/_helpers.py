"""Shared test fixtures. Builds Config variants without caching or I/O side effects."""
from __future__ import annotations

import copy

from tea.config import Config


def make_config(*, trading_enabled: bool = True, resolve_accounts: bool = True,
                paper_id: str = "PAPER-TEST-0001",
                competition_id: str = "PAPER-COMP-0002", **risk_patch) -> Config:
    base = Config.load()
    risk = copy.deepcopy(base.risk)
    risk["trading_enabled"] = trading_enabled
    for dotted, value in risk_patch.items():
        node = risk
        parts = dotted.split("__")
        for p in parts[:-1]:
            node = node[p]
        node[parts[-1]] = value

    accounts = copy.deepcopy(base.accounts)
    if resolve_accounts:
        accounts["accounts"]["paper_test"]["account_id"] = paper_id
        accounts["accounts"]["competition"]["account_id"] = competition_id
    else:
        # Stay hermetic: ids recorded in the real config must not leak into
        # tests that assert the unresolved-account path.
        accounts["accounts"]["paper_test"]["account_id"] = None
        accounts["accounts"]["competition"]["account_id"] = None
    return Config(risk=risk, instruments=base.instruments, accounts=accounts, runtime=base.runtime)
