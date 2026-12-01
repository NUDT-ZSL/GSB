from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from soil_ncv.generator import generate_dataset, serialize_records, write_dataset
from soil_ncv.loader import load_dataset


class GeneratorLoaderTest(unittest.TestCase):
    def test_deterministic_records(self) -> None:
        first = generate_dataset(seed=123, n_points=12, n_groups=3)
        second = generate_dataset(seed=123, n_points=12, n_groups=3)
        self.assertEqual(
            serialize_records(first, "standard"),
            serialize_records(second, "standard"),
        )
        self.assertEqual(len(first["points"]), 12)
        groups = [point["latent_group"] for point in first["points"]]
        self.assertEqual(sorted(set(groups)), [0, 1, 2])
        for point in first["points"]:
            self.assertEqual(len(point["horizons"]), 3)
            for horizon in point["horizons"]:
                self.assertIn("horizon_description", horizon)
                for feature in (
                    "sand",
                    "clay",
                    "organic_matter",
                    "ph",
                    "moisture",
                ):
                    self.assertIn(feature, horizon)

    def test_scale_equivalence_after_loading(self) -> None:
        dataset = generate_dataset(seed=77, n_points=10, n_groups=2)
        with tempfile.TemporaryDirectory() as tmp:
            standard_path = Path(tmp) / "standard.json"
            permille_path = Path(tmp) / "permille.json"
            write_dataset(dataset, standard_path, "standard")
            write_dataset(dataset, permille_path, "permille")

            standard = load_dataset(standard_path)
            permille = load_dataset(permille_path)
            self.assertEqual(standard["point_ids"], permille["point_ids"])
            np.testing.assert_allclose(
                standard["X"], permille["X"], rtol=1e-9, atol=1e-9
            )
            np.testing.assert_array_equal(
                standard["latent_groups"], permille["latent_groups"]
            )

            standard_payload = json.loads(standard_path.read_text("utf-8"))
            permille_payload = json.loads(permille_path.read_text("utf-8"))
            self.assertIn("sand_pct", standard_payload["records"][0])
            self.assertIn("sand_permille", permille_payload["records"][0])
            self.assertIn("organic_matter_mgkg", permille_payload["records"][0])

    def test_point_aggregation_uses_horizon_mean(self) -> None:
        dataset = generate_dataset(seed=5, n_points=4, n_groups=2)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "data.json"
            write_dataset(dataset, path, "standard")
            loaded = load_dataset(path)
            point = dataset["points"][0]
            expected_sand = float(
                np.mean([horizon["sand"] for horizon in point["horizons"]])
            )
            self.assertAlmostEqual(loaded["X"][0, 0], expected_sand, places=9)


if __name__ == "__main__":
    unittest.main()
