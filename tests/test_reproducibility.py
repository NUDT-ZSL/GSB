from __future__ import annotations

import hashlib
import tempfile
import unittest
from pathlib import Path

from transparent_hull.samplegen import generate_bundle


ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "scene_four_layers"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class ReproducibilityTests(unittest.TestCase):
    def test_fixed_seed_regeneration_matches_committed_sample(self):
        with tempfile.TemporaryDirectory() as tmp:
            generated = generate_bundle(
                Path(tmp) / "scene",
                seed=20261206,
                layer_count=4,
            )
            for name in (
                "scene.npz",
                "background_cabin.npy",
                "weld_image.npy",
                "metadata.json",
                "measurements.csv",
                "cabins.json",
                "sphere_shell_reference.csv",
            ):
                self.assertEqual(
                    sha256(generated / name),
                    sha256(DATA / name),
                    f"non-deterministic sample file: {name}",
                )


if __name__ == "__main__":
    unittest.main()
