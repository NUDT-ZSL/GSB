from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from taa_lab.generator import generate_scene

from tests.helpers import deep_copy, small_config


class GeneratorDeterminismTest(unittest.TestCase):
    def test_same_seed_is_identical_and_new_seed_changes_content(self) -> None:
        with tempfile.TemporaryDirectory(prefix="taa-generator-test-") as temporary:
            root = Path(temporary)
            config = small_config(frame_count=3)
            first = generate_scene(config, root / "first")
            second = generate_scene(config, root / "second")
            first_signature = json.loads(
                (first / "scene_manifest.json").read_text(encoding="utf-8")
            )["scene_signature"]
            second_signature = json.loads(
                (second / "scene_manifest.json").read_text(encoding="utf-8")
            )["scene_signature"]
            self.assertEqual(first_signature, second_signature)
            np.testing.assert_array_equal(
                np.load(first / "frames" / "000001" / "color.npy"),
                np.load(second / "frames" / "000001" / "color.npy"),
            )

            changed_config = deep_copy(config)
            changed_config["seed"] = int(config["seed"]) + 1
            changed = generate_scene(changed_config, root / "changed")
            changed_signature = json.loads(
                (changed / "scene_manifest.json").read_text(encoding="utf-8")
            )["scene_signature"]
            self.assertNotEqual(first_signature, changed_signature)
            self.assertGreater(
                float(
                    np.max(
                        np.abs(
                            np.load(first / "frames" / "000001" / "color.npy")
                            - np.load(changed / "frames" / "000001" / "color.npy")
                        )
                    )
                ),
                1e-4,
            )


if __name__ == "__main__":
    unittest.main()
