"""Offline tests for the distillation diagnostics tool."""

from __future__ import annotations

import copy
import json
import math
import tempfile
import unittest
from pathlib import Path

import numpy as np

from chem_distill.data import (
    DatasetValidationError,
    canonical_dataset_json,
    generate_dataset,
    load_dataset,
    validate_dataset_package,
)
from chem_distill.experiment import ExperimentConfig, run_experiment
from chem_distill.losses import (
    cross_entropy,
    distillation_loss,
    kl_divergence,
    log_softmax,
    soft_target_entropy,
    temper_soft_targets,
)
from chem_distill.model import StudentModel, tokenize_instructions
from chem_distill.persistence import load_checkpoint, load_run_summary
from chem_distill.trainer import TrainingConfig, train_model


def _small_bundle(
    *,
    phenomenon_train: int = 32,
    procedure_train: int = 8,
    phenomenon_heldout: int = 12,
    procedure_heldout: int = 12,
):
    package = generate_dataset(
        seed=7,
        phenomenon_train_count=phenomenon_train,
        procedure_train_count=procedure_train,
        phenomenon_heldout_count=phenomenon_heldout,
        procedure_heldout_count=procedure_heldout,
        max_len=48,
    )
    return load_dataset(package), package


class DatasetTests(unittest.TestCase):
    def test_generated_dataset_is_deterministic_and_probabilistic(self) -> None:
        first, _ = _small_bundle()
        second, _ = _small_bundle()
        self.assertEqual(first.dataset_fingerprint, second.dataset_fingerprint)
        self.assertEqual(first.counts["train"]["phenomenon"], 32)
        self.assertEqual(first.counts["train"]["procedure"], 8)
        for split in ("train", "heldout"):
            for samples in first.__dict__[split].values():
                for sample in samples:
                    soft = np.asarray(sample["teacher_soft_label"], dtype=np.float64)
                    self.assertEqual(soft.shape, (len(first.tasks[sample["task"]]["label_names"]),))
                    self.assertTrue(np.all(np.isfinite(soft)))
                    self.assertTrue(np.all(soft >= 0.0))
                    self.assertLessEqual(abs(float(soft.sum()) - 1.0), 1.0e-12)

    def test_invalid_soft_label_reports_field_path_and_is_not_used(self) -> None:
        bundle, package = _small_bundle()
        broken = copy.deepcopy(package)
        broken["splits"]["train"][0]["teacher_soft_label"] = [0.7, 0.1, 0.4, 0.2]
        bad_id = broken["splits"]["train"][0]["sample_id"]
        report = validate_dataset_package(broken)
        self.assertFalse(report["valid"])
        self.assertEqual(
            report["issues"][0]["path"], "splits.train[0].teacher_soft_label"
        )
        with self.assertRaises(DatasetValidationError) as strict_context:
            load_dataset(broken)
        self.assertIn("splits.train[0].teacher_soft_label", str(strict_context.exception))

        filtered = load_dataset(
            broken, strict=False, filter_invalid_train=True
        )
        self.assertEqual(len(filtered.issues), 1)
        remaining_ids = {
            sample["sample_id"]
            for samples in filtered.train.values()
            for sample in samples
        }
        self.assertNotIn(bad_id, remaining_ids)
        self.assertEqual(
            filtered.counts["train"]["phenomenon"]
            + filtered.counts["train"]["procedure"],
            bundle.counts["train"]["phenomenon"]
            + bundle.counts["train"]["procedure"]
            - 1,
        )

    def test_invalid_heldout_sample_remains_fatal_while_filtering_train(self) -> None:
        _, package = _small_bundle()
        broken = copy.deepcopy(package)
        broken["splits"]["heldout"][0]["teacher_soft_label"] = [0.2, 0.2, 0.2, 0.2]
        with self.assertRaises(DatasetValidationError):
            load_dataset(broken, strict=False, filter_invalid_train=True)

    def test_canonical_json_is_stable(self) -> None:
        package = generate_dataset(
            seed=9,
            phenomenon_train_count=4,
            procedure_train_count=2,
            phenomenon_heldout_count=3,
            procedure_heldout_count=3,
        )
        self.assertEqual(
            canonical_dataset_json(package), canonical_dataset_json(package)
        )


