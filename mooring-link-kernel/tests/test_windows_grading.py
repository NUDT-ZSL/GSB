from __future__ import annotations

import sys
import unittest
from statistics import fmean
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS_DIR))

from _support import workspace  # noqa: E402
from mooring_kernel.metrics import GRADE_RANK  # noqa: E402
from mooring_kernel.timeutils import cycle_logical_time  # noqa: E402


class WindowGradingTests(unittest.TestCase):
    def test_window_metrics_boundaries_and_deterministic_count(self):
        with workspace() as (root, config, truth, result):
            windows = result["windows"]
            self.assertEqual(len(windows), 69)
            self.assertEqual(len({window["window_id"] for window in windows}), 69)
            self.assertEqual(
                sum(1 for window in windows if window["link_id"] == "MOOR-A07"), 23
            )

            by_id = {window["window_id"]: window for window in windows}
            window = by_id["W-A07-003"]
            self.assertEqual(
                (window["start_cycle_index"], window["end_cycle_index"]), (11, 20)
            )
            self.assertEqual(
                window["start_logical_time"],
                cycle_logical_time(
                    config["generator"]["start_time"], 11, config["generator"]["cycle_period_seconds"]
                ),
            )
            self.assertEqual(len(window["partitions"]), 1)

            cycles = {
                (cycle["link_id"], cycle["cycle_index"]): cycle
                for cycle in result["alignment"]["cycles"]
            }
            uplink_samples = [cycles[("MOOR-A07", cycle_index)]["uplink"] for cycle_index in range(11, 21)]
            expected_latency = round(fmean(float(sample["latency_ms"]) for sample in uplink_samples), 3)
            expected_jitter = round(fmean(float(sample["jitter_ms"]) for sample in uplink_samples), 3)
            expected_loss = round(
                sum(int(sample["lost_packets"]) for sample in uplink_samples)
                / sum(int(sample["packet_count"]) for sample in uplink_samples),
                4,
            )
            metrics = window["window_metrics"]["uplink"]
            self.assertEqual(metrics["mean_latency_ms"], expected_latency)
            self.assertEqual(metrics["mean_jitter_ms"], expected_jitter)
            self.assertEqual(metrics["loss_rate"], expected_loss)
            self.assertGreater(metrics["mean_latency_ms"], 150.0)

    def test_cross_segment_and_config_change_partitioning(self):
        with workspace() as (root, config, truth, result):
            by_id = {window["window_id"]: window for window in result["windows"]}
            event_window = by_id["W-A07-002"]
            self.assertTrue(event_window["cross_segment_window"])
            self.assertFalse(event_window["cross_config_change"])
            self.assertEqual(
                [boundary["cycle_index"] for boundary in event_window["boundaries"]["split_boundaries"]],
                [8, 10],
            )
            self.assertEqual(len(event_window["partitions"]), 3)
            self.assertIn("operational_segment_boundary", event_window["cross_boundary_types"])

            config_window = by_id["W-A07-011"]
            self.assertTrue(config_window["cross_config_change"])
            self.assertTrue(config_window["cross_segment_window"])
            self.assertEqual(
                {partition["config_version"] for partition in config_window["partitions"]},
                {"THR-V1-BASE", "THR-V2-OPERATION"},
            )
            split_cycles = [item["cycle_index"] for item in config_window["boundaries"]["split_boundaries"]]
            self.assertIn(56, split_cycles)
            self.assertIn(58, split_cycles)
            self.assertIn("阈值配置", config_window["partition_method"])
            self.assertIn("作业段", config_window["partition_method"])

            for window in result["windows"]:
                expected_grade = max(
                    (partition["grade"] for partition in window["partitions"]),
                    key=lambda grade: GRADE_RANK[grade],
                )
                self.assertEqual(window["grade"], expected_grade)
                for partition in window["partitions"]:
                    self.assertIn(partition["grade"], {"normal", "degraded", "interrupted"})
                    self.assertIsNotNone(partition["segment"])
                    self.assertIn("thresholds", partition["uplink_evaluation"] if partition["uplink_evaluation"] else {"thresholds": None})

    def test_truth_scenarios_match_window_grades_and_directions(self):
        with workspace() as (root, config, truth, result):
            windows = result["windows"]
            by_id = {window["window_id"]: window for window in windows}

            expected_windows = {
                "A07-UPLINK-EARLY": [("W-A07-003", "uplink"), ("W-A07-004", "uplink"), ("W-A07-005", "uplink")],
                "B12-DOWNLINK-MID": [("W-B12-009", "downlink"), ("W-B12-010", "downlink")],
                "C03-BIDIRECTIONAL-LATE": [("W-C03-015", "both"), ("W-C03-016", "both")],
                "A07-UPLINK-REPEAT": [("W-A07-020", "uplink")],
            }
            scenario_by_id = {scenario["scenario_id"]: scenario for scenario in truth["scenarios"]}
            self.assertEqual(
                set(expected_windows),
                {scenario["scenario_id"] for scenario in truth["scenarios"]},
            )
            for scenario_id, window_expectations in expected_windows.items():
                scenario = scenario_by_id[scenario_id]
                self.assertEqual(scenario["expected_attribution"], self._expected_attribution(scenario_id))
                for window_id, direction in window_expectations:
                    window = by_id[window_id]
                    self.assertEqual(window["link_id"], scenario["link_id"])
                    self.assertIn(window["grade"], {"degraded", "interrupted"})
                    self.assertEqual(window["degradation_direction"], direction, msg=window_id)
                    evidence = window["grading_evidence"][0]
                    self.assertTrue(evidence["segment"]["segment_id"])
                    evaluation = evidence["uplink_evaluation"] if direction in ("uplink", "both") else evidence["downlink_evaluation"]
                    self.assertIn("effective_thresholds", evaluation)
                    self.assertIn("metric_evaluations", evaluation)

            core_common = by_id["W-C03-015"]
            self.assertEqual(core_common["grade"], "interrupted")
            self.assertEqual(core_common["degradation_direction"], "both")
            self.assertEqual(len(core_common["grading_evidence"]), 2)

    def test_all_window_and_partition_metrics_are_recomputable(self):
        with workspace() as (root, config, truth, result):
            cycles = {
                (cycle["link_id"], cycle["cycle_index"]): cycle
                for cycle in result["alignment"]["cycles"]
            }

            def recompute(direction: str, cycle_records: list[dict]) -> dict:
                samples = [
                    cycle[direction]
                    for cycle in cycle_records
                    if cycle and cycle.get("included_in_window_stats") and cycle.get(direction)
                ]
                self.assertTrue(samples)
                packets = sum(int(sample["packet_count"]) for sample in samples)
                lost = sum(int(sample["lost_packets"]) for sample in samples)
                return {
                    "mean_latency_ms": round(fmean(float(sample["latency_ms"]) for sample in samples), 3),
                    "mean_jitter_ms": round(fmean(float(sample["jitter_ms"]) for sample in samples), 3),
                    "loss_rate": round(lost / packets, 4),
                }

            for window in result["windows"]:
                link_id = window["link_id"]
                window_cycles = [
                    cycles.get((link_id, cycle_index))
                    for cycle_index in range(window["start_cycle_index"], window["end_cycle_index"] + 1)
                ]
                for direction in ("uplink", "downlink"):
                    expected = recompute(direction, window_cycles)
                    actual = window["window_metrics"][direction]
                    self.assertEqual(actual["mean_latency_ms"], expected["mean_latency_ms"], window["window_id"])
                    self.assertEqual(actual["mean_jitter_ms"], expected["mean_jitter_ms"], window["window_id"])
                    self.assertEqual(actual["loss_rate"], expected["loss_rate"], window["window_id"])

                for partition in window["partitions"]:
                    partition_cycles = [
                        cycles.get((link_id, cycle_index))
                        for cycle_index in range(
                            partition["start_cycle_index"], partition["end_cycle_index"] + 1
                        )
                    ]
                    for direction in ("uplink", "downlink"):
                        actual = partition["metrics"][direction]
                        if actual is None:
                            self.assertEqual(partition["start_cycle_index"], partition["end_cycle_index"])
                            self.assertTrue(
                                all(
                                    cycle is None or not cycle.get("included_in_window_stats")
                                    for cycle in partition_cycles
                                )
                            )
                            continue
                        expected = recompute(direction, partition_cycles)
                        self.assertEqual(actual["mean_latency_ms"], expected["mean_latency_ms"])
                        self.assertEqual(actual["mean_jitter_ms"], expected["mean_jitter_ms"])
                        self.assertEqual(actual["loss_rate"], expected["loss_rate"])

            handoff = root / "output" / "handoff_report.md"
            self.assertTrue(handoff.is_file())
            report_text = handoff.read_text(encoding="utf-8")
            self.assertIn("维护决策与优先级", report_text)
            self.assertIn("MA-MOOR-A07", report_text)

    @staticmethod
    def _expected_attribution(scenario_id: str) -> str:
        return {
            "A07-UPLINK-EARLY": "uplink_bottleneck",
            "B12-DOWNLINK-MID": "downlink_bottleneck",
            "C03-BIDIRECTIONAL-LATE": "bidirectional_common_cause",
            "A07-UPLINK-REPEAT": "uplink_bottleneck",
        }[scenario_id]


if __name__ == "__main__":
    unittest.main()
