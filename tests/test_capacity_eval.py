from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path

import numpy as np

import capacity_eval as capacity


ROOT = Path(__file__).resolve().parents[1]


def load_config() -> dict:
    return json.loads((ROOT / "config.json").read_text(encoding="utf-8"))


class AlignmentTests(unittest.TestCase):
    def test_later_arrival_overwrites_and_gap_is_reported(self) -> None:
        config = load_config()
        config["sampling"]["timeline_end_seconds"] = 90
        config["sampling"]["holdout_start_seconds"] = 60
        config["generator"]["terminals"] = [
            {
                "id": "T-A",
                "sample_seconds": 30,
                "jitter_seconds": 0,
                "offline_windows": [],
            }
        ]
        config["resources"] = [copy.deepcopy(config["resources"][0])]
        measurements = []
        for arrival_seq, sample_time, utilization in [
            (1, 30.0, 0.31),
            (2, 30.0, 0.47),
            (3, 0.0, 0.22),
        ]:
            measurements.append(
                {
                    "terminal_id": "T-A",
                    "resource_id": "gpu_inference",
                    "sample_time_seconds": sample_time,
                    "arrival_seq": arrival_seq,
                    "delivery_time_seconds": float(arrival_seq),
                    "delivery_reason": "normal",
                    "duplicate_of_sample_time": (
                        sample_time if arrival_seq == 2 else None
                    ),
                    "online_users": 100,
                    "throughput_rps": 100.0 + utilization * 100.0,
                    "utilization": utilization,
                    "p95_latency_ms": 30.0,
                    "cpu_pct": utilization * 100.0,
                    "vram_pct": utilization * 80.0,
                    "queue_depth": 1.0,
                }
            )
        dataset = {"measurements": measurements}
        aligned = capacity.align_measurements(config, dataset)
        self.assertEqual(len(aligned["aligned_samples"]), 2)
        self.assertEqual(aligned["audit"]["overwritten_rows"], 1)
        at_thirty = next(
            row
            for row in aligned["aligned_samples"]
            if row["aligned_time_seconds"] == 30.0
        )
        self.assertAlmostEqual(at_thirty["utilization"], 0.47)
        self.assertEqual(at_thirty["overwrite_count"], 1)
        self.assertEqual(len(aligned["gaps"]), 1)
        self.assertEqual(aligned["gaps"][0]["start_time_seconds"], 60.0)
        self.assertEqual(aligned["gaps"][0]["missing_samples"], 1)
        self.assertGreaterEqual(aligned["audit"]["late_arrival_rows"], 1)

    def test_common_field_aliases_are_normalized(self) -> None:
        config = load_config()
        config["sampling"]["timeline_end_seconds"] = 30
        config["generator"]["terminals"] = [
            {"id": "T-A", "sample_seconds": 30, "offline_windows": []}
        ]
        config["resources"] = [copy.deepcopy(config["resources"][0])]
        dataset = {
            "measurements": [
                {
                    "device_id": "T-A",
                    "resource": "GPU 推理",
                    "timestamp_seconds": 1.0,
                    "online_trainers": 88,
                    "request_rate_rps": 123.0,
                    "utilization": 0.42,
                    "latency_p95_ms": 31.0,
                }
            ]
        }
        aligned = capacity.align_measurements(config, dataset)
        row = aligned["aligned_samples"][0]
        self.assertEqual(row["resource_id"], "gpu_inference")
        self.assertEqual(row["arrival_seq"], 1)
        self.assertEqual(row["throughput_rps"], 123.0)
        self.assertEqual(row["p95_latency_ms"], 31.0)


class BucketTests(unittest.TestCase):
    def test_low_count_bucket_is_rejected_but_preserved(self) -> None:
        config = load_config()
        resource = copy.deepcopy(config["resources"][0])
        resource["bucket"]["min_samples"] = 5
        rows = [
            {
                "terminal_id": "T",
                "resource_id": resource["id"],
                "grid_index": index,
                "utilization": 0.32 + index * 0.001,
                "throughput_rps": 100.0 + index,
                "p95_latency_ms": 20.0 + index,
                "online_users": 100,
            }
            for index in range(3)
        ]
        points, meta = capacity.bucket_samples(rows, resource, period="fit")
        bucket = next(point for point in points if point["raw_sample_count"] > 0)
        self.assertTrue(bucket["rejected"])
        self.assertEqual(bucket["raw_sample_count"], 3)
        self.assertIn("低于最小样本数", bucket["rejection_reason"])
        self.assertFalse(bucket["fit_included"])
        self.assertEqual(meta[0]["rejected_bucket_count"], len(points))


class FittingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = load_config()
        self.fit_spec = self.config["fitting"]

    def test_saturation_fit_recovers_knee_and_asymptote(self) -> None:
        utilization = np.arange(0.15, 0.96, 0.1)
        points = []
        for index, value in enumerate(utilization):
            throughput = capacity._saturation_prediction(
                value,
                knee=0.70,
                linear_slope=450.0,
                linear_intercept=0.0,
                asymptote=500.0,
                exponential_rate=9.0,
            )
            points.append(
                {
                    "resource_id": "synthetic",
                    "bucket_index": index,
                    "utilization_center": float(value),
                    "throughput_median_rps": float(throughput),
                    "fit_included": True,
                    "fit_weight": 20.0,
                }
            )
        fit = capacity.fit_saturation_curve(points, self.fit_spec)
        self.assertEqual(fit["status"], "ok")
        self.assertLess(abs(fit["knee_utilization"] - 0.70), 0.02)
        self.assertLess(
            abs(fit["asymptote_throughput_rps"] - 500.0) / 500.0, 0.02
        )
        self.assertTrue(fit["continuity"]["continuous"])
        self.assertLess(fit["residuals"]["mape_percent"], 1.0)

    def test_latency_fit_finds_slope_change(self) -> None:
        utilization = np.arange(0.15, 0.96, 0.1)
        points = []
        for index, value in enumerate(utilization):
            latency = (
                20.0
                + 15.0 * value
                + 600.0 * max(0.0, value - 0.75)
            )
            points.append(
                {
                    "resource_id": "synthetic",
                    "bucket_index": index,
                    "utilization_center": float(value),
                    "p95_latency_ms": float(latency),
                    "fit_included": True,
                    "fit_weight": 20.0,
                }
            )
        fit = capacity.fit_latency_curve(points, self.fit_spec)
        self.assertEqual(fit["status"], "ok")
        self.assertTrue(fit["detected"])
        self.assertLess(abs(fit["backpressure_utilization"] - 0.75), 0.03)
        self.assertGreater(
            fit["slope_after_ms_per_utilization"],
            fit["slope_before_ms_per_utilization"],
        )

    def test_safe_watermark_uses_conservative_minimum(self) -> None:
        result = capacity.estimate_safe_watermark(
            {"knee_utilization": 0.82},
            {"backpressure_utilization": 0.71},
            {"rule": "min"},
        )
        self.assertAlmostEqual(result["safe_watermark_utilization"], 0.71)
        self.assertIn("min", result["decision_basis"])


