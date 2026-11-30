"""Agent handoff contracts: schema validation, freshness, consistency, locking.

Stdlib only. This is the enforcement layer behind `agents/contracts/*.schema.json`:
an agent that emits a malformed or stale artifact cannot cause a trade, because
the consumer refuses the artifact and fails closed.

Supported JSON-Schema subset: type, required, properties, additionalProperties,
enum, const, pattern, minLength/maxLength, minimum/maximum/exclusiveMinimum,
minItems, items.
"""
from __future__ import annotations

import json
import os
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_DIR = ROOT / "agents" / "contracts"
SESSION_DIR = ROOT / "logs" / "session"

_SCHEMA_FILES = {
    "proposal": "proposal.schema.json",
    "brief": "brief.schema.json",
    "run_record": "run_record.schema.json",
    "recon": "recon.schema.json",
    "signal": "signal.schema.json",
    "research_proposal": "research_proposal.schema.json",
}


class ContractError(ValueError):
    def __init__(self, path: str, message: str):
        super().__init__(f"{path}: {message}")
        self.path = path
        self.message = message


class LockHeld(RuntimeError):
    pass


def load_schema(kind: str) -> dict:
    if kind not in _SCHEMA_FILES:
        raise KeyError(f"unknown contract {kind!r}; known: {sorted(_SCHEMA_FILES)}")
    with (SCHEMA_DIR / _SCHEMA_FILES[kind]).open("r", encoding="utf-8") as fh:
        return json.load(fh)


def validate(obj, schema: dict, path: str = "$") -> None:
    t = schema.get("type")
    if t:
        _check_type(obj, t, path)
    if "const" in schema and obj != schema["const"]:
        raise ContractError(path, f"expected const {schema['const']!r}, got {obj!r}")
    if "enum" in schema and obj not in schema["enum"]:
        raise ContractError(path, f"{obj!r} not in {schema['enum']}")

    if isinstance(obj, dict):
        for key in schema.get("required", []):
            if key not in obj:
                raise ContractError(path, f"missing required property {key!r}")
        props = schema.get("properties", {})
        extra = schema.get("additionalProperties", True)
        for key, value in obj.items():
            if key in props:
                validate(value, props[key], f"{path}.{key}")
            elif extra is False:
                raise ContractError(path, f"unexpected property {key!r}")
            elif isinstance(extra, dict):
                validate(value, extra, f"{path}.{key}")

    if isinstance(obj, list):
        if "minItems" in schema and len(obj) < schema["minItems"]:
            raise ContractError(path, f"expected at least {schema['minItems']} items")
        item_schema = schema.get("items")
        if item_schema:
            for i, item in enumerate(obj):
                validate(item, item_schema, f"{path}[{i}]")

    if isinstance(obj, str):
        if "minLength" in schema and len(obj) < schema["minLength"]:
            raise ContractError(path, f"string shorter than {schema['minLength']}")
        if "maxLength" in schema and len(obj) > schema["maxLength"]:
            raise ContractError(path, f"string longer than {schema['maxLength']}")
        if "pattern" in schema:
            import re
            if not re.search(schema["pattern"], obj):
                raise ContractError(path, f"{obj!r} does not match {schema['pattern']}")

    if isinstance(obj, (int, float)) and not isinstance(obj, bool):
        if "minimum" in schema and obj < schema["minimum"]:
            raise ContractError(path, f"{obj} < minimum {schema['minimum']}")
        if "maximum" in schema and obj > schema["maximum"]:
            raise ContractError(path, f"{obj} > maximum {schema['maximum']}")
        if "exclusiveMinimum" in schema and obj <= schema["exclusiveMinimum"]:
            raise ContractError(path, f"{obj} <= exclusiveMinimum {schema['exclusiveMinimum']}")


def _check_type(obj, t: str, path: str) -> None:
    ok = {
        "object": isinstance(obj, dict),
        "array": isinstance(obj, list),
        "string": isinstance(obj, str),
        "boolean": isinstance(obj, bool),
        "integer": isinstance(obj, int) and not isinstance(obj, bool),
        "number": isinstance(obj, (int, float)) and not isinstance(obj, bool),
    }.get(t)
    if ok is None:
        raise ContractError(path, f"unsupported schema type {t!r}")
    if not ok:
        raise ContractError(path, f"expected {t}, got {type(obj).__name__}")


# ---------------- domain checks (beyond schema) ----------------

