import copy
import json
import unittest
from pathlib import Path

from tea import research_harness as rh
from tea.contracts import ContractError, check_research_proposal

ROOT = Path(__file__).resolve().parents[1]
REFERENCE = ROOT / "skills" / "research-harness" / "reference"


class ReferenceReproductionTests(unittest.TestCase):
    """A study that cannot be re-run from its own artifact is a story, not evidence."""

    def test_every_preset_reproduces_its_reference(self):
        for name in rh.list_presets():
            with self.subTest(preset=name):
                ref = json.loads((REFERENCE / f"{name}.json").read_text())
                study = rh.run(rh.load_preset(name))
                if study["sample"]["last"] != ref["last"]:
                    self.skipTest(f"bars advanced past {ref['last']}; regenerate the reference")
                self.assertEqual(study["data_sha256"], ref["data_sha256"])
                self.assertEqual(study["results"], ref["results"])
                self.assertEqual(study["sample"]["sessions"], ref["sessions"])

    def test_dip_halt_models_differ(self):
        daily = rh.run(rh.load_preset("dip_base_daily_halt"))["results"]
        absolute = rh.run(rh.load_preset("dip_base_absolute_halt"))["results"]
        self.assertGreater(daily["halt_days"], absolute["halt_days"])
        self.assertLess(daily["max_dd_pct"], absolute["max_dd_pct"])
        self.assertGreater(daily["window_worst_pct"], absolute["window_worst_pct"])


class ProposalContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.study = rh.run(rh.load_preset("dip_base_daily_halt"))
        cls.proposal = rh.build_proposal(cls.study)

    def test_valid_proposal_passes(self):
        check_research_proposal(self.proposal)

    def test_authority_is_none_and_no_broker_writes(self):
        self.assertEqual(self.proposal["authority"], "NONE")
        self.assertEqual(self.proposal["broker_writes"], 0)

    def test_authority_cannot_be_granted(self):
        bad = copy.deepcopy(self.proposal)
        bad["authority"] = "ORDER"
        with self.assertRaises(ContractError):
            check_research_proposal(bad)

    def test_broker_writes_rejected(self):
        bad = copy.deepcopy(self.proposal)
        bad["broker_writes"] = 1
        with self.assertRaises(ContractError):
            check_research_proposal(bad)

    def test_propose_change_requires_requested_change(self):
        bad = rh.build_proposal(self.study, recommendation="PROPOSE_CHANGE")
        with self.assertRaises(ContractError):
            check_research_proposal(bad)

    def test_requested_change_always_needs_a_human(self):
        change = {"rule_path": "halts.daily_loss_usd", "from": "97500 absolute", "to": "prior close - 2500",
                  "reason": "measured as the approved rule written in decision 0019", "requires_human_decision": True}
        proposal = rh.build_proposal(self.study, recommendation="PROPOSE_CHANGE", requested_change=change)
        check_research_proposal(proposal)
        change["requires_human_decision"] = False
        with self.assertRaises(ContractError):
            check_research_proposal(proposal)

    def test_keep_current_cannot_carry_a_change(self):
        change = {"rule_path": "halt_mode", "from": "daily", "to": "absolute",
                  "reason": "measurement only", "requires_human_decision": True}
        bad = rh.build_proposal(self.study, recommendation="KEEP_CURRENT", requested_change=change)
        with self.assertRaises(ContractError):
            check_research_proposal(bad)

    def test_out_of_sample_claim_rejected(self):
        bad = copy.deepcopy(self.proposal)
        bad["sample"]["in_sample"] = False
        with self.assertRaises(ContractError):
            check_research_proposal(bad)

    def test_proposal_id_is_deterministic(self):
        self.assertEqual(self.proposal["proposal_id"], rh.build_proposal(self.study)["proposal_id"])
        self.assertRegex(self.proposal["proposal_id"], r"^[0-9a-f]{24}$")

    def test_verify_roundtrip(self):
        study = rh.verify(self.proposal)
        self.assertEqual(study["results"], self.proposal["results"])

    def test_tampered_result_is_caught(self):
        bad = copy.deepcopy(self.proposal)
        bad["results"]["mean_trade_pct"] += 0.5
        with self.assertRaises(rh.StudySpecError):
            rh.verify(bad)

    def test_tampered_data_hash_is_caught(self):
        bad = copy.deepcopy(self.proposal)
        bad["data_sha256"] = "0" * 64
        with self.assertRaises(rh.StudySpecError):
            rh.verify(bad)


class SpecRejectionTests(unittest.TestCase):
    def test_unknown_param_rejected(self):
        spec = rh.load_preset("dip_base_daily_halt")
        spec["params"]["stop_pctt"] = 0.05
        with self.assertRaises(rh.StudySpecError):
            rh.normalise(spec)

    def test_unknown_top_level_key_rejected(self):
        spec = rh.load_preset("dip_base_daily_halt")
        spec["univerze"] = ["SPY"]
        with self.assertRaises(rh.StudySpecError):
            rh.normalise(spec)

    def test_missing_bars_fails_closed(self):
        spec = {"study_id": "ghost", "family": "trend_follow", "symbol": "NOPE", "params": {"sma": 50}}
        with self.assertRaises(rh.StudySpecError):
            rh.run(spec)

    def test_positive_dip_threshold_rejected(self):
        spec = rh.load_preset("dip_base_daily_halt")
        spec["params"]["etf_threshold"] = 0.05
        with self.assertRaises(rh.StudySpecError):
            rh.normalise(spec)


class TrendFamilyTests(unittest.TestCase):
    def test_trend_reports_exposure_and_no_halts(self):
        results = rh.run(rh.load_preset("trend_spy_sma200"))["results"]
        self.assertEqual(results["halt_days"], 0)
        self.assertGreater(results["exposure_pct"], 50.0)
        self.assertGreater(results["window_windows"], 100)


if __name__ == "__main__":
    unittest.main()
