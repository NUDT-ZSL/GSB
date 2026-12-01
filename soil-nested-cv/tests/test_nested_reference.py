from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from soil_ncv.adjudicate import adjudicate
from soil_ncv.config import validate_config
from soil_ncv.direct import run_direct_selection
from soil_ncv.generator import generate_dataset, write_dataset
from soil_ncv.loader import load_dataset
from soil_ncv.nested import run_nested_validation
from soil_ncv.reference import reference_outer_scores


def small_config() -> dict:
    return validate_config(
        {
            "seed": 20240617,
            "n_points": 24,
            "n_groups": 3,
            "n_horizons": 3,
            "data_scale": "standard",
            "candidate_feature_sets": [
                ["sand", "clay"],
                ["sand", "clay", "organic_matter", "ph"],
            ],
            "k_range": [2, 4],
            "outer_folds": 4,
            "inner_folds": 3,
            "max_selected_features": 3,
            "penalty_score": -1.0,
            "dispersion_threshold": 0.2,
            "tie_tolerance": 0.005,
            "output_dir": "outputs",
        }
    )


class NestedReferenceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.config = small_config()
        self.dataset = generate_dataset(
            seed=self.config["seed"],
            n_points=self.config["n_points"],
            n_groups=self.config["n_groups"],
            n_horizons=self.config["n_horizons"],
        )
        self.temp_dir = tempfile.TemporaryDirectory()
        self.data_path = Path(self.temp_dir.name) / "data.json"
        write_dataset(self.dataset, self.data_path, "standard")
        self.loaded = load_dataset(self.data_path)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_outer_scores_match_independent_reference(self) -> None:
        nested = run_nested_validation(
            self.loaded["X"], self.loaded["feature_names"], self.config
        )
        reference = reference_outer_scores(
            self.loaded["X"], self.loaded["feature_names"], self.config
        )
        main_by_key = {
            entry["combo_key"]: entry for entry in nested["combo_table"]
        }
        self.assertEqual(
            len(reference["combo_table"]), len(main_by_key)
        )
        for reference_entry in reference["combo_table"]:
            subset = reference_entry["feature_set"]
            key = f"k={reference_entry['k']}|features={','.join(subset)}"
            main_entry = main_by_key[key]
            np.testing.assert_allclose(
                main_entry["outer_scores"],
                reference_entry["outer_scores"],
                rtol=1e-12,
                atol=1e-12,
            )
            self.assertEqual(
                main_entry["outer_penalized"],
                reference_entry["outer_penalized"],
            )

        for fold_id, fingerprint in reference["outer_fingerprints"].items():
            self.assertEqual(
                fingerprint,
                nested["outer_folds"][fold_id]["split_fingerprint"],
            )

    def test_held_out_samples_never_enter_inner_selection(self) -> None:
        nested = run_nested_validation(
            self.loaded["X"], self.loaded["feature_names"], self.config
        )
        audit = nested["leakage_audit"]
        self.assertFalse(audit["any_held_out_in_inner_train"])
        self.assertFalse(audit["any_held_out_in_inner_validation"])
        self.assertGreater(audit["events_checked"], 0)

        # Independently check index disjointness from recorded inner folds.
        for record in nested["inner_records"]:
            outer_fold = nested["outer_folds"][record["outer_fold"]]
            held_out = set(outer_fold["test_indices"])
            self.assertFalse(
                held_out.intersection(record["inner_train_indices"])
            )
            self.assertFalse(
                held_out.intersection(record["inner_validation_indices"])
            )

    def test_same_outer_split_for_every_combination(self) -> None:
        nested = run_nested_validation(
            self.loaded["X"], self.loaded["feature_names"], self.config
        )
        for fold_index, fold in enumerate(nested["outer_folds"]):
            fingerprints = {
                entry["outer_fingerprints"][fold_index]
                for entry in nested["combo_table"]
            }
            self.assertEqual(fingerprints, {fold["split_fingerprint"]})

    def test_direct_and_adjudication_outputs_are_complete(self) -> None:
        nested = run_nested_validation(
            self.loaded["X"], self.loaded["feature_names"], self.config
        )
        direct = run_direct_selection(
            self.loaded["X"], self.loaded["feature_names"], self.config
        )
        decision = adjudicate(nested, self.config)
        self.assertTrue(decision["ranking"])
        self.assertEqual(
            decision["ranking"][0]["combo_key"],
            decision["selected_combo_key"],
        )
        self.assertTrue(direct["winner"]["internal_score"] <= 1.0)

    def test_repeated_run_is_byte_identical(self) -> None:
        from soil_ncv.pipeline import run_pipeline

        with tempfile.TemporaryDirectory() as project_dir:
            first = run_pipeline(self.config, project_dir)
            first_bytes = {
                path: Path(path).read_bytes()
                for path in first["paths"].values()
            }
            second = run_pipeline(self.config, project_dir)
            second_bytes = {
                path: Path(path).read_bytes()
                for path in second["paths"].values()
            }
            self.assertEqual(first_bytes.keys(), second_bytes.keys())
            for path, payload in first_bytes.items():
                self.assertEqual(payload, second_bytes[path], msg=path)

    def test_results_json_is_serializable(self) -> None:
        nested = run_nested_validation(
            self.loaded["X"], self.loaded["feature_names"], self.config
        )
        json.dumps(nested, sort_keys=True)


if __name__ == "__main__":
    unittest.main()
