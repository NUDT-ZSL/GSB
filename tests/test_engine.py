import unittest

from railcodec.attribution import build_attribution
from railcodec.compare import compare_configurations
from railcodec.engine import run_scenario
from railcodec.generator import generate_scenario
from railcodec.loader import validate_scenario_data
from railcodec.util import canonical_json


def scenario_data(
    *,
    encoder_capacity=60,
    decoder_capacity=60,
    max_capacity=60,
    policy="insert_absent",
    hot_field_names=("a",),
    messages=None,
):
    if messages is None:
        messages = []
    return {
        "schema_version": "railcodec-v1",
        "seed": 7,
        "defaults": {
            "encoder_dynamic_table_capacity": encoder_capacity,
            "decoder_dynamic_table_capacity": decoder_capacity,
            "max_table_capacity": max_capacity,
            "insertion_policy": policy,
            "eviction_policy": "fifo",
            "hot_field_names": list(hot_field_names),
            "entry_overhead_bytes": 0,
            "late_threshold_seconds": 90,
        },
        "station_configs": [
            {
                "station_code": "S1",
                "encoder_dynamic_table_capacity": encoder_capacity,
                "decoder_dynamic_table_capacity": decoder_capacity,
                "max_table_capacity": max_capacity,
                "insertion_policy": policy,
                "eviction_policy": "fifo",
                "hot_field_names": list(hot_field_names),
            }
        ],
        "messages": messages,
    }


def message(message_id, fields, index=0):
    return {
        "message_id": message_id,
        "station_code": "S1",
        "train_id": "T-1",
        "job_type": "formation_change",
        "payload_kind": "load_list",
        "header_fields": fields,
    }


def field(name, value, **kwargs):
    return {"name": name, "value": value, **kwargs}


class EngineTests(unittest.TestCase):
    def test_manual_exact_fill_then_fifo_eviction(self):
        data = scenario_data(
            messages=[
                message(
                    "M1",
                    [
                        field("a", "A" * 19),
                        field("b", "B" * 19),
                        field("c", "C" * 19),
                    ],
                ),
                message("M2", [field("d", "D" * 19)]),
            ]
        )
        scenario = validate_scenario_data(data)
        bundle = run_scenario(scenario)

        first = bundle.timeline[0]
        self.assertEqual(first["encoder_table"]["used_bytes"], 60)
        self.assertEqual(first["encoder_table"]["insert_count"], 3)
        self.assertEqual(first["encoder_evictions_this_message"], [])
        self.assertEqual(
            [
                (entry["name"], entry["relative_index"])
                for entry in first["encoder_table"]["entries_oldest_to_newest"]
            ],
            [("a", 2), ("b", 1), ("c", 0)],
        )

        second = bundle.timeline[1]
        self.assertEqual(second["encoder_table"]["used_bytes"], 60)
        self.assertEqual(second["encoder_table"]["insert_count"], 4)
        self.assertEqual(
            [
                (entry["name"], entry["relative_index"])
                for entry in second["encoder_table"]["entries_oldest_to_newest"]
            ],
            [("b", 2), ("c", 1), ("d", 0)],
        )
        self.assertEqual(len(second["encoder_evictions_this_message"]), 1)
        eviction = second["encoder_evictions_this_message"][0]
        self.assertEqual(eviction["entry_name"], "a")
        self.assertEqual(eviction["entry_insert_count"], 1)
        self.assertEqual(second["encoder_evictions_this_message"][0]["making_room_for"]["name"], "d")

    def test_decoder_capacity_mismatch_blocks_evicted_hot_reference(self):
        data = scenario_data(
            encoder_capacity=60,
            decoder_capacity=40,
            messages=[
                message(
                    "M1",
                    [
                        field("a", "A" * 19),
                        field("b", "B" * 19),
                        field("c", "C" * 19),
                    ],
                ),
                message(
                    "M2",
                    [
                        field(
                            "a",
                            "A" * 19,
                            representation="dynamic",
                            relative_index=2,
                        )
                    ],
                ),
            ],
        )
        scenario = validate_scenario_data(data)
        bundle = run_scenario(scenario)
        self.assertEqual(len(bundle.blocks), 1)
        block = bundle.blocks[0]
        self.assertEqual(block["field_path"], "messages[1].header_fields[0]")
        self.assertEqual(block["original_relative_index"], 2)
        self.assertEqual(block["reason"], "entry_evicted_before_reference")
        self.assertEqual(block["attribution"]["category"], "insertion_pressure")
        self.assertEqual(block["attribution"]["evicted_entry"]["name"], "a")
        attribution = build_attribution(bundle)
        self.assertEqual(attribution["summary"]["insertion_pressure_count"], 1)
        self.assertEqual(len(attribution["by_header_set"]), 1)

    def test_explicit_relative_index_out_of_range(self):
        data = scenario_data(
            messages=[
                message(
                    "M1",
                    [
                        field(
                            "a",
                            "A",
                            representation="dynamic",
                            relative_index=99,
                        )
                    ],
                )
            ]
        )
        scenario = validate_scenario_data(data)
        bundle = run_scenario(scenario)
        self.assertEqual(len(bundle.blocks), 1)
        self.assertEqual(bundle.blocks[0]["original_relative_index"], 99)
        self.assertEqual(bundle.blocks[0]["reason"], "relative_index_out_of_range")
        self.assertEqual(
            bundle.blocks[0]["attribution"]["category"], "state_desynchronization"
        )

    def test_capacity_above_max_is_field_path_error(self):
        data = scenario_data(encoder_capacity=61, decoder_capacity=60, max_capacity=60)
        scenario = validate_scenario_data(data)
        self.assertTrue(scenario.errors)
        codes = {item.code for item in scenario.errors}
        self.assertIn("encoder_capacity_exceeds_max", codes)
        path = next(
            item.path
            for item in scenario.errors
            if item.code == "encoder_capacity_exceeds_max"
        )
        self.assertEqual(path, "defaults.encoder_dynamic_table_capacity")

    def test_capacity_below_max_is_warning_not_error(self):
        data = scenario_data(
            encoder_capacity=40,
            decoder_capacity=30,
            max_capacity=60,
            messages=[message("M1", [field("a", "A" * 19)])],
        )
        scenario = validate_scenario_data(data)
        self.assertFalse(scenario.errors)
        self.assertTrue(
            any(
                item.code == "encoder_capacity_below_max"
                for item in scenario.warnings
            )
        )


