from __future__ import annotations

import tempfile
import unittest
import hashlib
from pathlib import Path

import numpy as np

from ceramic_workbench.generator import generate_sample, save_generated_sample
from ceramic_workbench.io import load_generated_workspace


class GeneratorTests(unittest.TestCase):
    def test_same_seed_is_identical(self) -> None:
        first = generate_sample(2026)
        second = generate_sample(2026)
        for name in ("warm", "cool", "neutral"):
            np.testing.assert_array_equal(first.images_srgb[name], second.images_srgb[name])
            np.testing.assert_array_equal(first.diffuse_linear[name], second.diffuse_linear[name])
            np.testing.assert_array_equal(first.specular_linear[name], second.specular_linear[name])
        np.testing.assert_array_equal(first.object_mask, second.object_mask)
        np.testing.assert_array_equal(first.region_mask, second.region_mask)
        np.testing.assert_array_equal(first.thickness_proxy, second.thickness_proxy)
        self.assertEqual(first.manifest["hashes"], second.manifest["hashes"])

    def test_different_seed_changes_noise(self) -> None:
        first = generate_sample(1)
        second = generate_sample(2)
        self.assertFalse(np.array_equal(first.images_srgb["warm"], second.images_srgb["warm"]))

    def test_truth_is_independent_and_workspace_roundtrip(self) -> None:
        sample = generate_sample(42)
        self.assertTrue(sample.manifest["truth"]["analysis_independent"])
        with tempfile.TemporaryDirectory() as temp_dir:
            root = save_generated_sample(sample, Path(temp_dir) / "sample")
            workspace = load_generated_workspace(root)
            self.assertEqual(workspace.sample_id, sample.sample_id)
            self.assertEqual(workspace.seed, 42)
            for name in ("warm", "cool", "neutral"):
                np.testing.assert_array_equal(workspace.images[name], sample.images_srgb[name])
            np.testing.assert_array_equal(workspace.region_mask, sample.region_mask)
            self.assertEqual(set(workspace.recipes), {1, 2, 3, 4, 5, 6})

    def test_same_seed_is_byte_identical_on_disk(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            left = save_generated_sample(generate_sample(77), Path(temp_dir) / "left")
            right = save_generated_sample(generate_sample(77), Path(temp_dir) / "right")

            def digest_tree(root: Path) -> dict[str, str]:
                return {
                    str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
                    for path in sorted(root.rglob("*"))
                    if path.is_file()
                }

            self.assertEqual(digest_tree(left), digest_tree(right))


if __name__ == "__main__":
    unittest.main()

