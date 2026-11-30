"""One profile, both artifacts: validate a profile, plan it, render it.

A profile is the deployable unit. It names the account, window and universe once, points at
one Guard run spec, one research spec and one policy pack, and requires them to agree. The
render step writes the Guard artifact, the Scout artifact and a hash manifest — so "what
ships" is a directory whose every byte traces to two specs and one policy file.

  python3 -m tea.profile validate agents/reusable/profiles/competition-2026-11-18.json
  python3 -m tea.profile plan     agents/reusable/profiles/competition-2026-11-18.json
  python3 -m tea.profile render   --profile ... --out /tmp/profile_out

Rendering is deterministic: no timestamps, no environment reads in the output.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from tea import runspec, scoutspec
from tea.runspec import SpecError, _fail, sha256, validate

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = ROOT / "agents" / "reusable" / "profile.schema.json"


def _read(path):
    return Path(path).read_text()


def _sha_of(path):
    return sha256(_read(path))


def _hhmmss(value):
    parts = [int(p) for p in value.split(":")]
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


def load(profile_path):
    profile = json.loads(_read(profile_path))
    validate(profile, json.loads(_read(SCHEMA)))
    _check_profile(profile)
    return profile


def _check_profile(profile):
    for key in ("valid_from", "valid_to"):
        if not profile[key].endswith("Z"):
            _fail(f"$.{key}", "must be UTC ('Z')")
    start = datetime.fromisoformat(profile["valid_from"].replace("Z", "+00:00"))
    end = datetime.fromisoformat(profile["valid_to"].replace("Z", "+00:00"))
    if start >= end:
        _fail("$", "valid_from must precede valid_to")

    guard = runspec.load(ROOT / profile["guard"]["spec"])
    research = scoutspec.load(ROOT / profile["research"]["spec"])
    acct = profile["account"]

    if guard["account"]["last4"] != acct["last4"] or research["account"]["last4"] != acct["last4"]:
        _fail("$", "every spec must name the profile's account last-4")
    if guard["capital_usd"] != acct["starting_capital_usd"]:
        _fail("$.guard.spec", "strategy capital must equal the profile's starting capital")
    if research["account"].get("starting_capital_usd") not in (None, acct["starting_capital_usd"]):
        _fail("$.research.spec", "research capital must match the profile")
    if (guard["valid_from"], guard["valid_to"]) != (profile["valid_from"], profile["valid_to"]):
        _fail("$.guard.spec", "the Guard window must be the profile window")
    if not (research["valid_from"] <= guard["valid_from"] and research["valid_to"] >= guard["valid_to"]):
        _fail("$.research.spec", "the research window must cover the Guard window")

    tradable = {u["symbol"] for u in guard["universe"]}
    discoverable = {u["symbol"] for u in research["universe"]}
    if not tradable <= discoverable:
        _fail("$.research.spec", f"research universe misses tradable symbols: {sorted(tradable - discoverable)}")

    if _hhmmss(research["brief"]["submit_by_et"]) > _hhmmss(guard["rails"]["submit_deadline_et"]):
        _fail("$", "research must submit before the Guard's submit deadline")
    for key in ("guard", "research"):
        if not (ROOT / profile[key]["deployed_artifact"]).exists():
            _fail(f"$.{key}.deployed_artifact", "does not exist")
    local = profile["runtime"].get("local_config")
    if local and not (ROOT / local).exists():
        _fail("$.runtime.local_config", "does not exist")
    if profile["runtime"].get("dashboard_scope_last4") not in (None, acct["last4"]):
        _fail("$.runtime.dashboard_scope_last4", "dashboard scope must be the profile account")

    pack = _check_policy(profile, guard)
    profile["_resolved"] = {"guard": guard, "research": research, "pack": pack}


def _check_policy(profile, guard):
    pack_path = ROOT / profile["policy"]["pack"]
    pack = json.loads(_read(pack_path))
    for key in ("pack_id", "initial_assets_usd", "per_name_cap", "price_floor_usd",
                "orders_per_day_ceiling", "max_positions_ceiling",
                "gross_margin_ceiling_x_initial"):
        if key not in pack:
            _fail(f"$.policy.pack.{key}", "missing from the policy pack")

    initial = pack["initial_assets_usd"]
    cap_abs = pack["per_name_cap"]["absolute_usd"]
    if abs(pack["per_name_cap"]["pct_of_initial"] * initial - cap_abs) > 1:
        _fail("$.policy.pack.per_name_cap", "percent and absolute cap disagree at the pack's initial assets")

    r = guard["rails"]
    checks = [
        ("per-name absolute cap", r["per_name_cap"]["absolute_usd"], cap_abs,
         "the Guard's cap may be stricter, never looser"),
        ("per-name percent cap", r["per_name_cap"]["pct_of_initial"], pack["per_name_cap"]["pct_of_initial"],
         "the Guard's cap may be stricter, never looser"),
        ("orders per day", r["orders_per_day"], pack["orders_per_day_ceiling"], "T&C ceiling"),
        ("max positions", r["max_positions"], pack["max_positions_ceiling"], "T&C ceiling"),
        ("gross cap", r["gross_cap_usd"], pack["gross_margin_ceiling_x_initial"] * initial, "T&C margin ceiling"),
    ]
    for name, got, limit, why in checks:
        if got > limit:
            _fail("$.guard.spec.rails", f"{name} {got} exceeds {limit} ({why})")
    if r["price_floor_usd"] < pack["price_floor_usd"]:
        _fail("$.guard.spec.rails", "price floor is below the T&C floor")
    for u in guard["universe"]:
        if u["tier_cap_usd"] > cap_abs:
            _fail("$.guard.spec.universe", f"{u['symbol']} tier cap exceeds the per-name cap")
    if profile["valid_to"] > pack.get("final_flat_by", profile["valid_to"]):
        _fail("$", "the profile must end flat by the pack's final_flat_by")
    return pack


def build_artifacts(profile):
    guard_text = runspec.render_prompt(runspec.CORE.read_text(), profile["_resolved"]["guard"])
    scout_text = scoutspec.render_prompt(scoutspec.CORE.read_text(), profile["_resolved"]["research"])
    manifest = {
        "profile_id": profile["profile_id"],
        "inputs": {
            "guard_spec": profile["guard"]["spec"],
            "guard_spec_sha256": _sha_of(ROOT / profile["guard"]["spec"]),
            "research_spec": profile["research"]["spec"],
            "research_spec_sha256": _sha_of(ROOT / profile["research"]["spec"]),
            "policy_pack": profile["policy"]["pack"],
            "policy_pack_sha256": _sha_of(ROOT / profile["policy"]["pack"]),
        },
        "outputs": {
            "guard.md": sha256(guard_text),
            "scout.md": sha256(scout_text),
        },
    }
    return {
        "guard.md": guard_text,
        "scout.md": scout_text,
        "manifest.json": json.dumps(manifest, indent=2, sort_keys=True) + "\n",
    }


def _deployed_state(profile, name, text):
    key = "guard" if name == "guard.md" else "research"
    path = ROOT / profile[key]["deployed_artifact"]
    return "matches the deployed artifact" if _sha_of(path) == sha256(text) else "differs (render is a candidate)"


def main(argv=None):
    ap = argparse.ArgumentParser(prog="tea.profile", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate", help="validate a profile and its specs")
    v.add_argument("profile")
    p = sub.add_parser("plan", help="show the artifacts a profile renders, without writing")
    p.add_argument("profile")
    r = sub.add_parser("render", help="write the artifacts and the hash manifest")
    r.add_argument("--profile", required=True)
    r.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    profile_path = args.profile

    try:
        profile = load(profile_path)
    except SpecError as exc:
        print(f"INVALID: {exc}", file=sys.stderr)
        return 2

    if args.cmd == "validate":
        for warning in profile["_resolved"]["guard"].get("_warnings", []) + \
                profile["_resolved"]["research"].get("_warnings", []):
            print(f"warning: {warning}")
        g, s = profile["_resolved"]["guard"], profile["_resolved"]["research"]
        print(f"ok: {profile['profile_id']} — {len(g['sleeves'])} Guard sleeves, "
              f"{len(s['universe'])} research symbols, policy {profile['_resolved']['pack']['pack_id']}, "
              f"account ••{profile['account']['last4']}")
        return 0

    artifacts = build_artifacts(profile)
    if args.cmd == "plan":
        for name in ("guard.md", "scout.md"):
            text = artifacts[name]
            print(f"{name:10s} {sha256(text)[:16]}…  {len(text.splitlines()):4d} lines  "
                  f"{_deployed_state(profile, name, text)}")
        print(f"{'manifest':10s} profile {profile['profile_id']} — inputs and output hashes")
        return 0

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    for name, text in artifacts.items():
        (out / name).write_text(text)
        print(f"{name:10s} {sha256(text)}")
    print(f"rendered {len(artifacts)} files → {out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