class LossTests(unittest.TestCase):
    def test_cross_entropy_matches_independent_reference(self) -> None:
        logits = np.asarray(
            [[1.2, -0.4, 3.1], [0.2, 0.5, -1.0]], dtype=np.float64
        )
        labels = np.asarray([2, 1], dtype=np.int64)
        maximum = np.max(logits, axis=1, keepdims=True)
        log_sum_exp = np.log(np.sum(np.exp(logits - maximum), axis=1, keepdims=True)) + maximum
        reference = float(np.mean(log_sum_exp[:, 0] - logits[np.arange(2), labels]))
        self.assertAlmostEqual(cross_entropy(logits, labels), reference, places=13)

    def test_distillation_loss_matches_independent_formula(self) -> None:
        logits = np.asarray(
            [[0.9, -1.2, 0.4], [-0.3, 2.1, 0.1]], dtype=np.float64
        )
        labels = np.asarray([0, 1], dtype=np.int64)
        teacher = np.asarray(
            [[0.2, 0.5, 0.3], [0.1, 0.7, 0.2]], dtype=np.float64
        )
        temperature = 2.5
        soft_weight = 0.7

        ce = cross_entropy(logits, labels)
        teacher_logits = np.log(teacher) / temperature
        shifted = teacher_logits - np.max(teacher_logits, axis=1, keepdims=True)
        teacher_target = np.exp(shifted) / np.sum(np.exp(shifted), axis=1, keepdims=True)
        log_teacher = np.log(teacher_target)

        student_log = log_softmax(logits / temperature)
        reference_kl = float(
            np.mean(np.sum(teacher_target * (log_teacher - student_log), axis=1))
        )
        reference_soft = soft_weight * temperature**2 * reference_kl
        parts = distillation_loss(
            logits,
            labels,
            teacher,
            temperature,
            soft_weight=soft_weight,
        )
        self.assertAlmostEqual(parts["hard_loss"], ce, places=13)
        self.assertAlmostEqual(parts["kl"], reference_kl, places=13)
        self.assertAlmostEqual(parts["soft_loss"], reference_soft, places=13)
        self.assertAlmostEqual(
            parts["loss"], ce + reference_soft, places=13
        )

    def test_extreme_teacher_peak_low_temperature_is_finite(self) -> None:
        teacher = np.asarray([[1.0, 0.0, 0.0, 0.0]], dtype=np.float64)
        logits = np.asarray([[500.0, -500.0, 0.0, 0.0]], dtype=np.float64)
        for temperature in (1.0e-4, 0.05, 0.5, 1.0, 8.0):
            parts = distillation_loss(
                logits,
                np.asarray([0], dtype=np.int64),
                teacher,
                temperature,
            )
            for key in ("loss", "hard_loss", "soft_loss", "kl"):
                self.assertTrue(math.isfinite(float(parts[key])), key)
            self.assertTrue(np.all(np.isfinite(parts["gradient"])))

    def test_temperature_entropy_and_scale_are_monotone(self) -> None:
        teacher = np.asarray(
            [[0.42, 0.31, 0.17, 0.10], [0.05, 0.15, 0.55, 0.25]],
            dtype=np.float64,
        )
        temperatures = (0.5, 1.0, 2.0, 4.0, 8.0)
        entropies = [soft_target_entropy(teacher, temperature) for temperature in temperatures]
        scales = [temperature**2 for temperature in temperatures]
        self.assertTrue(all(left <= right for left, right in zip(entropies, entropies[1:])))
        self.assertTrue(all(left < right for left, right in zip(scales, scales[1:])))

        for temperature in temperatures:
            targets, log_targets = temper_soft_targets(teacher, temperature)
            self.assertTrue(np.all(np.isfinite(targets)))
            self.assertTrue(np.all(np.isfinite(log_targets)))
            np.testing.assert_allclose(targets.sum(axis=1), 1.0, atol=1.0e-12)

    def test_kl_gradient_has_expected_sign(self) -> None:
        teacher = np.asarray([[0.7, 0.2, 0.1]], dtype=np.float64)
        logits = np.asarray([[-1.0, 2.0, 0.0]], dtype=np.float64)
        _, gradient = kl_divergence(teacher, logits, 1.0)
        self.assertGreater(gradient[0, 1], 0.0)
        self.assertLess(gradient[0, 0], 0.0)
        self.assertAlmostEqual(float(gradient.sum()), 0.0, places=14)


