from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

import numpy as np

from triscale.anomaly import detect_anomalies
from triscale.cost_model import fit_and_predict
from triscale.features import extract_features
from triscale.generator import GeneratorConfig, generate_dataset, validate_dataset
from triscale.kernel import (
    solve_low_precision_triangular,
    solve_task_adaptive,
)
from triscale.pipeline import run_pipeline
from triscale.scaler import AdaptiveLossScaler
from triscale.stability import assess_stability
from triscale.storage import trace_task, verify_trace_consistency


def boundary_task(rhs_scale: float) -> dict:
    return {
        "task_id": "boundary-task",
        "dependencies": [],
        "declared": {
            "cpu_cores": 2.0,
            "gpu_memory_mb": 128.0,
            "host_memory_mb": 256.0,
        },
        "history": {
            "durations_ms": [10.0, 10.5, 9.5],
            "peak_gpu_memory_mb": [100.0, 101.0, 99.0],
            "peak_host_memory_mb": [200.0, 201.0, 199.0],
            "floating_exception_counts": [0, 0, 0],
            "nonfinite_runs": [0, 0, 0],
        },
        "system": {
            "matrix_size": 3,
            "triangular": "lower",
            "matrix_seed": 17,
            "rhs_seed": 29,
            "diagonal_min": 1.0,
            "diagonal_max": 1.0,
            "offdiag_scale": 0.0,
            "rhs_scales": [rhs_scale],
            "condition_tier": "low",
            "condition_difficulty": 1,
        },
    }


class GeneratorTests(unittest.TestCase):
    def test_same_seed_is_identical_and_validation_passes(self) -> None:
        config = GeneratorConfig(
            seed=1234,
            n_tasks=12,
            dependency_density=0.25,
            anomaly_ratio=0.25,
            condition_tier="high",
        )
        first = generate_dataset(config)
        second = generate_dataset(config)
        self.assertEqual(first, second)
        validate_dataset(first)
        labels = {
            item
            for task in first["tasks"]
            for item, enabled in task["synthetic_ground_truth"].items()
            if enabled is True
        }
        self.assertEqual(
            labels,
            {
                "numerical_anomaly",
                "resource_overdeclaration",
                "duration_outlier",
            },
        )

    def test_different_seed_changes_inputs(self) -> None:
        first = generate_dataset(GeneratorConfig(seed=1, n_tasks=8))
        second = generate_dataset(GeneratorConfig(seed=2, n_tasks=8))
        self.assertNotEqual(first["tasks"], second["tasks"])


class CostModelTests(unittest.TestCase):
    def test_parameters_predictions_and_intervals_are_reproducible(self) -> None:
        dataset = generate_dataset(
            GeneratorConfig(seed=400, n_tasks=20, anomaly_ratio=0.2)
        )
        features = extract_features(dataset["tasks"])
        model_a, predictions_a = fit_and_predict(features)
        model_b, predictions_b = fit_and_predict(features)
        self.assertEqual(model_a, model_b)
        self.assertEqual(predictions_a, predictions_b)

        for row, prediction in zip(features, predictions_a, strict=True):
            manual = model_a["intercept"]
            for name, mean, scale, coefficient in zip(
                model_a["feature_names"],
                model_a["means"],
                model_a["scales"],
                model_a["standardized_coefficients"],
                strict=True,
            ):
                manual += coefficient * (row[name] - mean) / scale
            self.assertAlmostEqual(
                prediction["predicted_cost_ms"], max(0.0, manual), places=10
            )
            self.assertLessEqual(
                prediction["ci95_low_ms"],
                prediction["predicted_cost_ms"],
            )
            self.assertGreaterEqual(
                prediction["ci95_high_ms"],
                prediction["predicted_cost_ms"],
            )


class AnomalyTests(unittest.TestCase):
    def test_injected_categories_are_recovered_with_evidence(self) -> None:
        dataset = generate_dataset(
            GeneratorConfig(
                seed=20261202,
                n_tasks=24,
                anomaly_ratio=0.25,
                condition_tier="medium",
            )
        )
        report = detect_anomalies(dataset["tasks"])
        by_id = {item["task_id"]: item for item in report["results"]}
        truth_types = set()
        for task in dataset["tasks"]:
            truth = task["synthetic_ground_truth"]
            result = by_id[task["task_id"]]
            for label in (
                "numerical_anomaly",
                "resource_overdeclaration",
                "duration_outlier",
            ):
                if truth[label]:
                    truth_types.add(label)
                    self.assertIn(label, result["labels"])
                    self.assertTrue(
                        any(
                            evidence["label"] == label
                            for evidence in result["evidence"]
                        )
                    )
        self.assertEqual(
            truth_types,
            {
                "numerical_anomaly",
                "resource_overdeclaration",
                "duration_outlier",
            },
        )


