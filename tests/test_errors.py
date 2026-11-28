from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

import numpy as np

from taa_lab.errors import TaaError
from taa_lab.scene import load_scene

from tests.helpers import clone_scene, generated_scene


class BoundaryErrorTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp = tempfile.TemporaryDirectory(prefix="taa-error-test-")
        cls.root = Path(cls.temp.name)
        cls.template = generated_scene(cls.root, frame_count=3)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp.cleanup()

    def _copy(self, name: str) -> Path:
        target = self.root / name
        return clone_scene(self.template, target)

    def test_missing_frame(self) -> None:
        scene_root = self._copy("missing")
        shutil.rmtree(scene_root / "frames" / "000001")
        with self.assertRaises(TaaError) as raised:
            load_scene(scene_root).load_frame(1)
        self.assertEqual(raised.exception.code, "E_MISSING_FRAME")
        self.assertEqual(raised.exception.frame, 1)

    def test_all_zero_depth(self) -> None:
        scene_root = self._copy("zero")
        path = scene_root / "frames" / "000001" / "depth.npy"
        np.save(path, np.zeros_like(np.load(path)))
        with self.assertRaises(TaaError) as raised:
            load_scene(scene_root).load_frame(1)
        self.assertEqual(raised.exception.code, "E_DEPTH_ZERO")
        self.assertEqual(raised.exception.path, str(path))

    def test_invalid_depth(self) -> None:
        scene_root = self._copy("invalid")
        path = scene_root / "frames" / "000001" / "depth.npy"
        depth = np.load(path)
        depth[2, 3] = np.nan
        np.save(path, depth)
        with self.assertRaises(TaaError) as raised:
            load_scene(scene_root).load_frame(1)
        self.assertEqual(raised.exception.code, "E_DEPTH_INVALID")
        self.assertEqual((raised.exception.row, raised.exception.col), (2, 3))

    def test_history_resolution(self) -> None:
        scene_root = self._copy("history")
        path = scene_root / "frames" / "000001" / "history_color.npy"
        np.save(path, np.zeros((3, 4, 3), dtype=np.float32))
        with self.assertRaises(TaaError) as raised:
            load_scene(scene_root).load_frame(1)
        self.assertEqual(raised.exception.code, "E_HISTORY_SIZE")

    def test_motion_out_of_range(self) -> None:
        scene_root = self._copy("motion")
        scene = load_scene(scene_root)
        path = scene_root / "frames" / "000001" / "motion_vectors.npy"
        motion = np.zeros((scene.height, scene.width, 2), dtype=np.float32)
        motion[4, 5] = [10000.0, 0.0]
        np.save(path, motion)
        with self.assertRaises(TaaError) as raised:
            load_scene(scene_root).load_frame(1)
        self.assertEqual(raised.exception.code, "E_MOTION_OUT_OF_RANGE")
        self.assertEqual((raised.exception.row, raised.exception.col), (4, 5))


if __name__ == "__main__":
    unittest.main()

