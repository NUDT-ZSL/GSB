from __future__ import annotations

import hashlib
import tempfile
import unittest
from pathlib import Path

from pottery_nmf.generator import GeneratorConfig, generate_dataset


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class GeneratorTests(unittest.TestCase):
    def test_same_seed_produces_identical_input_files(self) -> None:
        config = GeneratorConfig(
            seed=12345,
            n_artifacts=48,
            n_types=4,
            layers=("L1", "L2", "L3"),
            missing_rate=0.08,
            outlier_rate=0.03,
        )
        with tempfile.TemporaryDirectory() as first_dir, tempfile.TemporaryDirectory() as second_dir:
            generate_dataset(first_dir, config)
            generate_dataset(second_dir, config)
            names = [
                "measurements.csv",
                "cooccurrence.csv",
                "labels.csv",
                "generation_metadata.json",
                "dataset_manifest.json",
            ]
            first = {name: _digest(Path(first_dir) / name) for name in names}
            second = {name: _digest(Path(second_dir) / name) for name in names}
            self.assertEqual(first, second)

    def test_generated_files_contain_expected_structure(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            result = generate_dataset(
                directory,
                GeneratorConfig(
                    seed=77,
                    n_artifacts=40,
                    n_types=4,
                    layers=("L1", "L2", "L3"),
                ),
            )
            self.assertEqual(result["n_artifacts"], 40)
            self.assertGreater(result["missing_cells"], 0)
            self.assertGreater(result["outlier_cells"], 0)
            self.assertTrue((Path(directory) / "labels.csv").exists())


if __name__ == "__main__":
    unittest.main()
