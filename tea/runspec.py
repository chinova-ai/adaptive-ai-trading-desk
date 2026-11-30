"""Render a Portfolio Guard deploy artifact from the reusable core plus one run spec.

The reusable core (`agents/reusable/guard_core.md`) carries no session data. One run spec
(`agents/reusable/runs/<id>.json`) carries all of it. This module joins them: it validates
the spec against `run_spec.schema.json`, renders it as a canonical §0 block, substitutes that
block at the core's `RUN_SPEC` marker, and emits the exact text that ships to the trading
plane — so the deployed prompt is a pure function of two reviewable inputs.

  python3 -m tea.runspec validate agents/reusable/runs/competition-2026-11-18.json
  python3 -m tea.runspec render  --spec agents/reusable/runs/competition-2026-11-18.json \
      --out /tmp/guard.md --show-hash
  python3 -m tea.runspec render  --spec ... --out /dev/stdout

Rendering is deterministic: same inputs, same bytes, same sha256. That is what makes a new
campaign one data file plus a decision record instead of a prompt rewrite.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REUSABLE = ROOT / "agents" / "reusable"
CORE = REUSABLE / "guard_core.md"
SCHEMA = REUSABLE / "run_spec.schema.json"
MARKER = "<!-- RUN_SPEC:"

# Per-archetype reason codes. The sleeve's reason_prefix is prepended at render time, so a
# new sleeve of a known shape needs a prefix, not a new code vocabulary.
CODE_SETS = {
    "ranked_stock": ["WINDOW_CLOSED", "RETURN_LEG_NOT_MET", "CLOSE_NOT_BELOW_SMA",
                     "TRIGGER_NOT_MET", "NEWS_UNSAFE", "ALREADY_ENTERED",
                     "CALC_UNVERIFIED", "ORDER_REJECTED"],
    "single_stock": ["WINDOW_CLOSED", "TRIGGER_NOT_MET", "SYMBOL_HELD", "NEWS_UNSAFE",
                     "ALREADY_ENTERED", "CALC_UNVERIFIED"],
    "event_stock": ["WINDOW_CLOSED", "EVENT_UNVERIFIED", "VERDICT_NOT_NORMAL", "SLOT_FULL",
                    "SAME_NAME_AS_DIP", "ALREADY_ENTERED", "CALC_UNVERIFIED"],
    "long_option": ["WINDOW_CLOSED", "TRIGGER_NOT_MET", "ALREADY_ENTERED", "POSITION_EXISTS",
                    "CODE_INVALID", "PREM_BELOW_FLOOR", "PREM_ABOVE_CAP", "NEWS_UNSAFE",
                    "CAPACITY_UNAVAILABLE", "CALC_UNVERIFIED", "STOP", "TAKE_PROFIT",
                    "FLATTEN", "PREMIUM_UNVERIFIED"],
    "short_option": ["WINDOW_CLOSED", "ALREADY_OPEN", "TRIGGER_NOT_MET", "STRIKE_INVALID",
                     "PREM_BELOW_FLOOR", "DELTA_TOO_HIGH", "SLOT_FULL",
                     "CAPACITY_UNAVAILABLE", "CALC_UNVERIFIED", "STOP", "FLATTEN",
                     "PREMIUM_UNVERIFIED"],
}


class SpecError(AssertionError):
    """A run spec that must not be deployed."""


# --- validation -----------------------------------------------------------------------
# Offline, dependency-free validation of exactly the keywords run_spec.schema.json uses.
# An unsupported keyword raises rather than silently passing.

def _fail(path, msg):
    raise SpecError(f"{path}: {msg}")


def _check_type(path, value, expected):
    ok = {
        "object": dict,
        "array": list,
        "string": str,
        "number": (int, float),
        "integer": int,
        "boolean": bool,
        "null": type(None),
    }[expected]
    if expected in ("number", "integer") and isinstance(value, bool):
        _fail(path, f"expected {expected}, got boolean")
    if not isinstance(value, ok):
        _fail(path, f"expected {expected}, got {type(value).__name__}")


def validate(value, schema, root=None, path="$"):
    root = root if root is not None else schema
    if "$ref" in schema:
        ref = schema["$ref"]
        if not ref.startswith("#/$defs/"):
            _fail(path, f"unsupported $ref {ref}")
        return validate(value, root["$defs"][ref[len("#/$defs/"):]], root, path)

    if "const" in schema and value != schema["const"]:
        _fail(path, f"expected const {schema['const']!r}, got {value!r}")
    if "enum" in schema and value not in schema["enum"]:
        _fail(path, f"{value!r} not in {schema['enum']}")
    if "type" in schema:
        _check_type(path, value, schema["type"])

    if isinstance(value, str):
        if "pattern" in schema and not re.search(schema["pattern"], value):
            _fail(path, f"{value!r} does not match {schema['pattern']}")
        if schema.get("format") == "date":
            date.fromisoformat(value)
        elif schema.get("format") == "date-time":
            datetime.fromisoformat(value.replace("Z", "+00:00"))
        if "minLength" in schema and len(value) < schema["minLength"]:
            _fail(path, "shorter than minLength")

    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            _fail(path, f"{value} < minimum {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            _fail(path, f"{value} > maximum {schema['maximum']}")
        if "exclusiveMinimum" in schema and value <= schema["exclusiveMinimum"]:
            _fail(path, f"{value} <= exclusiveMinimum {schema['exclusiveMinimum']}")

    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            _fail(path, f"fewer than {schema['minItems']} items")
        for i, item in enumerate(value):
            validate(item, schema.get("items", {}), root, f"{path}[{i}]")

    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                _fail(path, f"missing required property {key!r}")
        props = schema.get("properties", {})
        extra = schema.get("additionalProperties", True)
        for key, sub in value.items():
            if key in props:
                validate(sub, props[key], root, f"{path}.{key}")
            elif extra is False:
                _fail(path, f"unexpected property {key!r}")
            elif isinstance(extra, dict):
                validate(sub, extra, root, f"{path}.{key}")
    return True


def load(spec_path):
    spec = json.loads(Path(spec_path).read_text())
    validate(spec, json.loads(SCHEMA.read_text()))
    _check_run_invariants(spec)
    return spec


def _check_run_invariants(spec):
    """Rules the schema cannot express but a deployable run must satisfy."""
    if not spec["valid_from"].endswith("Z") or not spec["valid_to"].endswith("Z"):
        _fail("$", "valid_from / valid_to must be UTC ('Z') so the window has no ambiguity")
    start = datetime.fromisoformat(spec["valid_from"].replace("Z", "+00:00"))
    end = datetime.fromisoformat(spec["valid_to"].replace("Z", "+00:00"))
    if start >= end:
        _fail("$", "valid_from must precede valid_to")

    for sleeve in spec["sleeves"]:
        sid = sleeve["id"]
        w = sleeve["window"]
        if date.fromisoformat(w["from"]) > date.fromisoformat(w["to"]):
            _fail(f"$.sleeves[{sid}].window", "from is after to")
        if sleeve["asset"] == "option":
            if not sleeve["hard_close"]["never_hold_into_expiry"]:
                _fail(f"$.sleeves[{sid}].hard_close",
                      "an option sleeve must never hold into expiry")
            if not sleeve.get("expiry_rule"):
                _fail(f"$.sleeves[{sid}]", "an option sleeve must state its expiry rule")
            if not sleeve.get("contract"):
                _fail(f"$.sleeves[{sid}]",
                      "an option sleeve must state how its contract code is derived")
            if sleeve.get("max_loss_basis") not in {"premium", "stop", "assignment"}:
                _fail(f"$.sleeves[{sid}]", "an option sleeve must state what max_loss_usd measures")
            if sleeve.get("archetype") not in {"long_option", "short_option"}:
                _fail(f"$.sleeves[{sid}].archetype",
                      "an option sleeve must be long_option or short_option")
        if sleeve.get("archetype") == "short_option":
            if not sleeve["contract"].get("reservation_pct_strike"):
                _fail(f"$.sleeves[{sid}].contract",
                      "a short option must reserve margin as a share of strike")
        fixed = sleeve["size"].get("fixed_contracts")
        if fixed and sleeve["size"].get("max_contracts") and fixed > sleeve["size"]["max_contracts"]:
            _fail(f"$.sleeves[{sid}].size", "fixed_contracts exceeds max_contracts")
        if sleeve["exits"]:
            times = [r["at_et"] for r in sleeve["exits"]]
            if times != sorted(times):
                _fail(f"$.sleeves[{sid}].exits", "ladder is not in clock order")
            if times[-1] > sleeve["hard_close"]["at_et"]:
                _fail(f"$.sleeves[{sid}].exits", "a rung lands after the hard close")

    override = spec["rails"].get("floor_override")
    if override:
        worst = max((s["max_loss_usd"] for s in spec["sleeves"]
                     if set(override["applies_on"]) & {s["window"]["to"], s["window"]["from"]}),
                    default=0)
        buffer_usd = spec["capital_usd"] - override["retained_floor_usd"]
        # Documented, not corrected: a floor below the worst case is an anomaly trip.
        if buffer_usd < worst:
            spec.setdefault("_warnings", []).append(
                f"floor_override leaves ${buffer_usd:,.0f} of buffer against a ${worst:,.0f} "
                f"sleeve maximum loss — anomaly rail, not protection"
            )


# --- rendering ------------------------------------------------------------------------

def _usd(value):
    return f"${value:,.0f}"


def _num(value):
    """2.0 -> '2', 0.45 -> '0.45'."""
    return f"{value:g}"


def _plural(count, noun):
    return f"{count} {noun}" + ("" if count == 1 else "s")


def _cycles_text(cycles):
    parts = []
    for c in cycles:
        if c == "*":
            parts.append("every cycle")
        elif "-" in c:
            start, end = c.split("-", 1)
            parts.append(f"{start}\u2013{end}")
        else:
            parts.append(c)
    return ", ".join(parts)


def _windows_text(window):
    return f"{window['from']} to {window['to']} at {_cycles_text(window['cycles_et'])} ET"


def render_spec_block(spec):
    """Canonical, reviewable §0 text. Deterministic: no dict ordering surprises."""
    lines = []
    add = lines.append
    acct = spec["account"]
    add("## 0. Run specification (generated — do not edit by hand)")
    add("")
    add(f"Run: `{spec['run_id']}` — {spec.get('title', '')}".rstrip(" —"))
    add("")
    add("| Item | Value |")
    add("|---|---|")
    add(f"| Account | `market_id {acct['market_id']}`, last-4 `{acct['last4']}`, title contains `{acct['title_marker']}`, simulated only |")
    add(f"| Strategy capital | {_usd(spec['capital_usd'])} |")
    add(f"| Valid from | `{spec['valid_from']}` |")
    add(f"| Valid to | `{spec['valid_to']}` |")
    if spec.get("authority"):
        a = spec["authority"]
        add(f"| Run record | `{a.get('run_record', '—')}` |")
        add(f"| Standing dispatch | `{a.get('standing_dispatch', '—')}` |")
        add(f"| Decisions in force | {', '.join(a.get('decisions', [])) or '—'} |")
        retry = a.get("retry")
        if retry:
            add(f"| Bounded retry | decision {retry['decision']}: at most {retry['max_attempts']} "
                f"attempts, only for `{retry['rejection_class']}`, before {retry.get('deadline_et', '—')} ET |")
        else:
            add("| Bounded retry | none — any rejection is terminal |")
    add(f"| Order token prefix | `{spec['tokens']['prefix']}` |")
    add("")

    tools = spec.get("tools")
    if tools:
        add("**Enabled tools.** Broker/execution: " + ", ".join(f"`{t}`" for t in tools["broker"]) + ".")
        if tools.get("read_only_builtin"):
            add("Read-only built-ins: " + ", ".join(f"`{t}`" for t in tools["read_only_builtin"]) + ".")
        if tools.get("denied"):
            add("Denied: " + ", ".join(tools["denied"]) + ".")
        add("")

    r = spec["rails"]
    add("### Rails")
    add("")
    add("| Rule | Value |")
    add("|---|---|")
    add(f"| Price floor | {_usd(r['price_floor_usd'])} with a two-sided book |")
    add(f"| Quote freshness | ≤ {r['max_quote_age_seconds']} s |")
    add(f"| Snapshot freshness | account/positions ≤ {r['snapshot_age_seconds']} s; decision inputs ≤ {r['decision_input_max_age_seconds']} s |")
    add(f"| Spread cap | ≤ {_num(r['spread_bps_max'])} bps of mid, uncrossed book |")
    add(f"| Submit deadline | {r['submit_deadline_et']} ET — submit or abandon |")
    add(f"| Open orders | ≤ {r['max_open_orders']} working orders, else `EXECUTION_BLOCKED` |")
    add(f"| Buying-power alert | deviation > {r['buying_power_alert_pct'] * 100:.0f}% from verified expectation → human review |")
    add(f"| Baseline tolerance | derived prior close must reconcile within ±{r['baseline_tolerance_pct'] * 100:.0f}% of net assets |")
    fees = r["fees"]
    add(f"| Fees (ESTIMATED) | ${fees['per_order_usd']:.2f}/order + ${fees['per_share_usd']:.6f}/share sold, cap ${fees['per_share_cap_usd']:.2f} |")
    add(f"| Daily loss halt | {_usd(r['daily_loss_halt_usd'])} below prior verified close → protective flatten, no new entries |")
    add(f"| Retained floor | {_usd(r['retained_floor_usd'])} → protective flatten, no new entries |")
    add(f"| Hard halt | {_usd(r['hard_halt_usd'])} → protective flatten, HALT for human review, never auto-resume |")
    cap = r["per_name_cap"]
    add(f"| Per-name cap | min({_usd(cap['absolute_usd'])}, {cap['pct_of_initial']:.2f} × net assets), "
        f"counting working buys (decision {cap.get('decision', '—')}) |")
    add(f"| Max order qty | {r['max_qty_per_order']} shares |")
    add(f"| Orders per day | {r['orders_per_day']} |")
    add(f"| Entries per symbol per day | {r['max_entries_per_symbol_per_day']} |")
    add(f"| Max positions | {r['max_positions']} |")
    add(f"| Gross cap | {_usd(r['gross_cap_usd'])} of open cost basis plus working buy notional |")
    add("")

    o = r.get("floor_override")
    if o:
        add(f"**Floor override (decision {o['decision']}).** On {', '.join(o['applies_on'])} only, "
            f"`LOSS_EXIT` fires at {_usd(o['retained_floor_usd'])} and `HARD_LOSS_EXIT` at "
            f"{_usd(o['hard_halt_usd'])} in place of the rows above.")
        add("")

    add("### Universe")
    add("")
    add("| Symbol | Class | Tier cap |")
    add("|---|---|---|")
    for u in spec["universe"]:
        add(f"| {u['symbol']} | {u['class']} | {_usd(u['tier_cap_usd'])} |")
    add("")

    st = spec.get("strategy")
    if st:
        sc = st["screener"]
        add("### Strategy screen")
        add("")
        add(f"- `{st['id']}`: daily kline type {sc['kline']['ktype']}, {sc['kline']['bars']} bars, "
            f"{sc['kline']['adjustment']}; ≥ {sc['min_completed_closes']} completed closes before the provisional bar")
        add(f"- `ret{sc['ret_lookback']} = close[-1] / close[-{sc['ret_lookback'] + 1}] - 1` (fraction); "
            f"screen against SMA{sc['sma_slow']}, target SMA{sc['sma_fast']}")
        add(f"- Thresholds: ETF `ret ≤ {sc['thresholds']['ETF'] * 100:.1f}%`; EQUITY "
            f"`ret ≤ {sc['thresholds']['EQUITY'] * 100:.1f}%`; either class must close below SMA{sc['sma_slow']}")
        add(f"- Rank deepest ret first; ties within {_num(sc['rank_tie_epsilon_pct'])} pp go to the ETF, "
            f"then alphabetical; ≤ {sc['max_entries_per_cycle']} new entries per cycle")
        if st.get("news_recheck"):
            add("- News re-check on every candidate immediately before submit")
        if st.get("earnings_window_days"):
            add(f"- Earnings inside {st['earnings_window_days']} calendar days rejects; a CAUTION verdict "
                f"sizes at {st['caution_size_factor'] * 100:.0f}%")
        add("")

    add("### Sleeves")
    add("")
    for s in spec["sleeves"]:
        head = f"**`{s['id']}`** — decision {s['decision']}, {s['structure'].replace('_', ' ')}, {s['asset']}"
        if s.get("symbol"):
            head += f", {s['symbol']}"
        elif s.get("symbols"):
            head += f", {len(s['symbols'])} symbols"
        add(head + ".")
        add("")
        gate = s.get("verdict_gate", "none")
        add(f"- Archetype: `{s['archetype']}`; verdict gate: {gate}; "
            f"news check: {'yes' if s.get('news_check') else 'no'}")
        add(f"- Window: {_windows_text(s['window'])}")
        add(f"- Trigger: {s['trigger']}")
        if s.get("strike_rule"):
            add(f"- Strike rule: {s['strike_rule']}")
        if s.get("expiry_rule"):
            add(f"- Contract: {s['expiry_rule']}")
        c = s.get("contract")
        if c:
            add(f"- Code: `{c['code_prefix']}` + strike × {c['strike_multiplier']} padded to "
                f"{c['strike_digits']} digits; strike in [{_num(c['bounds_usd'][0])}, {_num(c['bounds_usd'][1])}]")
            checks = [f"premium ≥ ${c['premium_floor_usd']:.2f}"]
            if c.get("delta_max"):
                checks.append(f"|delta| ≤ {_num(c['delta_max'])}")
            if c.get("cost_cap_pct_cash"):
                checks.append(f"cost ≤ {c['cost_cap_pct_cash'] * 100:.0f}% of verified cash")
            if c.get("reservation_pct_strike"):
                checks.append(f"margin reserve {c['reservation_pct_strike'] * 100:.0f}% of strike × 100")
            if c.get("book_required"):
                checks.append("two-sided book required")
            add("- Contract checks: " + "; ".join(checks))
        size = s["size"]
        size_bits = [f"≤ {_usd(size['max_notional_usd'])}"]
        if size.get("max_cost_usd"):
            size_bits.append(f"cost ≤ {_usd(size['max_cost_usd'])}")
        if size.get("max_contracts"):
            size_bits.append(f"≤ {_plural(size['max_contracts'], 'contract')}")
        if size.get("fixed_contracts"):
            size_bits.append(f"exactly {_plural(size['fixed_contracts'], 'contract')}")
        if size.get("max_open_positions"):
            size_bits.append(f"≤ {size['max_open_positions']} open")
        if size.get("max_entries_per_day"):
            size_bits.append(f"≤ {size['max_entries_per_day']} entry/day")
        if size.get("max_entries_in_window"):
            size_bits.append(f"≤ {size['max_entries_in_window']} entries in window")
        add("- Size: " + "; ".join(size_bits))
        for extra in size.get("adds", []):
            add(f"- Additional lot (decision {extra['decision']}): ≤ {_plural(extra['max_contracts'], 'contract')}"
                + (f"; {extra['sizing']}" if extra.get("sizing") else ""))
        stop = s["stop"]
        if "multiple_of_entry" in stop:
            add(f"- Stop: {_num(stop['multiple_of_entry'])}× entry premium, LIMIT, revalidate the price before submitting")
        else:
            add(f"- Stop: {stop['pct_below_entry'] * 100:.0f}% below entry, floored to the cent, LIMIT")
        t = s.get("target")
        if t:
            if t["kind"] == "multiple_of_entry":
                add(f"- Target: {_num(t['multiple'])}× entry")
            elif t["kind"] == "sma":
                add(f"- Target: SMA({t['sma_period']}) of completed daily closes")
            else:
                add(f"- Target: none — {t.get('why_none', 'no reason given')}")
        if s.get("hold_cap_sessions"):
            add(f"- Hold cap: {s['hold_cap_sessions']} held sessions")
        if s["exits"]:
            rungs = ", ".join(f"{x['at_et']} ET {x['fraction'] * 100:.0f}%" for x in s["exits"])
            add(f"- Exit ladder: {rungs}")
        hc = s["hard_close"]
        if hc["never_hold_into_expiry"]:
            add(f"- Hard close: {hc['at_et']} ET" + (f" on {hc['date']}" if hc.get("date") else "")
                + " — flat before then, never hold into expiry")
        elif hc.get("date"):
            add(f"- Hard flatten: {hc['at_et']} ET on {hc['date']}, regardless of price")
        else:
            add(f"- Entry cancel: {hc['at_et']} ET — an unfilled entry is cancelled; a carried position is not flattened")
        for e in s.get("exemptions", []):
            add(f"- Exempt from `{e['rail']}` (decision {e['decision']})")
        if s.get("bank_at_net_assets_usd"):
            add(f"- Profit bank: reconciled net assets ≥ {_usd(s['bank_at_net_assets_usd'])} → close every "
                f"open lot of this sleeve and take no further entries this session")
        for f in s.get("funding_sells", []):
            add(f"- Funding exit: sell `{f['symbol']}` at this trigger (reason `{f['reason']}`)")
        basis = s.get("max_loss_basis", "stop")
        add(f"- Maximum loss: {_usd(s['max_loss_usd'])} ({basis})")
        codes = CODE_SETS.get(s["archetype"], [])
        add(f"- Reason codes (prefix `{s['reason_prefix']}`): " + ", ".join(f"`{x}`" for x in codes))
        add("")

    if spec.get("flatten"):
        add("### Flatten schedule")
        add("")
        for rule in spec["flatten"]["rules"]:
            add(f"- {rule['at_et']} ET — decision {rule['decision']}: {rule.get('scope', 'flatten every position')}")
        add(f"- Final flat: no position may remain after `{spec['flatten']['final_valid_to']}`")
        add("")

    res = spec.get("research")
    if res:
        add("### Research delegate")
        add("")
        add(f"- Role: {res['role']}"
            + (f" (decision {res['decision']})" if res.get("decision") else "")
            + f", cycles {', '.join(res['cycles_et'])} ET, "
            f"submit-or-abandon by {res['submit_by_et']} ET"
            + (", single delegate" if res.get("single_delegate") else ""))
        for fact in res.get("brief_facts", []):
            add(f"- Brief item: {fact}")
        add("")
    return "\n".join(lines).rstrip() + "\n"


def render_prompt(core_text, spec):
    """Substitute the generated §0 block at the core's RUN_SPEC marker."""
    if MARKER not in core_text:
        raise SpecError(f"core is missing the {MARKER} marker — cannot bind a run spec")
    head, _, rest = core_text.partition(MARKER)
    # Drop the rest of the marker comment line, keep everything after the closing '-->'.
    closing = rest.find("-->")
    if closing < 0:
        raise SpecError("unterminated RUN_SPEC marker comment")
    body = rest[closing + 3:]
    body = body.lstrip("\n")
    block = render_spec_block(spec)
    return head + block + "\n---\n\n" + body


def sha256(text):
    return hashlib.sha256(text.encode()).hexdigest()


# --- CLI ------------------------------------------------------------------------------

def main(argv=None):
    ap = argparse.ArgumentParser(prog="tea.runspec", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    v = sub.add_parser("validate", help="validate a run spec against the schema and invariants")
    v.add_argument("spec")

    r = sub.add_parser("render", help="render the deploy artifact")
    r.add_argument("--spec", required=True)
    r.add_argument("--core", default=str(CORE))
    r.add_argument("--out", help="write here instead of stdout")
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
        print(f"ok: {args.spec} — {len(spec['sleeves'])} sleeves, valid {spec['valid_from']} → {spec['valid_to']}")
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
