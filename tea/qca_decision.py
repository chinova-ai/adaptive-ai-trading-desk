"""Verified QCA Forward decision artifact; entries require one, exits do not."""
from __future__ import annotations

import argparse
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from .models import ET

ROOT = Path(__file__).resolve().parent.parent
MAX_AGE_SECONDS = 6 * 3600
SESSION = re.compile(r"sess_[A-Za-z0-9_-]{1,120}")
EVENT = re.compile(r"evt_[A-Za-z0-9_-]{1,120}")


class QcaDecisionError(ValueError):
    pass


def load(path, *, policy, runtime, now):
    try:
        data = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        raise QcaDecisionError("QCA_DECISION_UNREADABLE")
    templates = runtime["qca_forward"]["templates"]
    events = data.get("event_ids")
    if (data.get("version") != 1 or data.get("source") != "qca_forward_session"
            or not isinstance(events, list) or not events
            or not all(isinstance(e, str) and EVENT.fullmatch(e) for e in events)
            or not SESSION.fullmatch(str(data.get("session_id", "")))
            or data.get("guard_template_id") != templates["portfolio_guard"]
            or data.get("scout_template_id") != templates["scout"]):
        raise QcaDecisionError("QCA_DECISION_INVALID")
    strategy = policy["strategy"]
    name = "dip_hold" if strategy.get("name", "").startswith("dip_recovery") else "orb"
    if data.get("strategy") != name or data.get("symbol") not in strategy["symbols"]:
        raise QcaDecisionError("QCA_DECISION_SCOPE_MISMATCH")
    if data.get("decision") not in {"ENTER", "NO_TRADE"}:
        raise QcaDecisionError("QCA_DECISION_INVALID")
    try:
        decided = datetime.fromisoformat(str(data["decided_at_utc"]).replace("Z", "+00:00"))
    except (KeyError, ValueError):
        raise QcaDecisionError("QCA_DECISION_INVALID")
    if decided.tzinfo is None or not 0 <= (now - decided).total_seconds() <= MAX_AGE_SECONDS:
        raise QcaDecisionError("QCA_DECISION_STALE")
    if decided.astimezone(ET).date() != now.astimezone(ET).date():
        raise QcaDecisionError("QCA_DECISION_NOT_CURRENT_SESSION")
    if data["decision"] == "ENTER" and not isinstance(data.get("proposal"), dict):
        raise QcaDecisionError("QCA_DECISION_INVALID")
    return data


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="tea.qca_decision",
                                 description="Validate an exported QCA decision artifact before an entry uses it.")
    ap.add_argument("--check", type=Path, required=True, metavar="ARTIFACT")
    ap.add_argument("--policy", type=Path)
    ap.add_argument("--now", help="ISO-8601 UTC override for a replay; defaults to the real clock")
    args = ap.parse_args(argv)
    from .config import Config
    policy = json.loads((args.policy or ROOT / "config" / "competition_v4.json").read_text())
    now = datetime.fromisoformat(args.now.replace("Z", "+00:00")) if args.now else datetime.now(timezone.utc)
    try:
        data = load(args.check, policy=policy, runtime=Config.load().runtime, now=now)
    except QcaDecisionError as exc:
        print(json.dumps({"status": "REJECTED", "code": str(exc), "artifact": str(args.check)}))
        return 2
    print(json.dumps({"status": "ACCEPTED", "session_id": data["session_id"],
                      "decision": data["decision"], "symbol": data.get("symbol"),
                      "decided_at_utc": data["decided_at_utc"], "event_ids": len(data["event_ids"])}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