class KernelTests(unittest.TestCase):
    def test_blocked_forward_and_back_substitution_match_dense_reference(
        self,
    ) -> None:
        lower = np.array(
            [
                [3.0, 0.0, 0.0, 0.0],
                [1.0, 4.0, 0.0, 0.0],
                [-2.0, 0.5, 5.0, 0.0],
                [0.25, -1.0, 2.0, 6.0],
            ],
            dtype=np.float64,
        )
        rhs = np.array([1.0, -2.0, 3.0, 0.5], dtype=np.float64)
        for matrix, lower_flag in (
            (lower, True),
            (np.triu(lower.T), False),
        ):
            matrix_low = matrix.astype(np.float16)
            expected = np.linalg.solve(
                matrix_low.astype(np.float64),
                rhs.astype(np.float16).astype(np.float64),
            )
            result = solve_low_precision_triangular(
                matrix_low,
                rhs,
                lower=lower_flag,
                scale=1.0,
                block_size=2,
            )
            np.testing.assert_allclose(
                np.asarray(result["solution"]),
                expected,
                rtol=1e-12,
                atol=1e-12,
            )
            self.assertFalse(result["overflow"])
            self.assertFalse(result["underflow"])

    def test_overflow_and_underflow_boundary_tasks_are_consistent(self) -> None:
        overflow_task = boundary_task(1.0e6)
        overflow_a = solve_task_adaptive(
            overflow_task, initial_scale=128.0, max_scale=2.0**24
        )
        overflow_b = solve_task_adaptive(
            overflow_task, initial_scale=128.0, max_scale=2.0**24
        )
        self.assertEqual(overflow_a, overflow_b)
        self.assertTrue(overflow_a["scaling"]["solved"])
        self.assertTrue(
            all(value is not None for value in overflow_a["solution"])
        )
        overflow_stability = assess_stability(
            overflow_task["task_id"], overflow_a
        )
        self.assertEqual(overflow_stability["level"], "overflow_risk")
        self.assertTrue(overflow_stability["overflow_risk"])
        self.assertFalse(overflow_stability["underflow_risk"])
        self.assertTrue(overflow_stability["evidence"])

        underflow_task = boundary_task(1.0e-14)
        underflow_a = solve_task_adaptive(
            underflow_task, initial_scale=128.0, max_scale=2.0**24
        )
        underflow_b = solve_task_adaptive(
            underflow_task, initial_scale=128.0, max_scale=2.0**24
        )
        self.assertEqual(underflow_a, underflow_b)
        self.assertTrue(underflow_a["scaling"]["solved"])
        underflow_stability = assess_stability(
            underflow_task["task_id"], underflow_a
        )
        self.assertEqual(underflow_stability["level"], "underflow_risk")
        self.assertTrue(underflow_stability["underflow_risk"])
        self.assertFalse(underflow_stability["overflow_risk"])
        self.assertTrue(
            any(
                event["trigger"] == "underflow"
                for event in underflow_a["scaling"]["events"]
            )
        )


class ScalerTests(unittest.TestCase):
    def test_overflow_backoff_and_safe_streak_growth_are_logged(self) -> None:
        scaler = AdaptiveLossScaler(128.0, growth_interval=3)
        overflow = scaler.observe(0, overflow=True, underflow=False)
        self.assertIsNotNone(overflow)
        self.assertEqual(overflow["trigger"], "overflow")
        self.assertEqual(overflow["before_scale"], 128.0)
        self.assertEqual(overflow["after_scale"], 64.0)
        self.assertIsNone(scaler.observe(1, overflow=False, underflow=False))
        self.assertIsNone(scaler.observe(2, overflow=False, underflow=False))
        growth = scaler.observe(3, overflow=False, underflow=False)
        self.assertIsNotNone(growth)
        self.assertEqual(growth["trigger"], "safe_streak")
        self.assertEqual(growth["before_scale"], 64.0)
        self.assertEqual(growth["after_scale"], 128.0)
        underflow = scaler.observe(4, overflow=False, underflow=True)
        self.assertIsNotNone(underflow)
        self.assertEqual(underflow["trigger"], "underflow")
        self.assertEqual(underflow["before_scale"], 128.0)
        self.assertEqual(underflow["after_scale"], 256.0)


class PipelinePersistenceTests(unittest.TestCase):
    def test_pipeline_is_reproducible_and_sqlite_replay_matches_memory(
        self,
    ) -> None:
        config = GeneratorConfig(
            seed=777,
            n_tasks=14,
            dependency_density=0.2,
            anomaly_ratio=0.22,
            condition_tier="medium",
        )
        dataset = generate_dataset(config)
        first = run_pipeline(dataset=dataset, output_dir=None)
        second = run_pipeline(dataset=dataset, output_dir=None)
        self.assertEqual(first, second)
        self.assertFalse(
            first["metadata"]["kernel_policy"]["inverse_materialized"]
        )
        self.assertEqual(
            first["metadata"]["kernel_policy"]["matrix_storage_dtype"],
            "float16",
        )
        self.assertEqual(
            first["metadata"]["kernel_policy"]["accumulator_dtype"],
            "float64",
        )

        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            run_pipeline(dataset=dataset, output_dir=output)
            report = verify_trace_consistency(
                output / "results.json",
                output / "trajectories.sqlite3",
            )
            self.assertTrue(report["ok"])
            self.assertEqual(report["matched"], 14)
            results = json.loads(
                (output / "results.json").read_text(encoding="utf-8")
            )
            task = results["tasks"][0]
            replayed = trace_task(
                output / "trajectories.sqlite3", task["task_id"]
            )
            self.assertEqual(replayed, task["scaling"])


if __name__ == "__main__":
    unittest.main()
