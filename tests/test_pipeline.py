from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from emergency_pruning.cli import main
from emergency_pruning.config import PruneConfig
from emergency_pruning.data import UNK_ID, generate_dataset
from emergency_pruning.errors import E_CONFIG, E_INDEX, E_PARA, BusinessError
from emergency_pruning.persistence import query_by_label, query_by_layer, query_by_sample
from emergency_pruning.pipeline import run_pipeline


def small_config(directory: Path, seed: int = 123) -> PruneConfig:
    return PruneConfig(
        seed=seed,
        pruning_ratio=0.25,
        group_width=4,
        degradation_tolerance=0.05,
        n_standard_per_label=2,
        n_narrow_per_label=1,
        n_uniform_per_label=1,
        benchmark_repeats=5,
        benchmark_warmup=1,
        batch_size=8,
        benchmark_batch_size=8,
        db_path=str(directory / "test.sqlite3"),
        weights_path=str(directory / "pruned.npz"),
        samples_path=str(directory / "samples.jsonl"),
        report_path=str(directory / "report.json"),
        run_report_dir=str(directory / "run-reports"),
    )


class DataGenerationTests(unittest.TestCase):
    def test_fixed_seed_and_no_unknown_tokens(self) -> None:
        config = small_config(Path(tempfile.mkdtemp()), seed=20261207)
        first = generate_dataset(config)
        second = generate_dataset(config)
        self.assertEqual(
            [sample.to_dict() for sample in first.all_samples],
            [sample.to_dict() for sample in second.all_samples],
        )
        self.assertEqual(len(first.calibration), 16)
        self.assertEqual(len(first.validation), 16)
        self.assertEqual({sample.label_id for sample in first.calibration}, {"tent", "generator", "water", "kit"})
        for sample in first.all_samples:
            self.assertNotIn(UNK_ID, sample.token_ids)
            self.assertTrue(sample.text)
            self.assertIn(sample.dependency_type, {"standard", "narrow", "uniform"})


class PipelineAndPersistenceTests(unittest.TestCase):
    def test_end_to_end_accepts_and_persists_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            config = small_config(directory)
            report = run_pipeline(config)

            self.assertEqual(report["verdict"]["decision"], "ACCEPT")
            self.assertEqual(report["evaluation"]["overall"]["accuracy_before"], 1.0)
            self.assertEqual(report["evaluation"]["overall"]["accuracy_after"], 1.0)
            self.assertEqual(report["evaluation"]["overall"]["consistency"], 1.0)
            self.assertTrue(report["acceptance_checks"]["passed"])
            self.assertTrue(report["acceptance_checks"]["narrow_critical_channels_retained"])

            report_file = directory / "report.json"
            self.assertTrue(report_file.exists())
            self.assertTrue((directory / "pruned.npz").exists())
            self.assertTrue((directory / "test.sqlite3").exists())
            npz = np.load(directory / "pruned.npz")
            self.assertIn("attn__out__weight", npz.files)
            self.assertIn("calibration__ffn__fc1__scale", npz.files)

            label_evidence = query_by_label(config.db_path, "tent")
            self.assertEqual(label_evidence["evaluation"]["accuracy_before"], 1.0)
            self.assertEqual(label_evidence["evaluation"]["accuracy_after"], 1.0)
            self.assertEqual(len(label_evidence["layer_evidence"]), 3)
            self.assertEqual(label_evidence["flip_samples"], [])

            layer_evidence = query_by_layer(config.db_path, 1)
            self.assertEqual(layer_evidence["plan"]["layer_name"], "attn.out")
            self.assertEqual(len(layer_evidence["channel_importance_ranking"]), 32)
            self.assertEqual(len(layer_evidence["calibration_coefficients"]), 24)

            sample_evidence = query_by_sample(config.db_path, "V-tent-standard-000")
            self.assertEqual(sample_evidence["prediction_comparison"]["pred_before"], "tent")
            self.assertEqual(sample_evidence["prediction_comparison"]["pred_after"], "tent")

            persisted_report = json.loads(report_file.read_text(encoding="utf-8"))
            self.assertEqual(persisted_report["run_id"], report["run_id"])

    def test_invalid_ratio_and_indivisible_width_return_e_para(self) -> None:
        with self.assertRaises(BusinessError) as context:
            PruneConfig(pruning_ratio=1.2).validate()
        self.assertEqual(context.exception.code, E_PARA)

        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            stderr = io.StringIO()
            argv = [
                "--seed",
                "7",
                "--pruning-ratio",
                "0.25",
                "--group-width",
                "12",
                "--degradation-tolerance",
                "0.05",
                "--n-standard-per-label",
                "1",
                "--n-narrow-per-label",
                "1",
                "--n-uniform-per-label",
                "1",
                "--benchmark-repeats",
                "1",
                "--benchmark-warmup",
                "1",
                "--db-path",
                str(directory / "bad.sqlite3"),
                "--report-path",
                str(directory / "bad.json"),
                "--weights-path",
                str(directory / "bad.npz"),
                "--samples-path",
                str(directory / "samples.jsonl"),
                "--run-report-dir",
                str(directory / "runs"),
            ]
            with contextlib.redirect_stderr(stderr):
                exit_code = main(argv)
            self.assertEqual(exit_code, 2)
            payload = json.loads(stderr.getvalue())
            self.assertEqual(payload["code"], E_PARA)

    def test_aggressive_pruning_locates_first_degraded_tent(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            config = small_config(directory, seed=42)
            config = PruneConfig(
                **{**config.to_dict(), "pruning_ratio": 0.75, "benchmark_repeats": 5}
            )
            report = run_pipeline(config)
            self.assertEqual(report["verdict"]["decision"], "REJECT")
            self.assertEqual(report["verdict"]["reason_code"], "UNACCEPTABLE_LABEL_DEGRADATION")
            first = report["evaluation"]["first_degraded_label"]
            self.assertIsNotNone(first)
            self.assertEqual(first["label_id"], "tent")
            self.assertEqual(first["trigger_sample_id"], "V-tent-standard-000")
            tent = report["evaluation"]["labels"]["tent"]
            self.assertLess(tent["accuracy_after"], tent["accuracy_before"])
            self.assertIn("V-tent-standard-000", tent["harmful_flip_sample_ids"])

    def test_query_missing_database_and_layer_index(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            with self.assertRaises(BusinessError) as missing_db:
                query_by_label(directory / "missing.sqlite3", "tent")
            self.assertEqual(missing_db.exception.code, E_CONFIG)

            config = small_config(directory)
            run_pipeline(config)
            with self.assertRaises(BusinessError) as bad_layer:
                query_by_layer(config.db_path, 99)
            self.assertEqual(bad_layer.exception.code, E_INDEX)
            with self.assertRaises(BusinessError) as unknown_label:
                query_by_label(config.db_path, "not-a-label")
            self.assertEqual(unknown_label.exception.code, E_INDEX)


if __name__ == "__main__":
    unittest.main()
