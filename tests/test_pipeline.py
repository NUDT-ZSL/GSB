from __future__ import annotations

import contextlib
import copy
import io
import json
import unittest
from pathlib import Path

from claim_skew.cli import main
from claim_skew.config import PartitionSpec, normalize_config
from claim_skew.generator import default_config, dump_json, generate_manifest
from claim_skew.models import prepare_records
from claim_skew.partitioning import assign_initial_partitions
from claim_skew.pipeline import build_report


ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config" / "project.json"
MANIFEST_PATH = ROOT / "samples" / "manifest.json"


class PipelineEndToEndTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        cls.manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        cls.report = build_report(cls.config, cls.manifest)

    def test_checked_in_sample_is_reproducible_from_fixed_seed(self) -> None:
        generated = generate_manifest(default_config())
        self.assertEqual(
            dump_json(generated),
            MANIFEST_PATH.read_text(encoding="utf-8"),
        )

    def test_all_acceptance_checks_pass(self) -> None:
        self.assertTrue(self.report["acceptance"]["passed"])
        self.assertTrue(
            self.report["skew_assessment"]["skew_detected"]
        )
        self.assertTrue(
            self.report["consistency_check"]["consistent"]
        )
        self.assertTrue(
            self.report["balance_comparison"]["ratio_strictly_improved"]
        )

    def test_boundary_records_are_explicitly_retained(self) -> None:
        summary = self.report["input"]["disposition_summary"]
        rows = self.report["input"]["record_dispositions"]
        issues = {
            issue
            for row in rows
            for issue in row["issues"]
        }
        self.assertIn("MISSING_REQUIRED_FIELD:institution", issues)
        self.assertIn("DUPLICATE_RECORD_KEY", issues)
        self.assertIn("NEGATIVE_LOSS_AMOUNT", issues)
        self.assertEqual(summary["rejected_record_count"], 3)
        self.assertTrue(
            summary["accepted_plus_rejected_equals_input"]
        )
        self.assertEqual(
            summary["input_record_count"],
            self.report["split_plan"]["conservation"]["input_record_count"],
        )

    def test_split_conservation_and_capacity(self) -> None:
        plan = self.report["split_plan"]
        capacity = plan["max_records_per_subpartition"]
        self.assertTrue(plan["conservation"]["valid"])
        self.assertEqual(
            plan["conservation"]["input_record_count"],
            plan["conservation"]["allocated_record_count"],
        )
        for hot_key in plan["hot_keys"]:
            self.assertTrue(hot_key["conservation"]["valid"])
            self.assertEqual(
                hot_key["record_count"],
                sum(
                    item["record_count"]
                    for item in hot_key["salted_key_assignments"]
                ),
            )
            self.assertTrue(
                all(
                    item["record_count"] <= capacity
                    for item in hot_key["salted_key_assignments"]
                )
            )

    def test_local_aggregation_keeps_full_record_ledger(self) -> None:
        local = self.report["local_aggregation"]
        summary = self.report["input"]["disposition_summary"]
        self.assertEqual(
            local["record_count"], summary["input_record_count"]
        )
        self.assertEqual(
            local["accepted_record_count"],
            summary["accepted_record_count"],
        )
        self.assertEqual(
            local["rejected_record_count"],
            summary["rejected_record_count"],
        )
        self.assertTrue(
            local["accepted_plus_rejected_equals_record_count"]
        )

    def test_merge_matches_independent_single_stage_group_by_group(self) -> None:
        merged = {
            (
                row["insurance_type"],
                row["institution"],
                row["document_type"],
            ): (
                row["loss_amount_cents"],
                row["document_count"],
            )
            for row in self.report["merge_aggregation"]["groups"]
        }
        baseline = {
            (
                row["insurance_type"],
                row["institution"],
                row["document_type"],
            ): (
                row["loss_amount_cents"],
                row["document_count"],
            )
            for row in self.report["single_stage_aggregation"]["groups"]
        }
        self.assertEqual(merged, baseline)
        self.assertEqual(
            self.report["consistency_check"]["difference_count"], 0
        )

    def test_incremental_append_recomputes_only_affected_partitions(self) -> None:
        append = self.report["incremental_runs"]["append"]
        self.assertLess(append["affected_partition_count"], 8)
        self.assertGreater(append["reused_partition_count"], 0)
        self.assertTrue(append["merge_matches_full_recompute"])
        self.assertTrue(
            append["local_partition_results_match_full_recompute"]
        )
        self.assertTrue(append["recompute_conservation"]["valid"])
        for row in append["affected_scope"]:
            self.assertTrue(row["re_split"])

    def test_incremental_routing_adjustment_matches_full_recompute(self) -> None:
        routing = self.report["incremental_runs"]["routing_adjustment"]
        self.assertEqual(
            routing["partitioning_after"]["function"], "case_range"
        )
        self.assertTrue(routing["merge_matches_full_recompute"])
        self.assertTrue(
            routing["local_partition_results_match_full_recompute"]
        )
        self.assertTrue(routing["recompute_conservation"]["valid"])

    def test_case_range_initial_declaration_also_improves_balance(self) -> None:
        config = copy.deepcopy(self.config)
        config["partitioning"]["function"] = "case_range"
        report = build_report(config, self.manifest)
        self.assertTrue(
            report["balance_comparison"]["ratio_strictly_improved"]
        )
        self.assertLess(
            report["balance_comparison"]["after"][
                "max_record_count_to_mean_ratio"
            ],
            report["balance_comparison"]["before"][
                "max_record_count_to_mean_ratio"
            ],
        )
        self.assertTrue(
            report["balance_comparison"]["tail_latency_reduced"]
        )

    def test_invalid_config_boundaries_have_dispositions(self) -> None:
        config = copy.deepcopy(self.config)
        config["thresholds"] = {
            "min_partition_records": 0,
            "hot_key_threshold": 0,
            "max_records_per_subpartition": 0,
        }
        config["parallel_slots"] = 0
        settings = normalize_config(config)
        fields = {
            item["field"] for item in settings.dispositions
        }
        self.assertIn("thresholds.min_partition_records", fields)
        self.assertIn("thresholds.hot_key_threshold", fields)
        self.assertIn("thresholds.max_records_per_subpartition", fields)
        self.assertIn("parallel_slots", fields)
        self.assertEqual(settings.min_partition_records, 1)
        self.assertEqual(settings.hot_key_threshold, 1)
        self.assertEqual(settings.max_records_per_subpartition, 1)
        self.assertEqual(settings.parallel_slots, 1)

    def test_null_amount_is_missing_required_field(self) -> None:
        raw = copy.deepcopy(self.manifest["records"][0])
        raw["loss_amount_cents"] = None
        records = prepare_records([raw])
        self.assertFalse(records[0].accepted)
        self.assertIn(
            "MISSING_REQUIRED_FIELD:loss_amount", records[0].issues
        )

    def test_missing_partition_key_is_retained_in_fallback_partition(self) -> None:
        raw = copy.deepcopy(self.manifest["records"][0])
        raw["record_id"] = "DOC-BOUNDARY-MISSING-CASE"
        raw.pop("case_no", None)
        records = prepare_records([raw])
        spec = PartitionSpec(
            function="record_key_mod",
            partition_count=4,
            record_key_fields=("case_no", "document_type"),
        )
        assignment = assign_initial_partitions(records, spec)
        self.assertEqual(sum(len(group) for group in assignment.members.values()), 1)
        self.assertEqual(
            assignment.routes[0].fallback_reason, "MISSING_PARTITION_KEY"
        )
        self.assertEqual(
            assignment.routes[0].partition_id, "P03"
        )

    def test_cli_output_is_byte_deterministic(self) -> None:
        outputs: list[str] = []
        for _ in range(2):
            stream = io.StringIO()
            with contextlib.redirect_stdout(stream):
                exit_code = main(
                    [
                        "run",
                        "--config",
                        str(CONFIG_PATH),
                        "--manifest",
                        str(MANIFEST_PATH),
                    ]
                )
            self.assertEqual(exit_code, 0)
            outputs.append(stream.getvalue())
        self.assertEqual(outputs[0], outputs[1])
        parsed = json.loads(outputs[0])
        self.assertEqual(
            outputs[0], dump_json(parsed)
        )


if __name__ == "__main__":
    unittest.main()
