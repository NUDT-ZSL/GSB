from __future__ import annotations

import hashlib
import json
import csv
import tempfile
import unittest
from pathlib import Path

import numpy as np

from pottery_nmf.generator import GeneratorConfig, generate_dataset
from pottery_nmf.joint_matrix import JointMatrixConfig
from pottery_nmf.pipeline import PipelineConfig, run_pipeline


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _matrix_csv(path: Path) -> np.ndarray:
    with path.open("r", encoding="utf-8", newline="") as handle:
        rows = list(csv.reader(handle))
    return np.asarray([[float(value) for value in row[1:]] for row in rows[1:]])


class PipelineTests(unittest.TestCase):
    def test_pipeline_outputs_known_group_consistency_and_review_rule(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "data"
            results = Path(directory) / "results"
            generate_dataset(
                source,
                GeneratorConfig(
                    seed=314159,
                    n_artifacts=72,
                    n_types=4,
                    layers=("L1", "L2", "L3"),
                    missing_rate=0.08,
                    outlier_rate=0.03,
                ),
            )
            payload = run_pipeline(
                source,
                results,
                PipelineConfig(
                    rank_sequence=(2, 3, 4, 5),
                    k_min=2,
                    k_max=5,
                    selected_rank=4,
                    selected_k=4,
                    run_id="test-run",
                    auto_compare_previous=False,
                    joint=JointMatrixConfig(cooccurrence_weight=0.35),
                ),
            )
            run_dir = results / "runs" / "test-run"
            self.assertEqual(payload["status"], "ok")
            for relative_path in (
                "basis_matrix.csv",
                "coefficient_matrix.csv",
                "rank_curve.csv",
                "cluster_assignments.csv",
                "review_list.csv",
                "component_feature_rankings.json",
                "reports/summary.json",
            ):
                self.assertTrue((run_dir / relative_path).exists(), relative_path)

            summary = json.loads((run_dir / "reports" / "summary.json").read_text(encoding="utf-8"))
            known_ari = summary["consistency"]["cluster_vs_known_group"]["adjusted_rand_index"]
            self.assertGreater(known_ari, 0.60)
            component_rankings = summary["component_rankings"]
            self.assertEqual(len(component_rankings["components"]), 4)
            for component in component_rankings["components"]:
                loadings = [item["absolute_loading"] for item in component["top_features"]]
                self.assertEqual(loadings, sorted(loadings, reverse=True))

            review_rows = (
                (run_dir / "review_list.csv").read_text(encoding="utf-8").splitlines()[1:]
            )
            self.assertGreater(len(review_rows), 0)
            with (run_dir / "review_list.csv").open(
                "r", encoding="utf-8", newline=""
            ) as handle:
                for row in csv.DictReader(handle):
                    self.assertLess(float(row["coefficient_confidence"]), 0.5)
                    sources = json.loads(row["conflict_sources"])
                    self.assertIn("cluster_majority_manual_type_mismatch", sources)
                    self.assertIn("low_coefficient_confidence", sources)

            rank_dir = run_dir / "nmf" / "rank_004"
            x = _matrix_csv(run_dir / "input" / "joint_matrix.csv")
            w = _matrix_csv(rank_dir / "initial_coefficient_matrix.csv")
            h = _matrix_csv(rank_dir / "initial_basis_effective_matrix.csv")
            with (rank_dir / "iterations.csv").open(
                "r", encoding="utf-8", newline=""
            ) as handle:
                iterations = list(csv.DictReader(handle))
            errors = []
            residual = x - w @ h
            errors.append(float(np.linalg.norm(residual) / np.linalg.norm(x)))
            for _ in range(len(iterations) - 1):
                h = h * (w.T @ x) / np.maximum(w.T @ w @ h, 1.0e-12)
                w = w * (x @ h.T) / np.maximum(w @ h @ h.T, 1.0e-12)
                residual = x - w @ h
                errors.append(float(np.linalg.norm(residual) / np.linalg.norm(x)))
            saved = [float(row["relative_reconstruction_error"]) for row in iterations]
            self.assertEqual(len(errors), len(saved))
            self.assertLess(max(abs(a - b) for a, b in zip(errors, saved)), 1.0e-8)

    def test_repeated_input_produces_identical_numeric_outputs(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "data"
            results = Path(directory) / "results"
            generate_dataset(
                source,
                GeneratorConfig(
                    seed=99,
                    n_artifacts=48,
                    n_types=4,
                    layers=("L1", "L2", "L3"),
                ),
            )
            common = dict(
                rank_sequence=(3, 4),
                selected_rank=4,
                selected_k=3,
                k_min=3,
                k_max=3,
                auto_compare_previous=False,
            )
            run_pipeline(
                source,
                results,
                PipelineConfig(run_id="first", **common),
            )
            run_pipeline(
                source,
                results,
                PipelineConfig(run_id="second", **common),
            )
            first = results / "runs" / "first"
            second = results / "runs" / "second"
            excluded = {
                "run_manifest.json",
                "reports/summary.json",
                "reports/report.md",
            }
            differences = []
            for path in sorted(first.rglob("*")):
                if not path.is_file():
                    continue
                relative = str(path.relative_to(first))
                if relative in excluded:
                    continue
                counterpart = second / relative
                if not counterpart.exists() or _digest(path) != _digest(counterpart):
                    differences.append(relative)
            self.assertEqual(differences, [])


if __name__ == "__main__":
    unittest.main()