def parse_utc(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def check_brief(obj: dict, *, now_utc: datetime | None = None, max_age_minutes: int = 10,
                expected_date: str | None = None) -> None:
    """Schema + freshness + regime/active consistency. Raises ContractError."""
    validate(obj, load_schema("brief"))
    now_utc = now_utc or datetime.now(timezone.utc)
    generated = parse_utc(obj["generated_at_utc"])
    age_min = (now_utc - generated).total_seconds() / 60.0
    if age_min < -1:
        raise ContractError("$.generated_at_utc", "brief timestamp is in the future")
    if age_min > max_age_minutes:
        raise ContractError("$.generated_at_utc", f"brief is stale ({age_min:.1f} min > {max_age_minutes})")
    if expected_date and obj["date"] != expected_date:
        raise ContractError("$.date", f"brief is for {obj['date']}, expected {expected_date}")

    expected_active = {"TREND": ["orb"], "RANGE": ["vwap_reversion"], "AMBIGUOUS": []}[obj["regime"]]
    if obj["active"] != expected_active:
        raise ContractError("$.active", f"regime {obj['regime']} requires active={expected_active}")
    if obj["regime"] == "AMBIGUOUS" and obj["verdict"] != "BLOCKED":
        raise ContractError("$.verdict", "AMBIGUOUS regime must be BLOCKED")
    if obj["verdict"] == "READY" and not obj["active"]:
        raise ContractError("$.verdict", "READY requires at least one active strategy")
    hi, lo = obj["opening_range"]["high"], obj["opening_range"]["low"]
    if hi < lo:
        raise ContractError("$.opening_range", "high < low")
    ratio = obj["ratio"]
    atr = obj["atr14"]
    if atr > 0 and abs(ratio - (hi - lo) / atr) > 1e-6:
        raise ContractError("$.ratio", "ratio inconsistent with opening_range/atr14")


def check_recon(obj: dict) -> None:
    validate(obj, load_schema("recon"))
    if obj["verdict"] == "CLEAN" and obj["problems"]:
        raise ContractError("$.verdict", "CLEAN with non-empty problems")
    if obj["verdict"] == "MISMATCH" and not obj["problems"]:
        raise ContractError("$.verdict", "MISMATCH with no problems listed")
    if len(obj["account_id_last4"]) != 4:
        raise ContractError("$.account_id_last4", "must be exactly 4 characters")


def check_signal(obj: dict) -> None:
    validate(obj, load_schema("signal"))
    if obj["event"] in ("ORDER_SUBMITTED", "EXIT", "FLATTEN") and obj["qty"] <= 0:
        raise ContractError("$.qty", f"{obj['event']} requires qty > 0")
    if obj["event"] == "ORDER_SUBMITTED" and not obj.get("client_order_id"):
        raise ContractError("$.client_order_id", "submitted orders require a client_order_id")
    if obj["regime"] == "AMBIGUOUS" and obj["event"] != "NO_TRADE":
        raise ContractError("$.event", "AMBIGUOUS regime may only produce NO_TRADE")


def check_research_proposal(obj: dict) -> None:
    """A research proposal may recommend; it may never authorize. Fails closed."""
    if not isinstance(obj, dict):
        raise ContractError("$", "research proposal must be an object")
    validate(obj, load_schema("research_proposal"))
    if obj.get("authority") != "NONE":
        raise ContractError("$.authority", "research proposals carry no execution authority")
    if obj.get("broker_writes") != 0:
        raise ContractError("$.broker_writes", "a study that wrote to a broker is not a research artifact")
    change = obj.get("requested_change")
    if obj["recommendation"] == "PROPOSE_CHANGE":
        if not change:
            raise ContractError("$.requested_change", "PROPOSE_CHANGE requires a requested_change")
        if not change["requires_human_decision"]:
            raise ContractError("$.requested_change.requires_human_decision", "a rule change always needs a human decision")
    elif change:
        raise ContractError("$.requested_change", f"{obj['recommendation']} must not carry a requested_change")
    if obj["results"]["window_worst_pct"] > obj["results"]["window_best_pct"]:
        raise ContractError("$.results", "worst window exceeds best window")


# ---------------- file plumbing ----------------

def write_json_atomic(path: Path | str, obj) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, indent=2, sort_keys=True)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def latest_brief(session_dir: Path | str = SESSION_DIR, date: str | None = None) -> Path:
    """Exactly one brief per date. Zero or duplicates is a fail-closed condition."""
    session_dir = Path(session_dir)
    if date:
        matches = sorted(session_dir.glob(f"{date}-brief*.json"))
    else:
        matches = sorted(session_dir.glob("*-brief*.json"))
    if not matches:
        raise ContractError("$brief", "no brief found")
    if len(matches) > 1:
        raise ContractError("$brief", f"conflicting briefs: {[p.name for p in matches]}")
    return matches[0]


class AgentLock:
    """Cross-run exclusion. Never steals a lock; a stale lock is an operator issue."""

    def __init__(self, path: Path | str, ttl_seconds: int = 240, clock=time.time):
        self.path = Path(path)
        self.ttl = ttl_seconds
        self._clock = clock
        self._acquired = False

    def __enter__(self) -> "AgentLock":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            age = self._clock() - self.path.stat().st_mtime
            raise LockHeld(f"{self.path.name} held for {age:.0f}s (ttl {self.ttl}s)") from None
        with os.fdopen(fd, "w") as fh:
            fh.write(f"{os.getpid()} {self._clock():.0f}\n")
        self._acquired = True
        return self

    def __exit__(self, *exc) -> None:
        if self._acquired and self.path.exists():
            self.path.unlink()
        self._acquired = False
