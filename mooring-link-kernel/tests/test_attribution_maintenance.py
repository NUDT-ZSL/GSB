from __future__ import annotations

import sys
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS_DIR))

from _support import workspace  # noqa: E402
from mooring_kernel.attribution import _decide_attribution  # noqa: E402


class AttributionMaintenanceTests(unittest.TestCase):
    def test_three_truth_classes_and_repeat_uplink_intervals(self):
        with workspace() as (root, config, truth, result):
            intervals = result["intervals"]
            self.assertEqual(len(intervals), 4)

            by_scenario = {}
            for scenario in truth["scenarios"]:
                matches = [
                    interval
                    for interval in intervals
                    if interval["link_id"] == scenario["link_id"]
                    and interval["start_cycle_index"] <= int(scenario["end_cycle"])
                    and interval["end_cycle_index"] >= int(scenario["start_cycle"])
                ]
                self.assertTrue(matches, msg=scenario["scenario_id"])
                by_scenario[scenario["scenario_id"]] = matches[0]
                self.assertEqual(
                    matches[0]["attribution_type"],
                    scenario["expected_attribution"],
                    msg=scenario["scenario_id"],
                )
                self.assertEqual(matches[0]["confidence"], "high")

            early_uplink = by_scenario["A07-UPLINK-EARLY"]
            repeat_uplink = by_scenario["A07-UPLINK-REPEAT"]
            downlink = by_scenario["B12-DOWNLINK-MID"]
            common = by_scenario["C03-BIDIRECTIONAL-LATE"]

            self.assertEqual(early_uplink["degradation_direction"], "uplink")
            self.assertEqual(repeat_uplink["degradation_direction"], "uplink")
            self.assertEqual(downlink["degradation_direction"], "downlink")
            self.assertEqual(common["degradation_direction"], "both")

            for interval in intervals:
                evidence = interval["evidence"]
                self.assertIsNotNone(evidence["uplink"]["pooled_metrics"])
                self.assertIsNotNone(evidence["downlink"]["pooled_metrics"])
                self.assertIn("mean_latency_ms", evidence["uplink"]["pooled_metrics"])
                self.assertIn("loss_rate", evidence["downlink"]["pooled_metrics"])
                self.assertIn("mean_jitter_ms", evidence["uplink"]["pooled_metrics"])
                self.assertGreaterEqual(evidence["direction_scores"]["margin"], 0.0)
                self.assertTrue(interval["attribution_basis"])
                self.assertEqual(
                    interval["attribution_rule_snapshot"]["single_direction_min_score"],
                    config["attribution_rules"]["single_direction_min_score"],
                )

            self.assertAlmostEqual(
                common["evidence"]["direction_scores"]["uplink"],
                common["evidence"]["direction_scores"]["downlink"],
                delta=5.0,
            )
            self.assertGreater(
                early_uplink["evidence"]["direction_scores"]["uplink"],
                early_uplink["evidence"]["direction_scores"]["downlink"] + 40,
            )
            self.assertGreater(
                downlink["evidence"]["direction_scores"]["downlink"],
                downlink["evidence"]["direction_scores"]["uplink"] + 40,
            )

    def test_same_link_intervals_merge_into_one_ranked_action(self):
        with workspace() as (root, config, truth, result):
            decisions = result["maintenance"]
            actions = decisions["actions"]
            self.assertEqual([action["link_id"] for action in actions], ["MOOR-A07", "MOOR-C03", "MOOR-B12"])
            self.assertEqual(
                [action["action_id"] for action in actions],
                ["MA-MOOR-A07", "MA-MOOR-C03", "MA-MOOR-B12"],
            )
            self.assertEqual([action["rank"] for action in actions], [1, 2, 3])
            self.assertEqual(
                [action["priority"] for action in actions],
                ["P1-立即处置", "P1-立即处置", "P2-当日检修"],
            )
            self.assertGreater(actions[0]["priority_score"], actions[1]["priority_score"])
            self.assertGreater(actions[1]["priority_score"], actions[2]["priority_score"])

            a07 = actions[0]
            a07_intervals = [
                interval["interval_id"]
                for interval in result["intervals"]
                if interval["link_id"] == "MOOR-A07"
            ]
            self.assertEqual(len(a07_intervals), 2)
            self.assertEqual(a07["merged_interval_ids"], a07_intervals)
            self.assertEqual(len(a07["action_items"]), 1)
            self.assertEqual(a07["action_items"][0]["task_key"], "uplink_bottleneck")
            self.assertEqual(
                set(a07["action_items"][0]["merged_interval_ids"]), set(a07_intervals)
            )

            c03 = next(action for action in actions if action["link_id"] == "MOOR-C03")
            self.assertEqual(c03["action_items"][0]["task_key"], "bidirectional_common_cause")

            for action in actions:
                basis = action["ranking_basis"]
                self.assertEqual(
                    set(basis["factor_values"]),
                    {"severity", "duration", "recurrence", "direction_asymmetry"},
                )
                self.assertIn("total_duration_cycles", basis["raw_evidence"])
                self.assertIn("max_direction_score_margin", basis["raw_evidence"])
                self.assertIn("max_same_link_segment_occurrence_count", basis["raw_evidence"])
                self.assertIn("score_gap_to_next", action["ranking_comparison"])
                self.assertTrue(action["verification_steps"])

    def test_attribution_is_conservative_when_evidence_insufficient(self):
        rules = {
            "minimum_window_count": 2,
            "minimum_partition_count": 2,
            "single_direction_min_score": 52.0,
            "common_direction_min_score": 42.0,
            "score_margin": 18.0,
            "confidence_high_score": 65.0,
            "confidence_common_min_score": 60.0,
            "confidence_high_margin": 25.0,
            "weights": {"abnormal_ratio": 0.45, "severity": 0.30, "pressure": 0.25},
        }
        undetermined_type, confidence, _ = _decide_attribution(
            {"bottleneck_score": 12.0}, {"bottleneck_score": 8.0}, 3, 3, rules
        )
        self.assertEqual(undetermined_type, "undetermined")
        self.assertEqual(confidence, "low")

        uplink_type, confidence, _ = _decide_attribution(
            {"bottleneck_score": 82.0}, {"bottleneck_score": 10.0}, 4, 8, rules
        )
        self.assertEqual(uplink_type, "uplink_bottleneck")
        self.assertEqual(confidence, "high")

        common_type, confidence, _ = _decide_attribution(
            {"bottleneck_score": 68.0}, {"bottleneck_score": 66.0}, 5, 10, rules
        )
        self.assertEqual(common_type, "bidirectional_common_cause")
        self.assertEqual(confidence, "high")


if __name__ == "__main__":
    unittest.main()
