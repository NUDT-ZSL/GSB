from __future__ import annotations

import json
import os
import tempfile
import unittest

from adjudicator.config import (
    load_aggregation_spec,
    load_detection_config,
)
from adjudicator.consistency import compare_group_maps
from adjudicator.errors import ConfigError, NotFoundError
from adjudicator.generator import generate_dataset
from adjudicator.model import GroupValue, aggregate_records
from adjudicator.pipeline import compare_distributions, replay, run_analysis
from adjudicator.planner import build_selection_comparisons
from adjudicator.summary import compute_summary


SPEC_ID = "test-component-channel-v1"


def detection_payload(distribution, record_count=320, dataset_id="test-data"):
    return {
        "dataset_id": dataset_id,
        "seed": 1234567,
        "record_count": record_count,
        "component_count": 20,
        "channels_per_component": 20,
        "channel_count_min": 3,
        "channel_count_max": 10,
        "max_channel_no": 24,
        "amplitude_min": 10,
        "amplitude_max": 9000,
        "defect_rate_permille": 120,
        "timestamp_start": "2026-01-01T00:00:00+00:00",
        "timestamp_step_seconds": 3,
        "head_group_fraction_percent": 10,
        "distribution": distribution,
    }


def spec_payload(
    spec_id=SPEC_ID,
    group_key_mode="component_channel",
    sort_buffer=32,
    fan_in=2,
    partitions=4,
    hash_bucket=32,
):
    return {
        "spec_id": spec_id,
        "group_key_mode": group_key_mode,
        "count_target": "record_count",
        "sum_target": "amplitude_sum",
        "memory_budget": {
            "sort_buffer_records": sort_buffer,
            "merge_fan_in": fan_in,
            "hash_partition_count": partitions,
            "hash_bucket_records": hash_bucket,
        },
    }


class KernelTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = self.temp.name

    def tearDown(self):
        self.temp.cleanup()

    def write_json(self, name, value):
        path = os.path.join(self.root, name)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(value, handle)
        return path

    def load_pair(self, detection, spec=None):
        detection_path = self.write_json("detection.json", detection)
        spec_path = self.write_json("spec.json", spec or spec_payload())
        return (
            load_detection_config(detection_path),
            load_aggregation_spec(spec_path),
        )

    def test_config_errors_carry_field_paths(self):
        bad = detection_payload({"mode": "balanced"})
        bad["record_count"] = "not-an-int"
        path = self.write_json("bad.json", bad)
        with self.assertRaises(ConfigError) as context:
            load_detection_config(path)
        self.assertEqual(context.exception.code, "E_CONFIG")
        self.assertEqual(context.exception.field, "record_count")

        bad_spec = spec_payload(hash_bucket=0)
        spec_path = self.write_json("bad-spec.json", bad_spec)
        with self.assertRaises(ConfigError) as context:
            load_aggregation_spec(spec_path)
        self.assertEqual(
            context.exception.field, "memory_budget.hash_bucket_records"
        )

    def test_deterministic_all_unique_generator_and_truth(self):
        detection = detection_payload(
            {"mode": "all_unique"}, record_count=200, dataset_id="unique"
        )
        detection["channels_per_component"] = 20
        detection["channel_count_min"] = 20
        detection["channel_count_max"] = 20
        config, spec = self.load_pair(detection)
        first = generate_dataset(config, spec)
        second = generate_dataset(config, spec)
        self.assertEqual(first.records, second.records)
        self.assertEqual(first.truth, second.truth)
        self.assertEqual(len(first.truth), 200)
        self.assertTrue(
            all(value.count == 1 for value in first.truth.values())
        )
        self.assertEqual(
            sum(value.amplitude_sum for value in first.truth.values()),
            sum(record.amplitude for record in first.records),
        )

    def test_concentration_and_single_skew_shapes(self):
        concentration = detection_payload(
            {
                "mode": "channel_concentration",
                "concentrated_component_count": 3,
                "concentrated_component_share_percent": 70,
                "concentrated_channels_per_component": 2,
                "concentrated_channel_share_percent": 80,
            },
            record_count=400,
            dataset_id="concentrated",
        )
        config, spec = self.load_pair(concentration)
        generated = generate_dataset(config, spec)
        sizes = [len(channels) for channels in generated.component_channel_sets.values()]
        self.assertGreater(max(sizes) - min(sizes), 0)
        top_count = max(value.count for value in generated.truth.values())
        self.assertGreater(top_count, 0)

        skewed = detection_payload(
            {
                "mode": "single_skewed_key",
                "skew_ratio_percent": 70,
                "skew_component_index": 0,
                "skew_channel_no": 1,
            },
            record_count=400,
            dataset_id="skewed",
        )
        config, spec = self.load_pair(skewed)
        generated = generate_dataset(config, spec)
        top_count = max(value.count for value in generated.truth.values())
        self.assertGreaterEqual(top_count, 280)

    def test_summary_is_stable_and_integer_only(self):
        detection = detection_payload(
            {
                "mode": "channel_concentration",
                "concentrated_component_count": 3,
                "concentrated_component_share_percent": 60,
                "concentrated_channels_per_component": 2,
                "concentrated_channel_share_percent": 70,
            }
        )
        config, spec = self.load_pair(detection)
        generated = generate_dataset(config, spec)
        first = compute_summary(
            generated.records, spec.group_key_mode, config.head_group_fraction_percent
        )
        second = compute_summary(
            generated.records, spec.group_key_mode, config.head_group_fraction_percent
        )
        self.assertEqual(first, second)
        self.assertEqual(list(first.keys()), list(second.keys()))
        self.assertTrue(all(isinstance(value, int) for value in first.values()))
        self.assertEqual(first["record_count"], 320)
        self.assertEqual(
            first["head_group_records"]
            * 1_000_000
            // first["record_count"],
            first["head_group_ratio_ppm"],
        )

    def test_end_to_end_spills_truth_persistence_and_replay(self):
        detection = detection_payload(
            {
                "mode": "single_skewed_key",
                "skew_ratio_percent": 70,
                "skew_component_index": 0,
                "skew_channel_no": 1,
            },
            record_count=600,
            dataset_id="end-to-end-skew",
        )
        spec = spec_payload(sort_buffer=32, fan_in=2, partitions=4, hash_bucket=16)
        report = run_analysis(
            self.write_json("detection.json", detection),
            self.write_json("spec.json", spec),
            os.path.join(self.root, "storage"),
        )
        self.assertTrue(report["truth_verification"]["all_paths_match_truth"])
        self.assertTrue(report["consistency"]["is_consistent"])
        self.assertGreater(report["hash_aggregation"]["spill_records"], 0)
        self.assertGreater(report["hash_aggregation"]["spill_chain_total"], 0)
        self.assertGreater(report["sort_aggregation"]["merge_pass_count"], 2)
        self.assertEqual(report["consistency"]["difference_total"], 0)

        replayed = replay(
            os.path.join(self.root, "storage"), SPEC_ID
        )
        self.assertTrue(replayed["verified_checksums"])
        self.assertEqual(
            replayed["artifacts"]["sort_run_ledger"],
            report["sort_aggregation"]["run_ledger"],
        )
        self.assertEqual(
            replayed["artifacts"]["sort_merge_ledger"],
            report["sort_aggregation"]["merge_ledger"],
        )
        self.assertEqual(
            replayed["artifacts"]["hash_segment_manifest"],
            report["hash_aggregation"]["segment_manifest"],
        )
        self.assertEqual(
            replayed["artifacts"]["hash_partition_ledger"],
            report["hash_aggregation"]["partition_ledger"],
        )

        second = run_analysis(
            self.write_json("detection.json", detection),
            self.write_json("spec.json", spec),
            os.path.join(self.root, "storage"),
        )
        replay_second = replay(os.path.join(self.root, "storage"), SPEC_ID)
        self.assertEqual(
            replay_second["artifacts"]["hash_segment_manifest"],
            second["hash_aggregation"]["segment_manifest"],
        )
        self.assertEqual(
            replay_second["artifacts"]["sort_groups"],
            replayed["artifacts"]["sort_groups"],
        )

    def test_missing_spec_returns_not_found(self):
        with self.assertRaises(NotFoundError) as context:
            replay(os.path.join(self.root, "does-not-exist"), "missing")
        self.assertEqual(context.exception.code, "E_NOT_FOUND")
        self.assertEqual(context.exception.field, "spec_id")

    def test_compare_distribution_reselects_and_remeasures(self):
        before = detection_payload(
            {
                "mode": "single_skewed_key",
                "skew_ratio_percent": 70,
                "skew_component_index": 0,
                "skew_channel_no": 1,
            },
            record_count=600,
            dataset_id="before",
        )
        after = detection_payload(
            {"mode": "all_unique"}, record_count=600, dataset_id="after"
        )
        after["channels_per_component"] = 40
        after["channel_count_min"] = 40
        after["channel_count_max"] = 40
        after["max_channel_no"] = 40
        before_path = self.write_json("before.json", before)
        after_path = self.write_json("after.json", after)
        spec_path = self.write_json(
            "spec.json",
            spec_payload(
                sort_buffer=600,
                fan_in=2,
                partitions=4,
                hash_bucket=256,
            ),
        )
        combined = compare_distributions(before_path, after_path, spec_path)
        self.assertTrue(combined["operator_switch"]["switched"])
        self.assertIn(
            combined["operator_switch"]["after_selected_operator"],
            {"sort", "hash"},
        )
        self.assertTrue(
            combined["after"]["truth_verification"][
                "all_paths_match_truth"
            ]
        )
        measured = combined["remeasurement_against_estimate"]
        self.assertEqual(
            measured["actual_selected_path_spill_records"],
            (
                combined["after"]["actual_spill"]["sort_spill_records"]
                if measured["selected_operator_after_redistribution"] == "sort"
                else combined["after"]["actual_spill"]["hash_spill_records"]
            ),
        )

    def test_planner_is_deterministic_and_integer_only(self):
        detection = detection_payload(
            {
                "mode": "channel_concentration",
                "concentrated_component_count": 3,
                "concentrated_component_share_percent": 60,
                "concentrated_channels_per_component": 2,
                "concentrated_channel_share_percent": 70,
            }
        )
        config, spec = self.load_pair(detection)
        generated = generate_dataset(config, spec)
        summary = compute_summary(
            generated.records, spec.group_key_mode, config.head_group_fraction_percent
        )
        first = build_selection_comparisons(summary, spec.memory_budget)
        second = build_selection_comparisons(summary, spec.memory_budget)
        self.assertEqual(first, second)
        self.assertEqual(
            first["record_count_double"]["summary"]["record_count"],
            summary["record_count"] * 2,
        )
        self.assertIn(
            first["base"]["selected_operator"], {"sort", "hash"}
        )

        def assert_integer_costs(value):
            if isinstance(value, dict):
                for key, child in value.items():
                    if key in {
                        "total_cost",
                        "sort_comparisons",
                        "merge_comparisons",
                        "spill_records",
                        "spill_segment_count",
                    }:
                        self.assertIsInstance(child, int)
                    assert_integer_costs(child)
            elif isinstance(value, list):
                for child in value:
                    assert_integer_costs(child)

        assert_integer_costs(first)

    def test_consistency_lists_all_three_difference_classes(self):
        left = {
            ("COMP-0001", 1): GroupValue(2, 100),
            ("COMP-0002", 1): GroupValue(1, 50),
        }
        right = {
            ("COMP-0001", 1): GroupValue(3, 120),
            ("COMP-0003", 1): GroupValue(1, 10),
        }
        comparison = compare_group_maps(
            left, right, "sort", "hash", "component_channel"
        )
        self.assertEqual(len(comparison["count_mismatches"]), 1)
        self.assertEqual(len(comparison["amplitude_sum_mismatches"]), 1)
        self.assertEqual(len(comparison["missing_on_sort"]), 1)
        self.assertEqual(len(comparison["missing_on_hash"]), 1)
        self.assertFalse(comparison["is_consistent"])
        self.assertGreater(comparison["difference_total"], 0)

    def test_component_grouping_mode_uses_record_aggregation(self):
        detection = detection_payload({"mode": "balanced"}, record_count=240)
        component_spec = spec_payload(spec_id="component-spec", group_key_mode="component")
        config, spec = self.load_pair(detection, component_spec)
        generated = generate_dataset(config, spec)
        manual = aggregate_records(generated.records, "component")
        self.assertEqual(generated.truth, manual)
        self.assertLessEqual(len(generated.truth), config.component_count)


if __name__ == "__main__":
    unittest.main()
