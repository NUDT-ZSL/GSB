from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path

from roast_sim.config import ConfigValidationError, validate_config
from roast_sim.engine import simulate
from roast_sim.generator import (
    DEFAULT_SEED,
    build_sample,
    generate_revision,
    write_sample,
)
from roast_sim.replay import local_replay
from roast_sim.verify import verify_sample

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_DIR = ROOT / "samples" / "fixed"


class RoastSimulationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config_raw = json.loads(
            (SAMPLE_DIR / "config.json").read_text(encoding="utf-8")
        )
        cls.truth = json.loads(
            (SAMPLE_DIR / "generator_truth.json").read_text(encoding="utf-8")
        )
        cls.revision = json.loads(
            (SAMPLE_DIR / "revision.json").read_text(encoding="utf-8")
        )
        cls.config = validate_config(cls.config_raw)
        cls.outcome = simulate(cls.config)
        cls.result = cls.outcome.to_dict()

    def round_record(self, round_no: int):
        return next(
            round_record
            for round_record in self.result["rounds"]
            if round_record["round"] == round_no
        )

    def test_validation_collects_business_errors_with_card_and_path(self):
        raw = copy.deepcopy(self.config_raw)
        raw["cards"][1]["id"] = "C01"
        raw["cards"][2]["priority"] = "65"
        del raw["cards"][3]["prerequisites"]
        raw["cards"][4]["prerequisites"].append(
            {"type": "card_applied", "card_id": "NO_SUCH_CARD"}
        )
        raw["cards"][4]["prerequisites"].append(
            {"type": "state", "operator": ">=", "value": 100}
        )
        with self.assertRaises(ConfigValidationError) as raised:
            validate_config(raw)
        errors = raised.exception.errors
        codes = {error.code for error in errors}
        self.assertIn("ROAST_CARD_ID_DUPLICATE", codes)
        self.assertIn("ROAST_CARD_PRIORITY_NOT_INTEGER", codes)
        self.assertIn("ROAST_PREREQUISITES_MISSING", codes)
        self.assertIn("ROAST_PREREQUISITE_FIELD_MISSING", codes)
        self.assertIn("ROAST_CARD_REFERENCE_NOT_FOUND", codes)
        duplicate = next(
            error for error in errors if error.code == "ROAST_CARD_ID_DUPLICATE"
        )
        self.assertEqual(duplicate.card_id, "C01")
        self.assertEqual(duplicate.field_path, "cards[1].id")
        missing_prereq = next(
            error for error in errors if error.code == "ROAST_PREREQUISITES_MISSING"
        )
        self.assertEqual(missing_prereq.card_id, "C04")
        self.assertTrue(
            missing_prereq.field_path.endswith(".prerequisites")
        )
        missing_ref = next(
            error for error in errors if error.code == "ROAST_CARD_REFERENCE_NOT_FOUND"
        )
        self.assertEqual(missing_ref.card_id, "NO_SUCH_CARD")
        self.assertIn("cards[4].prerequisites", missing_ref.field_path)
        missing_field = next(
            error
            for error in errors
            if error.code == "ROAST_PREREQUISITE_FIELD_MISSING"
        )
        self.assertEqual(missing_field.card_id, "C05")
        self.assertTrue(missing_field.field_path.endswith(".key"))

    def test_priority_tie_uses_import_order_and_conflict_records_intermediate(self):
        round_two = self.round_record(2)
        self.assertEqual(round_two["effective_card_sequence"], ["C03", "C04"])
        first, second = round_two["effective_cards"]
        self.assertEqual(first["priority"], 65)
        self.assertEqual(first["import_order"], 3)
        self.assertEqual(second["priority"], 65)
        self.assertEqual(second["import_order"], 4)
        self.assertEqual(
            first["selection_basis"]["ordered_by"],
            ["priority DESC", "import_order ASC"],
        )
        conflict = next(
            item
            for item in round_two["write_conflicts"]
            if item["target"] == "temperature"
        )
        self.assertTrue(conflict["multiple_cards"])
        self.assertEqual(conflict["writer_card_ids"], ["C03", "C04"])
        self.assertEqual(conflict["intermediate_values"][0]["intermediate_after"], 147)
        self.assertEqual(
            conflict["intermediate_values"][0]["overwritten_by_next_card_id"],
            "C04",
        )
        self.assertEqual(round_two["state_after"]["temperature"], 135)

    def test_invalidated_candidate_is_deferred_and_revalidated_next_round(self):
        round_two = self.round_record(2)
        deferred = next(
            item for item in round_two["deferred_cards"] if item["card_id"] == "C02"
        )
        self.assertEqual(deferred["reason_code"], "PREREQUISITE_INVALIDATED_DURING_ROUND")
        self.assertEqual(deferred["cause_card_id"], "C03")
        self.assertEqual(deferred["retry_round"], 3)
        round_three = self.round_record(3)
        self.assertEqual(round_three["effective_card_sequence"], ["C05", "C02", "C06"])
        resolved = next(
            item for item in round_three["effective_cards"] if item["card_id"] == "C02"
        )
        self.assertTrue(resolved["was_deferred"])
        self.assertEqual(resolved["deferral_resolution"]["origin_round"], 2)
        self.assertEqual(
            resolved["deferral_resolution"]["resolved_after_card_id"], "C05"
        )
        start_revalidation = next(
            item
            for item in round_three["deferred_revalidations"]
            if item["card_id"] == "C02" and item["phase"] == "round_start"
        )
        pass_revalidation = next(
            item
            for item in round_three["deferred_revalidations"]
            if item["card_id"] == "C02" and item["phase"] == "before_activation"
        )
        self.assertEqual(start_revalidation["result"], "fail")
        self.assertEqual(pass_revalidation["result"], "pass")

    def test_active_response_mutex_and_unconsumed_response_inventory(self):
        round_two = self.round_record(2)
        self.assertNotIn("C06", round_two["effective_card_sequence"])
        mutex = round_two["response_mutex"][0]
        self.assertEqual(mutex["source"], "r2_heat")
        self.assertEqual(mutex["active_cards"], ["C02", "C03", "C04"])
        self.assertEqual(mutex["blocked_tokens"][0]["token_id"], "R0001")
        round_three = self.round_record(3)
        response_card = next(
            item for item in round_three["effective_cards"] if item["card_id"] == "C06"
        )
        self.assertEqual(
            response_card["response_trigger_consumed"]["token_id"], "R0001"
        )
        unconsumed = self.result["unconsumed_response_triggers"]
        self.assertEqual([item["token_id"] for item in unconsumed], ["R0002", "R0003"])
        self.assertEqual(
            {item["status"] for item in unconsumed}, {"pending"}
        )

    def test_bounds_are_clipped_and_reported(self):
        round_three = self.round_record(3)
        c05 = next(
            item for item in round_three["effective_cards"] if item["card_id"] == "C05"
        )
        bean_transition = next(
            item for item in c05["effects"] if item["target"] == "bean_lightness"
        )
        self.assertTrue(bean_transition["clipped"])
        self.assertEqual(bean_transition["clip_side"], "upper")
        self.assertEqual(bean_transition["raw_after"], 109)
        self.assertEqual(bean_transition["after"], 100)
        round_four = self.round_record(4)
        c07 = next(
            item for item in round_four["effective_cards"] if item["card_id"] == "C07"
        )
        temp_transition = next(
            item for item in c07["effects"] if item["target"] == "temperature"
        )
        self.assertTrue(temp_transition["clipped"])
        self.assertEqual(temp_transition["raw_after"], 257)
        self.assertEqual(temp_transition["after"], 220)
        self.assertEqual(round_four["state_after"]["temperature"], 215)

    def test_lower_bound_is_clipped_as_well(self):
        raw = {
            "state": {"temperature": 30, "bean_lightness": 30},
            "bounds": {
                "temperature": {"min": 20, "max": 220},
                "bean_lightness": {"min": 20, "max": 100},
            },
            "cards": [
                {
                    "id": "LOW",
                    "name": "快速降温",
                    "priority": 10,
                    "activation": "active",
                    "triggers": ["r1"],
                    "prerequisites": [],
                    "effects": [
                        {
                            "target": "temperature",
                            "operation": "add",
                            "value": -50,
                        },
                        {
                            "target": "bean_lightness",
                            "operation": "add",
                            "value": -50,
                        },
                    ],
                    "stage_marks": [],
                    "emits": [],
                }
            ],
            "recipe": {
                "max_rounds": 1,
                "rounds": [{"round": 1, "triggers": ["r1"]}],
            },
            "stages": [],
        }
        result = simulate(validate_config(raw)).to_dict()
        transitions = result["rounds"][0]["effective_cards"][0]["effects"]
        self.assertEqual(result["rounds"][0]["state_after"], {
            "temperature": 20,
            "bean_lightness": 20,
        })
        for transition in transitions:
            self.assertTrue(transition["clipped"])
            self.assertEqual(transition["clip_side"], "lower")
            self.assertEqual(transition["after"], 20)

    def test_stage_evidence_chain_matches_manual_derivation(self):
        stages = {
            item["stage_id"]: item
            for item in self.result["stage_assessment"]["stages"]
        }
        self.assertEqual(stages["drying"]["first_achieved_round"], 2)
        self.assertEqual(stages["drying"]["first_achieved_after_card_id"], "C03")
        self.assertEqual(stages["browning"]["first_achieved_round"], 4)
        self.assertEqual(stages["browning"]["first_achieved_after_card_id"], "C07")
        self.assertEqual(stages["development"]["first_achieved_round"], 5)
        self.assertEqual(stages["development"]["first_achieved_after_card_id"], "C09")
        self.assertEqual(self.result["stage_assessment"]["final_stage"], "development")
        browning_conditions = stages["browning"]["conditions"]
        bean_condition = browning_conditions[1]
        mark_condition = browning_conditions[2]
        self.assertEqual(bean_condition["first_satisfied_round"], 2)
        self.assertEqual(bean_condition["first_satisfied_after_card_id"], "C03")
        self.assertEqual(mark_condition["first_satisfied_round"], 3)
        self.assertEqual(mark_condition["first_satisfied_after_card_id"], "C06")
        proof = stages["browning"]["proof_chain"]
        self.assertEqual(proof[-1]["kind"], "stage_conjunction")
        self.assertEqual(proof[-1]["round"], 4)
        self.assertEqual(proof[-1]["after_card_id"], "C07")

    def test_local_replay_matches_full_replay_with_empty_diff(self):
        replay = local_replay(self.config, self.revision, baseline=self.outcome)
        self.assertEqual(replay.affected_round, 2)
        self.assertEqual(replay.differences, [])
        self.assertTrue(replay.stage_conclusion_match)
        payload = replay.to_dict()["local_replay"]
        self.assertEqual(payload["diff_count"], 0)
        self.assertTrue(payload["identical"])

    def test_generated_truth_verification_is_clean(self):
        verification = verify_sample(
            self.config,
            self.truth,
            revision=self.revision,
        )
        self.assertTrue(verification["ok"])
        self.assertEqual(verification["mismatch_count"], 0)

    def test_generator_is_deterministic_and_contains_required_scenarios(self):
        sample_a = build_sample(DEFAULT_SEED)
        sample_b = build_sample(DEFAULT_SEED)
        self.assertEqual(sample_a["config"], sample_b["config"])
        self.assertEqual(sample_a["truth"], sample_b["truth"])
        scenario = sample_a["truth"]["scenario_truth"]
        self.assertIn(
            (2, "C02"),
            {
                (item["round"], item["card_id"])
                for item in scenario["deferrals"]
            },
        )
        self.assertIn(
            (2, "temperature"),
            {
                (item["round"], item["target"])
                for item in scenario["write_conflicts"]
            },
        )
        self.assertTrue(
            any(
                item["round"] == 2 and item["source"] == "r2_heat"
                for item in scenario["active_response_mutex"]
            )
        )
        self.assertTrue(scenario["clipping"])
        self.assertTrue(scenario["unconsumed_response_triggers"])

    def test_write_sample_reproduces_committed_files(self):
        import tempfile

        with tempfile.TemporaryDirectory() as temp_dir:
            paths = write_sample(temp_dir, DEFAULT_SEED)
            for key in ("config", "truth", "revision"):
                committed = SAMPLE_DIR / f"{key}.json"
                if key == "config":
                    self.assertEqual(
                        json.loads(paths[key].read_text(encoding="utf-8")),
                        self.config_raw,
                    )
                elif key == "truth":
                    self.assertEqual(
                        json.loads(paths[key].read_text(encoding="utf-8")),
                        self.truth,
                    )
                else:
                    self.assertEqual(
                        json.loads(paths[key].read_text(encoding="utf-8")),
                        generate_revision(),
                    )


if __name__ == "__main__":
    unittest.main()
