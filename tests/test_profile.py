"""The profile is the deployable unit: one manifest, two renders, one policy pack.

These tests prove the cross-plane agreement actually binds — a profile whose account,
window, universe or policy disagrees with either spec is refused, and a good profile
renders both artifacts deterministically with a manifest whose hashes match the bytes.
"""
from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from tea import profile as profile_mod
from tea.runspec import SpecError

ROOT = Path(__file__).resolve().parents[1]
PROFILES = sorted((ROOT / "agents" / "reusable" / "profiles").glob("*.json"))


def _load_base():
    return json.loads(PROFILES[0].read_text())


def _write_temp(obj):
    import os
    fd, name = tempfile.mkstemp(suffix=".json")
    with os.fdopen(fd, "w") as fh:
        json.dump(obj, fh)
    return Path(name)


class ProfilesAreValid(unittest.TestCase):
    def test_at_least_one_profile(self):
        self.assertTrue(PROFILES, "no profiles found in agents/reusable/profiles/")

    def test_every_profile_resolves(self):
        for path in PROFILES:
            with self.subTest(profile=path.name):
                p = profile_mod.load(path)
                self.assertIn("guard", p["_resolved"])
                self.assertIn("research", p["_resolved"])
                self.assertIn("pack", p["_resolved"])

    def test_guard_and_research_agree_with_the_profile(self):
        p = profile_mod.load(PROFILES[0])
        g, s = p["_resolved"]["guard"], p["_resolved"]["research"]
        self.assertEqual(g["account"]["last4"], p["account"]["last4"])
        self.assertEqual(s["account"]["last4"], p["account"]["last4"])
        self.assertEqual(g["capital_usd"], p["account"]["starting_capital_usd"])
        self.assertEqual((g["valid_from"], g["valid_to"]), (p["valid_from"], p["valid_to"]))
        self.assertLessEqual(s["valid_from"], g["valid_from"])
        self.assertGreaterEqual(s["valid_to"], g["valid_to"])

    def test_competition_pack_matches_the_frozen_tc_numbers(self):
        pack = profile_mod.load(PROFILES[0])["_resolved"]["pack"]
        self.assertEqual(pack["initial_assets_usd"], 100_000)
        self.assertEqual(pack["per_name_cap"]["absolute_usd"], 40_000)
        self.assertEqual(pack["per_name_cap"]["pct_of_initial"], 0.40)
        self.assertEqual(pack["orders_per_day_ceiling"], 200)
        self.assertEqual(pack["max_positions_ceiling"], 100)