class DeterminismTests(unittest.TestCase):
    def test_generator_is_reproducible_and_first_message_exactly_fills(self):
        first = generate_scenario(20261207, 12)
        second = generate_scenario(20261207, 12)
        self.assertEqual(canonical_json(first), canonical_json(second))
        scenario = validate_scenario_data(first)
        bundle = run_scenario(scenario)
        defaults = first["defaults"]
        self.assertEqual(
            bundle.timeline[0]["encoder_table"]["used_bytes"],
            defaults["encoder_dynamic_table_capacity"],
        )
        self.assertEqual(bundle.timeline[0]["encoder_evictions_this_message"], [])
        self.assertIn("capacity-exact-fill", scenario.messages[0].generator_tags)

    def test_full_run_is_reproducible(self):
        data = generate_scenario(20261207, 8)
        scenario = validate_scenario_data(data)
        first = run_scenario(scenario)
        second = run_scenario(scenario)
        self.assertEqual(
            canonical_json(first.timeline),
            canonical_json(second.timeline),
        )
        self.assertEqual(
            canonical_json(first.evictions),
            canonical_json(second.evictions),
        )
        self.assertEqual(
            canonical_json(build_attribution(first)),
            canonical_json(build_attribution(second)),
        )

    def test_config_comparison_reduces_default_blocks(self):
        scenario = validate_scenario_data(generate_scenario(20261207, 12))
        bundle = run_scenario(scenario)
        comparison = compare_configurations(scenario, bundle)
        self.assertTrue(comparison["recommendations"])
        for recommendation in comparison["recommendations"]:
            self.assertGreaterEqual(
                recommendation["blocked_messages_reduced"], 0
            )
            self.assertGreaterEqual(
                recommendation["recommended"]["blocked_message_count"],
                0,
            )


if __name__ == "__main__":
    unittest.main()
