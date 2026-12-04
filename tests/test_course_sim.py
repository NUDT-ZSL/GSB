"""Acceptance-ish unit tests for the deterministic course simulator."""

from __future__ import annotations

import copy
import json
import unittest

from course_sim import (
    SchemaError,
    generate_project,
    incremental_recheck,
    query_diagnostic,
    simulate_project,
    validate_project,
)
from course_sim.engine import compare_embedded_truth, replay_verification


class CourseSimulationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.project = generate_project()
        cls.result = simulate_project(cls.project)

    def test_generator_is_deterministic_for_fixed_seed(self) -> None:
        first = generate_project(12345)
        second = generate_project(12345)
        self.assertEqual(
            json.dumps(first, ensure_ascii=False, sort_keys=True),
            json.dumps(second, ensure_ascii=False, sort_keys=True),
        )
        self.assertNotEqual(generate_project(1)["units"], generate_project(2)["units"])

    def test_embedded_truth_matches_all_evidence(self) -> None:
        check = compare_embedded_truth(self.project, self.result)
        self.assertTrue(check["ok"], check["mismatches"])
        self.assertGreater(check["checked"], len(self.result["snapshots"]))

    def test_schema_rejects_unknown_attribute_with_path(self) -> None:
        project = copy.deepcopy(self.project)
        project["effects"][0]["attribute"] = "不存在的属性"
        with self.assertRaises(SchemaError) as context:
            validate_project(project)
        self.assertEqual(context.exception.code, "E_SCHEMA")
        self.assertIn("effects[0].attribute", context.exception.paths)

    def test_schema_rejects_non_positive_duration_with_path(self) -> None:
        project = copy.deepcopy(self.project)
        project["effects"][1]["duration"] = 0
        with self.assertRaises(SchemaError) as context:
            validate_project(project)
        self.assertEqual(context.exception.code, "E_SCHEMA")
        self.assertIn("effects[1].duration", context.exception.paths)

    def test_schema_rejects_non_positive_stack_limit_with_path(self) -> None:
        project = copy.deepcopy(self.project)
        project["effects"][2]["stack_limit"] = 0
        with self.assertRaises(SchemaError) as context:
            validate_project(project)
        self.assertEqual(context.exception.code, "E_SCHEMA")
        self.assertIn("effects[2].stack_limit", context.exception.paths)

    def test_every_snapshot_equals_base_plus_layer_sum(self) -> None:
        for snapshot in self.result["snapshots"]:
            self.assertTrue(snapshot["consistency"]["equals_value"])
            self.assertEqual(
                snapshot["value"],
                snapshot["base_value"]
                + sum(layer["increment"] for layer in snapshot["layers"]),
            )
            self.assertEqual(
                snapshot["layer_count"],
                len(snapshot["layers"]),
            )

    def _renewal(self, event_id: str) -> dict:
        return next(
            item
            for item in self.result["renewal_comparisons"]
            if item["event_id"] == event_id
        )

    def test_refresh_replaces_remaining_without_adding_layer(self) -> None:
        comparison = self._renewal("E-CAST-006")
        self.assertEqual(comparison["renewal_rule"], "refresh")
        self.assertEqual(comparison["action"], "refresh_replaced_duration")
        self.assertEqual(comparison["layer_count_before"], 1)
        self.assertEqual(comparison["layer_count_after"], 1)
        self.assertEqual(comparison["before"][0]["remaining"], 1)
        self.assertEqual(comparison["after"][0]["remaining"], 3)

    def test_independent_appends_then_blocks_at_limit(self) -> None:
        append = self._renewal("E-CAST-004")
        self.assertEqual(append["renewal_rule"], "independent")
        self.assertEqual(append["action"], "independent_stack_appended")
        self.assertEqual(append["layer_count_before"], 1)
        self.assertEqual(append["layer_count_after"], 2)
        self.assertEqual(len(append["after"]), 2)

        blocked = self._renewal("E-INSERT-CAST-002")
        self.assertEqual(blocked["action"], "independent_stack_limit_reached")
        self.assertFalse(blocked["renewal_applied"])
        self.assertEqual(blocked["layer_count_before"], 2)
        self.assertEqual(blocked["layer_count_after"], 2)

    def test_extend_adds_duration_to_existing_remaining(self) -> None:
        comparison = self._renewal("E-CAST-005")
        self.assertEqual(comparison["renewal_rule"], "extend")
        self.assertEqual(comparison["action"], "extend_added_duration")
        self.assertEqual(comparison["layer_count_before"], 1)
        self.assertEqual(comparison["layer_count_after"], 1)
        self.assertEqual(comparison["before"][0]["remaining"], 1)
        self.assertEqual(comparison["after"][0]["remaining"], 3)

    def test_rule_modification_lowers_limit_and_creates_overlimit_evidence(self) -> None:
        modification = next(
            item
            for item in self.result["rule_modifications"]
            if item["event_id"] == "E-MOD-001"
        )
        self.assertEqual(modification["turn"], 2)
        self.assertEqual(
            {change["field"] for change in modification["changes"]},
            {"duration", "stack_limit"},
        )
        diagnostic = next(
            item
            for item in self.result["overlimit_diagnostics"]
            if item["turn"] == 2 and item["attribute"] == "机动"
        )
        self.assertEqual(diagnostic["limit"], 2)
        self.assertEqual(diagnostic["layer_count"], 3)
        self.assertEqual(diagnostic["over_limit_count"], 1)
        self.assertEqual(
            diagnostic["reason"], "stack_limit_lowered_below_active_layers"
        )

    def test_snapshot_marks_rule_change_and_renewal(self) -> None:
        snapshot = next(
            item
            for item in self.result["snapshots"]
            if item["turn"] == 2
            and item["unit_id"] == "U-01"
            and item["attribute"] == "机动"
        )
        self.assertTrue(snapshot["flags"]["rule_modified_this_turn"])
        self.assertTrue(snapshot["flags"]["renewal_applied_this_turn"])
        self.assertTrue(snapshot["over_limit"])
        self.assertEqual(snapshot["over_limit_count"], 1)

    def test_expiry_records_value_before_removed_contribution_and_after(self) -> None:
        event = next(
            item
            for item in self.result["expiry_events"]
            if item["turn"] == 4 and item["attribute"] == "机动"
        )
        self.assertEqual(event["remaining_after"], 0)
        self.assertEqual(
            event["value_before_removal"] - event["removed_contribution"],
            event["value_after_removal"],
        )
        self.assertIn("E-CAST-010", event["same_turn_cast_events"])
        self.assertGreater(
            event["value_after_turn_events"],
            event["value_after_removal"],
        )
        self.assertEqual(
            event["delta_from_removal"] + event["delta_from_same_turn_additions"],
            event["delta_from_previous_turn"],
        )

    def test_effect_and_attribute_timelines_cover_every_turn(self) -> None:
        turn_count = len(self.project["turns"])
        self.assertEqual(
            len(self.result["attribute_timeline"]),
            turn_count * len(self.project["units"]) * 4,
        )
        for unit in self.project["units"]:
            for effect in self.project["effects"]:
                if effect["target_unit"] != unit["unit_id"]:
                    continue
                rows = [
                    item
                    for item in self.result["effect_timeline"]
                    if item["unit_id"] == unit["unit_id"]
                    and item["effect_id"] == effect["effect_id"]
                ]
                self.assertEqual(len(rows), turn_count)

    def test_incremental_recompute_matches_full_recompute(self) -> None:
        report = incremental_recheck(self.project)
        self.assertTrue(report["consistent"])
        self.assertEqual(report["affected_unit"], "U-01")
        self.assertEqual(report["affected_turns"], [2, 11])
        self.assertEqual(report["first_mismatch"], None)
        self.assertGreater(report["checked_snapshots"], 0)

    def test_replay_is_deterministic(self) -> None:
        report = replay_verification(self.project)
        self.assertTrue(report["ok"])
        self.assertEqual(report["first_digest"], report["second_digest"])

    def test_query_exposes_layer_source_and_renewal_history(self) -> None:
        query = query_diagnostic(self.result, "U-01", "机动", 2)
        self.assertEqual(query["snapshot"]["layer_count"], 3)
        self.assertEqual(query["snapshot"]["over_limit_count"], 1)
        self.assertEqual(query["source_index"][0]["source_id"], "SRC-ENGINE-BOOST")
        self.assertTrue(query["renewal_evidence_this_turn"])
        layer = query["active_layers"][0]
        self.assertEqual(layer["source_id"], "SRC-ENGINE-BOOST")
        self.assertEqual(layer["renewal_rule"], "independent")
        self.assertGreaterEqual(len(layer["renewal_basis"]["history"]), 1)


if __name__ == "__main__":
    unittest.main()