class CapacityTests(unittest.TestCase):
    def test_half_headroom_triggers_no_expansion(self) -> None:
        config = load_config()
        resource = copy.deepcopy(config["resources"][0])
        rows = [
            {
                "utilization": 0.25,
                "online_users": 100,
            }
        ]
        result = capacity.build_capacity_recommendation(
            resource=resource,
            config=config,
            all_resource_rows=rows,
            safe_watermark={"safe_watermark_utilization": 0.80},
            low_confidence=False,
            gap_details={"gap_fraction": 0.0, "intervals": []},
        )
        self.assertEqual(result["status"], "no_expansion")
        self.assertTrue(result["guarantee_met"])
        self.assertEqual(result["recommended_tier_id"], "C0")
        self.assertEqual(result["remaining_online_trainers"], 220)

    def test_low_confidence_withholds_tier(self) -> None:
        config = load_config()
        resource = copy.deepcopy(config["resources"][0])
        result = capacity.build_capacity_recommendation(
            resource=resource,
            config=config,
            all_resource_rows=[{"utilization": 0.95, "online_users": 260}],
            safe_watermark={"safe_watermark_utilization": 0.72},
            low_confidence=True,
            gap_details={
                "gap_fraction": 0.09,
                "intervals": [
                    {
                        "start_time_seconds": 100.0,
                        "end_time_seconds": 190.0,
                        "end_exclusive_time_seconds": 200.0,
                        "missing_samples": 4,
                    }
                ],
            },
        )
        self.assertEqual(result["status"], "withheld_low_confidence")
        self.assertIsNone(result["recommended_tier"])
        self.assertIn("[100, 200)s", result["rationale"])

    def test_holdout_bias_is_marked_as_model_mismatch(self) -> None:
        config = load_config()
        resource = copy.deepcopy(config["resources"][0])
        resource["bucket"]["min_utilization"] = 0.1
        resource["bucket"]["max_utilization"] = 0.9
        resource["bucket"]["width"] = 0.2
        resource["validation"] = {
            "min_samples_per_bucket": 2,
            "throughput_relative_tolerance": 0.08,
            "latency_relative_tolerance": 0.18,
            "mismatch_mode": "mape",
        }
        holdout_rows = []
        for index, utilization in enumerate([0.35, 0.55, 0.75]):
            for repeat in range(3):
                holdout_rows.append(
                    {
                        "utilization": utilization,
                        "throughput_rps": 900.0 + index,
                        "p95_latency_ms": 500.0 + index,
                        "online_users": 200,
                        "grid_index": index * 3 + repeat,
                    }
                )
        result = capacity.validate_holdout(
            resource=resource,
            holdout_rows=holdout_rows,
            throughput_fit={
                "status": "ok",
                "knee_utilization": 0.7,
                "linear_slope_rps_per_utilization": 200.0,
                "linear_intercept_rps": 0.0,
                "asymptote_throughput_rps": 160.0,
                "exponential_rate": 5.0,
            },
            latency_fit={
                "status": "ok",
                "backpressure_utilization": 0.7,
                "intercept_ms": 10.0,
                "slope_before_ms_per_utilization": 10.0,
                "slope_increase_ms_per_utilization": 100.0,
            },
            validation_spec=resource["validation"],
        )
        self.assertTrue(result["model_mismatch"])
        self.assertIn("throughput", result["mismatched_metrics"])
        self.assertIn("latency", result["mismatched_metrics"])
        self.assertGreaterEqual(len(result["residuals"]), 2)


class EndToEndTests(unittest.TestCase):
    def test_generator_is_deterministic_and_has_backfill(self) -> None:
        config = load_config()
        first = capacity.generate_dataset(config)
        second = capacity.generate_dataset(config)
        self.assertEqual(first["measurements"], second["measurements"])
        reasons = {row["delivery_reason"] for row in first["measurements"]}
        self.assertIn("outage_backfill", reasons)
        self.assertIn("duplicate_arrival", reasons)
        terminal_rows_first = [
            row
            for row in first["measurements"]
            if row["terminal_id"] == "T-02"
        ]
        terminal_rows_second = [
            row
            for row in second["measurements"]
            if row["terminal_id"] == "T-02"
        ]
        self.assertEqual(terminal_rows_first, terminal_rows_second)

    def test_default_end_to_end_flags(self) -> None:
        config = load_config()
        dataset = capacity.generate_dataset(config)
        aligned = capacity.align_measurements(config, dataset)
        self.assertGreater(aligned["audit"]["overwritten_rows"], 0)
        self.assertGreater(aligned["audit"]["late_arrival_rows"], 0)
        self.assertGreater(len(aligned["gaps"]), 0)

        import tempfile

        with tempfile.TemporaryDirectory() as directory:
            report = capacity.analyze_dataset(
                config,
                dataset,
                Path(directory),
                ROOT / "config.json",
            )
            self.assertEqual(
                report["summary"]["first_saturated_resource"], "gpu_inference"
            )
            action = report["resources"]["action_scoring"]
            self.assertTrue(action["gap_analysis"]["low_confidence"])
            self.assertEqual(
                action["capacity"]["status"], "withheld_low_confidence"
            )
            self.assertIsNone(action["capacity"]["recommended_tier"])
            self.assertTrue(action["gap_analysis"]["intervals"])
            for resource in report["resources"].values():
                self.assertEqual(
                    resource["throughput_fit"]["status"], "ok"
                )
                self.assertTrue(
                    resource["throughput_fit"]["bucket_count_stability"][
                        "stable"
                    ]
                )
                self.assertIn(
                    resource["holdout_validation"]["status"],
                    {"pass", "mismatch"},
                )
            self.assertTrue(
                (Path(directory) / "holdout_residuals.csv").exists()
            )


if __name__ == "__main__":
    unittest.main()