class BadProfilesAreRejected(unittest.TestCase):
    def _assert_rejected(self, mutate, name):
        p = _load_base()
        mutate(p)
        with self.subTest(case=name):
            with self.assertRaises(SpecError):
                profile_mod._check_profile(p)

    def test_account_last4_mismatch(self):
        self._assert_rejected(lambda p: p["account"].__setitem__("last4", "0000"),
                              "account last4 disagrees with the specs")

    def test_capital_mismatch(self):
        self._assert_rejected(lambda p: p["account"].__setitem__("starting_capital_usd", 90_000),
                              "capital disagrees with the Guard spec")

    def test_window_mismatch(self):
        self._assert_rejected(lambda p: p.__setitem__("valid_to", "2026-11-29T02:00:00Z"),
                              "profile window disagrees with the Guard spec")

    def test_dashboard_scope_mismatch(self):
        self._assert_rejected(lambda p: p["runtime"].__setitem__("dashboard_scope_last4", "6810"),
                              "dashboard scope must be the profile account")

    def test_missing_deployed_artifact(self):
        self._assert_rejected(lambda p: p["guard"].__setitem__("deployed_artifact", "agents/prompts/nope.txt"),
                              "deployed artifact path must exist")

    def test_missing_local_config(self):
        self._assert_rejected(lambda p: p["runtime"].__setitem__("local_config", "config/nope.json"),
                              "local config path must exist")

    def test_research_window_must_cover_the_guard_window(self):
        p = _load_base()
        spec = json.loads((ROOT / p["research"]["spec"]).read_text())
        spec["valid_to"] = "2026-11-20T02:00:00Z"
        tmp = _write_temp(spec)
        try:
            p["research"]["spec"] = str(tmp)
            with self.assertRaises(SpecError):
                profile_mod._check_profile(p)
        finally:
            tmp.unlink(missing_ok=True)

    def test_research_universe_must_cover_every_tradable_symbol(self):
        p = _load_base()
        spec = json.loads((ROOT / p["research"]["spec"]).read_text())
        spec["universe"] = [u for u in spec["universe"] if u["symbol"] != "TSLA"]
        tmp = _write_temp(spec)
        try:
            p["research"]["spec"] = str(tmp)
            with self.assertRaises(SpecError):
                profile_mod._check_profile(p)
        finally:
            tmp.unlink(missing_ok=True)

    def test_a_stricter_policy_than_the_guard_is_rejected_too(self):
        """The pack is a ceiling on what may ship; a Guard looser than the pack is a finding."""
        p = _load_base()
        pack = json.loads((ROOT / p["policy"]["pack"]).read_text())
        pack["orders_per_day_ceiling"] = 10
        tmp = _write_temp(pack)
        try:
            p["policy"]["pack"] = str(tmp)
            with self.assertRaises(SpecError):
                profile_mod._check_profile(p)
        finally:
            tmp.unlink(missing_ok=True)

    def test_price_floor_below_the_pack_is_rejected(self):
        p = _load_base()
        pack = json.loads((ROOT / p["policy"]["pack"]).read_text())
        pack["price_floor_usd"] = 2.0
        tmp = _write_temp(pack)
        try:
            p["policy"]["pack"] = str(tmp)
            with self.assertRaises(SpecError):
                profile_mod._check_profile(p)
        finally:
            tmp.unlink(missing_ok=True)


class RenderIsDeterministic(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.profile = profile_mod.load(PROFILES[0])
        cls.artifacts = profile_mod.build_artifacts(cls.profile)

    def test_same_profile_same_bytes(self):
        again = profile_mod.build_artifacts(profile_mod.load(PROFILES[0]))
        self.assertEqual(self.artifacts, again)

    def test_both_artifacts_carry_their_generated_spec_block(self):
        self.assertIn("## 0. Run specification", self.artifacts["guard.md"])
        self.assertIn("## 0. Research specification", self.artifacts["scout.md"])

    def test_manifest_hashes_match_the_rendered_bytes(self):
        manifest = json.loads(self.artifacts["manifest.json"])
        for name, text in self.artifacts.items():
            if name == "manifest.json":
                continue
            self.assertEqual(manifest["outputs"][name], profile_mod.sha256(text))
        self.assertEqual(manifest["inputs"]["guard_spec_sha256"],
                         profile_mod._sha_of(ROOT / manifest["inputs"]["guard_spec"]))
        self.assertEqual(manifest["inputs"]["research_spec_sha256"],
                         profile_mod._sha_of(ROOT / manifest["inputs"]["research_spec"]))
        self.assertEqual(manifest["inputs"]["policy_pack_sha256"],
                         profile_mod._sha_of(ROOT / manifest["inputs"]["policy_pack"]))

    def test_cli_validate_plan_render(self):
        sink = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp:
            with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
                self.assertEqual(profile_mod.main(["validate", str(PROFILES[0])]), 0)
                self.assertEqual(profile_mod.main(["plan", str(PROFILES[0])]), 0)
                self.assertEqual(profile_mod.main(
                    ["render", "--profile", str(PROFILES[0]), "--out", tmp]), 0)
            out = Path(tmp)
            for name in ("guard.md", "scout.md", "manifest.json"):
                self.assertTrue((out / name).exists(), name)
            manifest = json.loads((out / "manifest.json").read_text())
            self.assertEqual(manifest["outputs"]["guard.md"],
                             profile_mod.sha256((out / "guard.md").read_text()))


if __name__ == "__main__":
    unittest.main()
