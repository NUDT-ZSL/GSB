from __future__ import annotations

import copy
import itertools
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from wind_bn.common import read_json
from wind_bn.discretization import (
    encode_training_matrix,
    fit_discretizers,
    mutual_information_table,
)
from wind_bn.generator import generate_samples
from wind_bn.inference import BayesianNetwork
from wind_bn.pipeline import run_full_pipeline
from wind_bn.structure import build_structure


def _cpt_entry(parent_indices: list[int], probabilities: list[float]) -> dict:
    return {
        "parent_indices": parent_indices,
        "smoothed_probabilities": probabilities,
        "counts": [0] * len(probabilities),
    }


def _small_model() -> dict:
    return {
        "nodes": ["A", "B", "D"],
        "parent_sets": {"A": [], "B": ["A"], "D": ["A", "B"]},
        "cardinalities": {"A": 2, "B": 2, "D": 2},
        "state_labels": {"A": ["a0", "a1"], "B": ["b0", "b1"], "D": ["d0", "d1"]},
        "cpt": {
            "A": {
                "parents": [],
                "node_cardinality": 2,
                "state_labels": ["a0", "a1"],
                "entries": [_cpt_entry([], [0.3, 0.7])],
            },
            "B": {
                "parents": ["A"],
                "node_cardinality": 2,
                "state_labels": ["b0", "b1"],
                "entries": [
                    _cpt_entry([0], [0.8, 0.2]),
                    _cpt_entry([1], [0.4, 0.6]),
                ],
            },
            "D": {
                "parents": ["A", "B"],
                "node_cardinality": 2,
                "state_labels": ["d0", "d1"],
                "entries": [
                    _cpt_entry([0, 0], [0.7, 0.3]),
                    _cpt_entry([0, 1], [0.5, 0.5]),
                    _cpt_entry([1, 0], [0.2, 0.8]),
                    _cpt_entry([1, 1], [0.1, 0.9]),
                ],
            },
        },
    }


class CorePipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.config = read_json("config.json")

    def test_variable_elimination_matches_brute_force(self) -> None:
        model = _small_model()
        network = BayesianNetwork(model)
        evidence = {"D": 1}
        inferred = network.infer_joint(evidence, ["A", "B"])

        joint = np.zeros((2, 2), dtype=float)
        for a, b, d in itertools.product(range(2), range(2), range(2)):
            p_a = model["cpt"]["A"]["entries"][0]["smoothed_probabilities"][a]
            p_b = model["cpt"]["B"]["entries"][a]["smoothed_probabilities"][b]
            p_d = model["cpt"]["D"]["entries"][a * 2 + b]["smoothed_probabilities"][d]
            joint[a, b] += p_a * p_b * p_d if d == evidence["D"] else 0.0
        joint /= np.sum(joint)
        np.testing.assert_allclose(
            np.asarray(inferred["joint_probabilities"]),
            joint,
            atol=1.0e-12,
        )
        np.testing.assert_allclose(
            np.asarray(inferred["marginals"]["B"]),
            joint.sum(axis=0),
            atol=1.0e-12,
        )

    def test_fixed_seed_and_evidence_perturbations(self) -> None:
        first = generate_samples(self.config)
        second = generate_samples(self.config)
        self.assertEqual(
            first.metadata()["bundle_fingerprint"],
            second.metadata()["bundle_fingerprint"],
        )
        ambient_column = first.feature_names.index("ambient_temperature")
        finite_ambient = first.features[
            np.isfinite(first.features[:, ambient_column]), ambient_column
        ]
        self.assertTrue(np.all(finite_ambient == 25.0))
        self.assertEqual(int(first.injected_conflict.sum()), 8)
        conflict_types = {
            value
            for value in first.conflict_type
            if value is not None
        }
        self.assertEqual(
            conflict_types,
            {
                "image_abnormal_spectrum_stable",
                "image_normal_spectrum_abnormal",
            },
        )
        self.assertTrue(np.any(np.isnan(first.features[first.split_indices["validation"]])))
        self.assertTrue(np.any(np.isnan(first.features[first.split_indices["test"]])))

    def test_mi_filter_removes_constant_variable(self) -> None:
        bundle = generate_samples(self.config)
        train_features = bundle.features[bundle.split_indices["train"]]
        discretizers = fit_discretizers(
            bundle.feature_names, train_features, self.config["binning"]
        )
        encoded = encode_training_matrix(
            bundle.feature_names, train_features, discretizers
        )
        mi_table = mutual_information_table(
            bundle.feature_names,
            encoded,
            {
                target: bundle.labels[target][bundle.split_indices["train"]]
                for target in bundle.label_names
            },
            discretizers,
            self.config["variable_selection"],
        )
        self.assertIn("ambient_temperature", mi_table["removed_features"])
        self.assertIn("rpm_mean", mi_table["retained_features"])
        ambient = next(
            item
            for item in mi_table["variables"]
            if item["feature"] == "ambient_temperature"
        )
        self.assertEqual(ambient["selection_mi_bits"], 0.0)
        self.assertEqual(ambient["effective_bins"], 1)

    def test_cycle_detection_and_traceability(self) -> None:
        bundle = generate_samples(self.config)
        train_features = bundle.features[bundle.split_indices["train"]]
        discretizers = fit_discretizers(
            bundle.feature_names, train_features, self.config["binning"]
        )
        encoded = encode_training_matrix(
            bundle.feature_names, train_features, discretizers
        )
        mi_table = mutual_information_table(
            bundle.feature_names,
            encoded,
            {
                target: bundle.labels[target][bundle.split_indices["train"]]
                for target in bundle.label_names
            },
            discretizers,
            self.config["variable_selection"],
        )
        retained = list(mi_table["retained_features"])
        structure = build_structure(
            bundle.feature_names,
            retained,
            bundle.label_names,
            self.config["structure"]["domain_declarations"],
            mi_table,
            self.config["structure"],
        )
        self.assertTrue(structure["cycle_detected"])
        self.assertTrue(
            any(
                event["cycle_nodes_sequence"][0]
                == event["cycle_nodes_sequence"][-1]
                for event in structure["cycle_events"]
            )
        )
        self.assertTrue(
            structure["traceability"]["all_retained_edges_traceable"]
        )
        self.assertTrue(all(edge["trace_verified"] for edge in structure["edges"]))
        for node, parents in structure["parent_sets"].items():
            for parent in parents:
                self.assertNotIn(node, structure["parent_sets"][parent])

    def test_small_full_pipeline_reload_and_truth_checks(self) -> None:
        config = copy.deepcopy(self.config)
        config["data"]["n_samples"] = 900
        config["evaluation"]["candidate_configs"] = [
            {"name": "bins2_smooth1.0", "bins": 2, "smoothing": 1.0},
            {"name": "bins3_smooth1.0", "bins": 3, "smoothing": 1.0},
        ]
        with tempfile.TemporaryDirectory() as temporary:
            config["runtime"]["output_dir"] = str(Path(temporary) / "outputs")
            first_result = run_full_pipeline_from_config(config)
            self.assertEqual(first_result["truth_crosscheck"]["status"], "PASS")
            self.assertEqual(first_result["verification"]["status"], "PASS")
            self.assertEqual(
                first_result["verification"]["mismatch_count"],
                0,
            )
            run_directory = first_result["artifacts"]["run_directory"]
            model_path = run_directory / "model.json"
            self.assertTrue(model_path.exists())
            model = json.loads(model_path.read_text(encoding="utf-8"))
            self.assertIn("cpt", model)
            self.assertIn("binning", model)
            self.assertIn("adjacency_matrix", model["structure"])
            first_model_bytes = model_path.read_bytes()
            first_inference_bytes = (
                run_directory / "inference_results.json"
            ).read_bytes()
            second_result = run_full_pipeline_from_config(config)
            self.assertEqual(second_result["verification"]["status"], "PASS")
            self.assertEqual(model_path.read_bytes(), first_model_bytes)
            self.assertEqual(
                (run_directory / "inference_results.json").read_bytes(),
                first_inference_bytes,
            )


def run_full_pipeline_from_config(config: dict):
    with tempfile.NamedTemporaryFile(
        mode="w",
        suffix=".json",
        encoding="utf-8",
        delete=False,
    ) as handle:
        json.dump(config, handle, ensure_ascii=False)
        temporary_config_path = handle.name
    try:
        return run_full_pipeline(temporary_config_path)
    finally:
        Path(temporary_config_path).unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
