"""Render the Scout deploy artifact from the reusable research core plus one research spec.

Same split as the Guard (see tea/runspec.py): `agents/reusable/scout_core.md` carries the
invariant research procedure, and one spec in `agents/reusable/runs/` carries the universe,
cadence, event definitions, budgets and tool binding. This module validates the spec against
`research_spec.schema.json`, renders a canonical §0 block, and substitutes it at the core's
RESEARCH_SPEC marker — so "swap the campaign" is a data edit, not a prompt rewrite.

  python3 -m tea.scoutspec validate agents/reusable/runs/competition-research-2026-11-18.json
  python3 -m tea.scoutspec render --spec ... --out /tmp/scout.md --show-hash

Validation reuses the dependency-free keyword subset in tea.runspec.validate.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime
from pathlib import Path

from tea.runspec import SpecError, _fail, sha256, validate

ROOT = Path(__file__).resolve().parent.parent
REUSABLE = ROOT / "agents" / "reusable"
CORE = REUSABLE / "scout_core.md"
SCHEMA = REUSABLE / "research_spec.schema.json"
MARKER = "<!-- RESEARCH_SPEC:"


def load(spec_path):
    spec = json.loads(Path(spec_path).read_text())
    validate(spec, json.loads(SCHEMA.read_text()))
    _check_research_invariants(spec)
    return spec


def _check_research_invariants(spec):
    """Rules the schema cannot express but a deployable research spec must satisfy."""
    for key in ("valid_from", "valid_to"):
        if not spec[key].endswith("Z"):
            _fail(f"$.{key}", "must be UTC ('Z') so the window has no ambiguity")
    start = datetime.fromisoformat(spec["valid_from"].replace("Z", "+00:00"))
    end = datetime.fromisoformat(spec["valid_to"].replace("Z", "+00:00"))
    if start >= end:
        _fail("$", "valid_from must precede valid_to")

    symbols = [u["symbol"] for u in spec["universe"]]
    if len(symbols) != len(set(symbols)):
        _fail("$.universe", "duplicate symbol")

    b = spec["brief"]
    if "*" not in b["cycles_et"] and b.get("fast_mode_cycle_et") not in b["cycles_et"]:
        _fail("$.brief.fast_mode_cycle_et", "fast mode must name a cycle the run actually has")
    budgets = spec["budgets"]
    if budgets["positioning_per_symbol_max"] > budgets["positioning_calls_max"]:
        _fail("$.budgets", "positioning per symbol exceeds the positioning call budget")

    codes = [t["code"] for t in spec["events"]["types"]]
    if len(codes) != len(set(codes)):
        _fail("$.events.types", "duplicate event code")
    if not any(t["etf_allowed"] for t in spec["events"]["types"]) and \
            any(u["class"] == "ETF" for u in spec["universe"]):
        spec.setdefault("_warnings", []).append(
            "universe contains ETFs but no event type permits them — ETFs can never report an event")

    for p in spec.get("research_only_priorities", []):
        if p["symbol"] in symbols:
            _fail("$.research_only_priorities",
                  f"{p['symbol']} is a research-only priority and must not be in the universe")

    for w in spec.get("study_windows_et", []):
        if w["from"] >= w["to"]:
            _fail("$.study_windows_et", f"{w['label']} does not advance")


def _usd(value):
    return f"${value:,.0f}"


def _cycles_text(cycles):
    return "every Guard cycle" if "*" in cycles else ", ".join(cycles)


def render_spec_block(spec):
    lines = []
    add = lines.append
    acct = spec["account"]
    add("## 0. Research specification (generated — do not edit by hand)")
    add("")
    add(f"Run: `{spec['run_id']}` — {spec.get('title', '')}".rstrip(" —"))
    add("")
    add("| Item | Value |")
    add("|---|---|")
    capital = acct.get("starting_capital_usd")
    add(f"| Account context | last-4 `{acct['last4']}` ({acct['role']}"
        + (f", {_usd(capital)} starting strategy capital" if capital else "")
        + "); report as last-4 only, never a full number |")
    add(f"| Valid from | `{spec['valid_from']}` |")
    add(f"| Valid to | `{spec['valid_to']}` |")
    b = spec["brief"]
    fast = b.get("fast_mode_cycle_et")
    add(f"| Brief cadence | {_cycles_text(b['cycles_et'])}"
        + (f", fast mode at {fast} ET" if fast else "") + " |")
    add(f"| Submit or abandon | {b['submit_by_et']} ET |")
    add(f"| Verdicts | " + ", ".join(f"`{v}`" for v in b["verdicts"]) + " |")
    add(f"| Earnings gate | verified earnings inside {b['earnings_gate_days']} calendar days → "
        f"Guard refuses that equity; an unverifiable date is a gap, not a rejection |")
    add(f"| Hold horizon | {b['hold_horizon_sessions']} sessions — anything that makes holding that long unsafe is disqualifying |")
    if b.get("spread_ceiling_bps") is not None:
        add(f"| Spread ceiling | {b['spread_ceiling_bps']} bps — not relaxed for extended hours |")
    add("")

    add("### Universe")
    add("")
    add("| Symbol | Class |")
    add("|---|---|")
    for u in spec["universe"]:
        add(f"| {u['symbol']} | {u['class']} |")
    add("")

    add("### Event types")
    add("")
    add("| Code | Event | Window | Reported for |")
    add("|---|---|---|---|")
    for t in spec["events"]["types"]:
        unit = "New York sessions" if t["window_unit"] == "sessions" else "calendar days"
        scope = "any symbol" if t["etf_allowed"] else "equities only"
        add(f"| `{t['code']}` | {t['name']} | last {t['window']} {unit} | {scope} |")
    add("")
    for t in spec["events"]["types"]:
        if t.get("detail"):
            add(f"- `{t['code']}` — {t['detail']}")
    if any(t.get("detail") for t in spec["events"]["types"]):
        add("")

    add("### Budgets per brief")
    add("")
    bu = spec["budgets"]
    add(f"- ≤ {bu['tool_calls_max']} tool calls including Skill reads; ≤ {bu['news_calls_max']} "
        f"`news_search`; ≤ {bu['positioning_calls_max']} positioning calls "
        f"(≤ {bu['positioning_per_symbol_max']} per candidate symbol)")
    add(f"- Target {bu['target_seconds']} s per brief; ≤ {bu['words_max']} words; "
        f"≤ {bu['evidence_max']} evidence items")
    if bu.get("opportunity_tool_calls_max"):
        add(f"- Opportunity research assignment: ≤ {bu['opportunity_tool_calls_max']} tool calls")
    add("")

    add("### Recommendation vocabulary")
    add("")
    add("- " + ", ".join(f"`{a}`" for a in b["recommendations_actions"]))
    add("")
    add("### Output contract")
    add("")
    add(f"- One fenced object, `\"type\": \"{spec['contract']['brief_type']}\"`, valid against "
        f"`{spec['contract']['brief_schema']}`")
    add("- Opportunity research returns `opportunity_report` with status "
        + ", ".join(f"`{s}`" for s in spec["contract"]["opportunity_statuses"]))

    prio = spec.get("research_only_priorities", [])
    if prio:
        add("")
        add("### Standing research-only priorities")
        add("")
        for p in prio:
            add(f"- `{p['symbol']}` — {p['name']}" + (f": {p['note']}." if p.get("note") else "."))

    windows = spec.get("study_windows_et", [])
    if windows:
        add("")
        add("### Study windows (not a configured cadence)")
        add("")
        for w in windows:
            add(f"- {w['from']}–{w['to']} ET — {w['label']}")

    tools = spec["tools"]
    add("")
    add("### Enabled tools")
    add("")
    add("Read-only: " + ", ".join(f"`{t}`" for t in tools["read"]) + ".")
    if tools.get("denied"):
        add("")
        add("Denied: " + ", ".join(tools["denied"]) + ".")
    return "\n".join(lines).rstrip() + "\n"


def render_prompt(core_text, spec):
    if MARKER not in core_text:
        raise SpecError(f"core is missing the {MARKER} marker — cannot bind a research spec")
    head, _, rest = core_text.partition(MARKER)
    closing = rest.find("-->")
    if closing < 0:
        raise SpecError("unterminated RESEARCH_SPEC marker comment")
    body = rest[closing + 3:].lstrip("\n")
    return head + render_spec_block(spec) + "\n---\n\n" + body


def main(argv=None):
    ap = argparse.ArgumentParser(prog="tea.scoutspec", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate", help="validate a research spec")
    v.add_argument("spec")
    r = sub.add_parser("render", help="render the deploy artifact")
    r.add_argument("--spec", required=True)
    r.add_argument("--core", default=str(CORE))
    r.add_argument("--out")
    r.add_argument("--show-hash", action="store_true")
    args = ap.parse_args(argv)

    try:
        spec = load(args.spec)
    except SpecError as exc:
        print(f"INVALID: {exc}", file=sys.stderr)
        return 2

    if args.cmd == "validate":
        for warning in spec.get("_warnings", []):
            print(f"warning: {warning}")
        print(f"ok: {args.spec} — {len(spec['universe'])} symbols, valid "
              f"{date.fromisoformat(spec['valid_from'][:10])} → {date.fromisoformat(spec['valid_to'][:10])}")
        return 0

    text = render_prompt(Path(args.core).read_text(), spec)
    if args.out:
        Path(args.out).write_text(text)
        if args.show_hash:
            print(sha256(text))
        print(f"rendered {len(text):,} chars → {args.out}", file=sys.stderr)
    else:
        sys.stdout.write(text)
        if args.show_hash:
            print(sha256(text), file=sys.stderr)
    for warning in spec.get("_warnings", []):
        print(f"warning: {warning}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