class ModelAndTrainingTests(unittest.TestCase):
    def _model_and_batch(self):
        bundle, _ = _small_bundle(phenomenon_train=12, procedure_train=4)
        samples = bundle.train["phenomenon"][:6]
        tokens = tokenize_instructions(
            [sample["instruction"] for sample in samples],
            bundle.vocabulary,
            bundle.max_len,
        )
        labels = np.asarray([sample["hard_label"] for sample in samples], dtype=np.int64)
        soft = np.asarray(
            [sample["teacher_soft_label"] for sample in samples], dtype=np.float64
        )
        model = StudentModel(
            len(bundle.vocabulary),
            {task: bundle.tasks[task]["num_classes"] for task in bundle.tasks},
            max_len=bundle.max_len,
            embedding_dim=8,
            hidden_dim=10,
            seed=4,
        )
        return model, tokens, labels, soft

    def test_manual_backprop_matches_finite_differences(self) -> None:
        model, tokens, labels, soft = self._model_and_batch()
        temperature = 1.5
        logits, cache = model.forward(tokens)
        parts = distillation_loss(
            logits["phenomenon"], labels, soft, temperature
        )
        grads = model.backward(cache, {"phenomenon": parts["gradient"]})

        def loss_value() -> float:
            current_logits, _ = model.forward(tokens)
            return distillation_loss(
                current_logits["phenomenon"], labels, soft, temperature
            )["loss"]

        nonpad_token = int(tokens[0, 0])
        positions = [
            ("W1", (0, 0)),
            ("W2", (1, 1)),
            ("head_phenomenon_W", (0, 0)),
            ("embedding", (nonpad_token, 0)),
        ]
        epsilon = 1.0e-6
        for name, position in positions:
            original = float(model.params[name][position])
            model.params[name][position] = original + epsilon
            plus = loss_value()
            model.params[name][position] = original - epsilon
            minus = loss_value()
            model.params[name][position] = original
            numerical = (plus - minus) / (2.0 * epsilon)
            analytical = float(grads[name][position])
            self.assertAlmostEqual(numerical, analytical, delta=2.0e-6, msg=name)

    def test_same_seed_and_order_are_bitwise_reproducible(self) -> None:
        bundle, _ = _small_bundle()
        config = TrainingConfig(
            temperature=2.0,
            epochs=3,
            batch_size=8,
            learning_rate=0.01,
            seed=99,
            checkpoint_interval=2,
            embedding_dim=8,
            hidden_dim=10,
        )
        first = train_model(bundle, config)
        second = train_model(bundle, config)
        self.assertEqual(first.final_parameter_checksum, second.final_parameter_checksum)
        self.assertEqual(first.history, second.history)

    def test_no_nan_in_any_loss_history(self) -> None:
        bundle, _ = _small_bundle()
        result = train_model(
            bundle,
            TrainingConfig(
                temperature=0.01,
                epochs=2,
                batch_size=8,
                seed=3,
                embedding_dim=6,
                hidden_dim=8,
            ),
        )
        for entry in result.history:
            self.assertTrue(math.isfinite(entry["total_loss"]))
            for values in entry["tasks"].values():
                for key in ("hard_loss", "soft_loss", "loss", "grad_norm"):
                    if values[key] is not None:
                        self.assertTrue(math.isfinite(float(values[key])))


