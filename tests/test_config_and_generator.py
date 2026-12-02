from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import numpy as np

from petro_connectivity.config import load_config, validate_config
from petro_connectivity.errors import PetroError
from petro_connectivity.generator import generate_sample


ROOT = Path(__file__).resolve().parent.parent


class ConfigValidationTests(unittest.TestCase):
    def test_width_out_of_range_reports_field(self) -> None:
        payload = {
            "sample_id": "EDGE",
            "width": 32,
            "height": 320,
            "seed": 1,
            "noise_density": 0.01,
            "throat_width": 7,
            "injection_gaps": [],
        }
        with self.assertRaises(PetroError) as context:
            validate_config(payload)
        error = context.exception
        self.assertEqual(error.code, "E_PARAM")
        self.assertEqual(error.field_name, "width")

    def test_bad_noise_density_reports_field(self) -> None:
        payload = {
            "sample_id": "EDGE",
            "width": 480,
            "height": 320,
            "seed": 1,
            "noise_density": 0.3,
            "throat_width": 7,
            "injection_gaps": [],
        }
        with self.assertRaises(PetroError) as context:
            validate_config(payload)
        error = context.exception
        self.assertEqual(error.code, "E_PARAM")
        self.assertEqual(error.field_name, "noise_density")

    def test_even_se_scale_reports_e_se_interval(self) -> None:
        payload = {
            "sample_id": "EDGE",
            "width": 480,
            "height": 320,
            "seed": 1,
            "noise_density": 0.01,
            "throat_width": 7,
            "se_scale": 4,
            "injection_gaps": [],
        }
        with self.assertRaises(PetroError) as context:
            validate_config(payload)
        error = context.exception
        self.assertEqual(error.code, "E_SE")
        self.assertEqual(error.field_name, "se_scale")
        self.assertEqual(error.allowed["min"], 3)
        self.assertEqual(error.allowed["max"], 15)
        self.assertTrue(error.allowed["odd"])

    def test_unknown_gap_throat_reports_nested_field(self) -> None:
        payload = {
            "sample_id": "EDGE",
            "width": 480,
            "height": 320,
            "seed": 1,
            "noise_density": 0.01,
            "throat_width": 7,
            "injection_gaps": [
                {
                    "gap_id": "G",
                    "throat_id": "TX",
                    "center_fraction": 0.5,
                    "length_px": 8,
                }
            ],
        }
        with self.assertRaises(PetroError) as context:
            validate_config(payload)
        error = context.exception
        self.assertEqual(error.code, "E_PARAM")
        self.assertEqual(error.field_name, "injection_gaps[0].throat_id")


class GeneratorDeterminismTests(unittest.TestCase):
    def test_same_seed_is_reproducible(self) -> None:
        config = load_config(ROOT / "configs" / "default_sample.json")
        with tempfile.TemporaryDirectory() as temp_a, tempfile.TemporaryDirectory() as temp_b:
            result_a = generate_sample(config, Path(temp_a))
            result_b = generate_sample(config, Path(temp_b))
            self.assertEqual(
                result_a.manifest["fingerprint"], result_b.manifest["fingerprint"]
            )
            np.testing.assert_array_equal(result_a.mask, result_b.mask)
            np.testing.assert_array_equal(
                result_a.truth_structural_mask, result_b.truth_structural_mask
            )
            self.assertEqual(
                result_a.connections["expected_route_count"],
                len(result_a.connections["routes"]),
            )

    def test_different_seed_changes_content(self) -> None:
        payload = load_config(
            ROOT / "configs" / "default_sample.json"
        ).to_dict()
        payload["seed"] = 17
        config_a = load_config(ROOT / "configs" / "default_sample.json")
        config_b = validate_config(payload)
        with tempfile.TemporaryDirectory() as temp_a, tempfile.TemporaryDirectory() as temp_b:
            result_a = generate_sample(config_a, Path(temp_a))
            result_b = generate_sample(config_b, Path(temp_b))
            self.assertNotEqual(
                result_a.manifest["fingerprint"], result_b.manifest["fingerprint"]
            )


if __name__ == "__main__":
    unittest.main()
