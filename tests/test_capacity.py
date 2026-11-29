"""Standard-library acceptance tests for the deterministic demo."""

from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from campus_capacity.core import allocate_batch_duration
from campus_capacity.generator import generate_samples
from campus_capacity.workflow import (
    compare_results,
    evaluate_data,
    full_recompute_change,
    incremental_evaluate,
    load_json,
)


def _hash(value):
    return hashlib.sha256(
        json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
    ).hexdigest()


class CapacityDemoAcceptanceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp.name)
        cls.data = cls.root / "data"
        generate_samples(cls.data, 20261130)
        cls.ledger = load_json(cls.data / "ledger.json")
        cls.history = load_json(cls.data / "history.json")
        cls.plan = load_json(cls.data / "plan.json")
        cls.costs = load_json(cls.data / "costs.json")
        cls.change = load_json(cls.data / "change_request.json")
        cls.baseline = evaluate_data(
            cls.ledger,
            cls.history,
            cls.plan,
            cls.costs,
            mode="baseline",
        )
        cls.incremental = incremental_evaluate(
            cls.baseline,
            cls.ledger,
            cls.history,
            cls.plan,
            cls.costs,
            cls.change,
        )
        cls.full = full_recompute_change(
            cls.ledger,
            cls.history,
            cls.plan,
            cls.costs,
            cls.change,
        )
        cls.comparison = compare_results(cls.incremental, cls.full)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp.cleanup()

    def test_generator_is_deterministic(self) -> None:
        second = self.root / "second"
        generate_samples(second, 20261130)
        first_manifest = load_json(self.data / "manifest.json")
        second_manifest = load_json(second / "manifest.json")
        self.assertEqual(first_manifest["files"], second_manifest["files"])

    def test_ledger_anomalies_are_structured_and_recoverable(self) -> None:
        codes = self.baseline["input_validation"]["by_code"]
        for code in (
            "SPEC_FIELD_CONFLICT",
            "EXPANSION_LIMIT_FIELD_CONFLICT",
            "EXPANSION_LIMIT_MISSING",
            "DANGLING_PARENT_REFERENCE",
            "PLAN_UNKNOWN_EXPERIMENT_TYPE",
            "PLAN_WEEK_OUT_OF_RANGE",
        ):
            self.assertIn(code, codes)
        inventory = {
            item["resource_id"]: item
            for item in self.baseline["ledger_validation"]["inventory"]
        }
        self.assertEqual(inventory["vol-2"]["spec_capacity"], 850.0)
        self.assertEqual(inventory["vol-2"]["status"], "provisional")
        self.assertEqual(
            inventory["vol-2"]["expansion_conflict_fields"],
            ["storage_gb_per_bin"],
        )
        self.assertEqual(inventory["node-3"]["expansion_capacity"], 0.0)
        self.assertTrue(inventory["node-3"]["expansion_limit_missing"])
        self.assertFalse(inventory["vol-3"]["parent_exists"])
        self.assertGreater(
            self.baseline["plan_validation"]["valid_batch_count"], 0
        )

    def test_history_bucket_and_edge_batch_policy(self) -> None:
        aggregation = self.baseline["history_aggregation"]
        self.assertEqual(aggregation["edge_batch_policy"]["sampling"], "none")
        self.assertEqual(len(aggregation["models"]), 4)
        self.assertTrue(
            all(model["usable"] for model in aggregation["models"])
        )
        self.assertTrue(
            all(
                model["storage_gb"]["r2"] > 0.9
                and model["compute_gpu_hours"]["r2"] > 0.9
                for model in aggregation["models"]
            )
        )
        self.assertEqual(len(aggregation["type_size_band_summary"]), 12)
        self.assertTrue(
            all(
                row["source_batch_count"] > 0
                for row in aggregation["type_size_band_summary"]
            )
        )
        short, overflow = allocate_batch_duration(
            3, "PM", 45, self.ledger
        )
        self.assertEqual(len(short), 1)
        self.assertAlmostEqual(short[0]["share"], 0.25)
        self.assertEqual(overflow, 0.0)
        crossing, overflow = allocate_batch_duration(
            3, "AM", 240, self.ledger
        )
        self.assertEqual(len(crossing), 2)
        self.assertAlmostEqual(crossing[1]["share"], 60 / 180)
        self.assertEqual(overflow, 0.0)

    def test_known_peak_margin_and_bottleneck_order(self) -> None:
        primary = self.baseline["forecast"]["primary_bottleneck"]
        self.assertEqual(
            (primary["week"], primary["slot"], primary["resource_id"]),
            (9, "AM", "node-1"),
        )
        self.assertAlmostEqual(primary["demand"], 339.235934)
        self.assertAlmostEqual(primary["margin"], -119.235934)
        self.assertAlmostEqual(primary["deficit"], 119.235934)
        events = self.baseline["forecast"]["bottleneck_events"]
        self.assertEqual(
            [event["resource_id"] for event in events],
            ["node-1", "node-2", "vol-1", "node-3"],
        )
        summaries = {
            item["resource_id"]: item
            for item in self.baseline["forecast"]["resource_summaries"]
        }
        self.assertEqual(
            summaries["vol-1"]["constraint_verdict"],
            "spec_limit_binding_expansion_can_cover",
        )
        self.assertEqual(
            summaries["node-1"]["constraint_verdict"],
            "expansion_limit_caps_even_full_expansion",
        )
        self.assertEqual(
            summaries["node-3"]["expected_depletion_bin"],
            {"week": 15, "slot": "PM"},
        )

    def test_schemes_are_ranked_and_respect_declared_limits(self) -> None:
        schemes = self.baseline["optimization"]["schemes"]
        self.assertGreater(len(schemes), 0)
        self.assertEqual(
            [scheme["rank"] for scheme in schemes],
            list(range(1, len(schemes) + 1)),
        )
        self.assertEqual(
            [scheme["total_cost"] for scheme in schemes],
            sorted(scheme["total_cost"] for scheme in schemes),
        )
        self.assertEqual(
            schemes[0]["minimality"]["status"],
            "proven_minimum_in_declared_candidate_space",
        )
        plan_batches = {
            batch["plan_id"]: batch for batch in self.plan["batches"]
        }
        resources = {
            item["id"]: item
            for item in self.ledger["resources"]
        }
        max_schedule = self.costs["max_schedule_actions"]
        for scheme in schemes:
            self.assertTrue(scheme["feasible"])
            self.assertAlmostEqual(
                scheme["total_cost"], scheme["cost_breakdown"]["total"]
            )
            schedule_count = sum(
                action["action_type"] != "expansion"
                for action in scheme["actions"]
            )
            self.assertLessEqual(schedule_count, max_schedule)
            known_batches = {
                plan_id: {
                    "week": batch["week"],
                    "slot": batch["slot"],
                    "batch_size": batch["batch_size"],
                }
                for plan_id, batch in plan_batches.items()
            }
            for action in scheme["actions"]:
                if action["action_type"] == "expansion":
                    resource = resources[action["resource_id"]]
                    limit = resource.get("expansion_limit", {}).get(
                        "compute_gpu_hours_per_bin",
                        resource.get("expansion_limit", {}).get(
                            "storage_gb_per_bin", 0
                        ),
                    )
                    self.assertLessEqual(
                        action["capacity_added"], float(limit) + 1e-9
                    )
                    continue
                if action["action_type"] in {
                    "defer_batch",
                    "split_batch",
                }:
                    plan_id = action["plan_id"]
                    root_id = plan_id.split("~", 1)[0]
                    batch = plan_batches[root_id]
                    adjustment = batch.get("adjustment", {})
                    self.assertGreaterEqual(
                        action["to_bin"]["week"], batch["week"]
                    )
                    self.assertLessEqual(
                        action["to_bin"]["week"],
                        batch["week"]
                        + adjustment.get("max_shift_weeks", 0),
                    )
                    current = known_batches[plan_id]
                    if action["to_bin"]["week"] == current["week"]:
                        self.assertNotEqual(
                            action["to_bin"]["slot"], current["slot"]
                        )
                    self.assertIn(
                        action["to_bin"]["slot"],
                        adjustment.get("allowed_slots", [action["to_bin"]["slot"]]),
                    )
                    if action["action_type"] == "split_batch":
                        self.assertLessEqual(
                            len(action["parts"]),
                            adjustment.get("max_split_parts", 1),
                        )
                        known_batches.pop(plan_id, None)
                        for part in action["parts"]:
                            known_batches[part["plan_id"]] = {
                                "week": part["week"],
                                "slot": part["slot"],
                                "batch_size": part["batch_size"],
                            }
                    else:
                        known_batches[plan_id]["week"] = action["to_bin"]["week"]
                        known_batches[plan_id]["slot"] = action["to_bin"]["slot"]

    def test_incremental_reuses_only_unaffected_buckets(self) -> None:
        affected = self.incremental["affected_scope"]
        self.assertEqual(affected["recomputed_bin_count"], 3)
        self.assertEqual(affected["reused_bin_count"], 45)
        self.assertEqual(
            affected["affected_bin_keys"],
            [(9, "AM"), (10, "PM"), (14, "PM")],
        )
        baseline_bins = {
            (item["week"], item["slot"]): item
            for item in self.baseline["forecast"]["bins"]
        }
        incremental_bins = {
            (item["week"], item["slot"]): item
            for item in self.incremental["forecast"]["bins"]
        }
        affected_keys = {
            (item[0], item[1]) for item in affected["affected_bin_keys"]
        }
        for key, baseline_value in baseline_bins.items():
            if key in affected_keys:
                continue
            self.assertEqual(_hash(baseline_value), _hash(incremental_bins[key]))
        self.assertNotEqual(
            _hash(baseline_bins[(9, "AM")]),
            _hash(incremental_bins[(9, "AM")]),
        )

    def test_full_recompute_comparison_is_complete_and_identical(self) -> None:
        comparison = self.comparison
        self.assertTrue(comparison["identical"])
        self.assertEqual(comparison["differences"], [])
        self.assertTrue(comparison["coverage"]["comparison_is_complete"])
        self.assertFalse(comparison["coverage"]["sampling_used"])
        self.assertFalse(comparison["coverage"]["deferred_comparison_used"])
        self.assertEqual(comparison["coverage"]["bucket_count"], 48)
        self.assertEqual(comparison["coverage"]["resource_cell_count"], 384)
        self.assertEqual(comparison["coverage"]["scheme_count"], 8)
        self.assertEqual(
            self.incremental["run_metadata"]["mode"], "incremental"
        )
        self.assertTrue(
            self.full["run_metadata"]["independent_full_recompute"]
        )


if __name__ == "__main__":
    unittest.main()