class ExperimentPersistenceTests(unittest.TestCase):
    def test_full_matrix_persists_and_recommends_from_measured_rows(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            output_dir = Path(directory) / "experiment"
            config = ExperimentConfig(
                seed=8,
                output_dir=output_dir,
                phenomenon_train_count=36,
                procedure_train_count=6,
                phenomenon_heldout_count=20,
                procedure_heldout_count=20,
                temperatures=(0.5, 2.0),
                weight_pairs=((1.0, 1.0), (1.0, 3.0)),
                epochs=4,
                batch_size=8,
                embedding_dim=8,
                hidden_dim=8,
                checkpoint_interval=2,
            )
            result = run_experiment(config)
            self.assertTrue((output_dir / "report.md").exists())
            self.assertTrue((output_dir / "sensitivity.csv").exists())
            self.assertTrue((output_dir / "recommendation.json").exists())
            recommendation = json.loads(
                (output_dir / "recommendation.json").read_text(encoding="utf-8")
            )
            row_ids = [row["run_id"] for row in result["sensitivity_rows"]]
            self.assertIn(recommendation["recommended_run_id"], row_ids)
            for row in result["sensitivity_rows"]:
                for task_prefix in ("phenomenon", "procedure"):
                    self.assertAlmostEqual(
                        row[f"{task_prefix}_gain"],
                        row[f"{task_prefix}_accuracy"]
                        - recommendation["baselines"][task_prefix],
                        places=12,
                    )
                    self.assertAlmostEqual(
                        row[f"{task_prefix}_forgetting"],
                        max(0.0, -row[f"{task_prefix}_gain"]),
                        places=12,
                    )

            recommended_metrics = load_run_summary(
                output_dir, recommendation["recommended_run_id"]
            )
            self.assertTrue(recommended_metrics["history"])
            self.assertTrue((output_dir / "temperature_diagnostics.json").exists())
            self.assertTrue((output_dir / "imbalance_audit.json").exists())
            temperature_diagnostics = json.loads(
                (output_dir / "temperature_diagnostics.json").read_text(encoding="utf-8")
            )
            self.assertTrue(
                temperature_diagnostics["entropy_nondecreasing_with_temperature"]
            )
            self.assertTrue(
                temperature_diagnostics["temperature_squared_scale_nondecreasing"]
            )
            audit = json.loads(
                (output_dir / "imbalance_audit.json").read_text(encoding="utf-8")
            )
            self.assertEqual(audit["train_counts"]["phenomenon"], 36)
            self.assertEqual(audit["train_counts"]["procedure"], 6)
            self.assertEqual(audit["heldout_counts"]["phenomenon"], 20)
            self.assertEqual(audit["heldout_counts"]["procedure"], 20)
            self.assertGreater(audit["phenomenon_to_procedure_ratio"], 1.0)
            for task in ("phenomenon", "procedure"):
                account = audit["task_accuracy_accounting"][task]
                self.assertAlmostEqual(
                    account["gain"],
                    account["joint_accuracy"] - account["baseline_accuracy"],
                    places=12,
                )
                self.assertAlmostEqual(
                    account["forgetting"], max(0.0, -account["gain"]), places=12
                )

            final_checkpoint = recommended_metrics["checkpoints"][0]
            dataset = load_dataset(output_dir / "dataset.json")
            model, _, metadata = load_checkpoint(
                output_dir,
                recommendation["recommended_run_id"],
                final_checkpoint["file"],
                bundle=dataset,
            )
            self.assertEqual(
                model.parameter_checksum(), final_checkpoint["parameter_checksum"]
            )
            self.assertEqual(metadata["epoch"], final_checkpoint["epoch"])


if __name__ == "__main__":
    unittest.main()
