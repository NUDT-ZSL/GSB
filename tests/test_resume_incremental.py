from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

from taa_lab.config import SNAPSHOT_VERSION
from taa_lab.incremental import run_incremental
from taa_lab.runner import run_scene
from taa_lab.scene import load_scene
from taa_lab.snapshot import SnapshotStore, config_hash

from tests.helpers import generated_scene, local_change


class ResumeAndIncrementalTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp = tempfile.TemporaryDirectory(prefix="taa-resume-test-")
        cls.root = Path(cls.temp.name)
        cls.scene_root = generated_scene(cls.root, frame_count=6)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp.cleanup()

    def test_force_kill_resume_matches_full(self) -> None:
        resumed = self.root / "resumed"
        full = self.root / "full"
        env = dict(os.environ)
        env["TAA_KILL_AFTER_COMMIT"] = "1"
        command = [
            sys.executable,
            "-m",
            "taa_lab",
            "run",
            "--scene",
            str(self.scene_root),
            "--out",
            str(resumed),
            "--quiet",
        ]
        killed = subprocess.run(command, env=env, cwd=Path(__file__).resolve().parents[1])
        self.assertEqual(killed.returncode, 137)
        run_scene(self.scene_root, resumed)
        run_scene(self.scene_root, full, resume=False)
        for frame in range(6):
            name = f"{frame:06d}"
            first = np.load(resumed / "frames" / name / "final_color.npy")
            second = np.load(full / "frames" / name / "final_color.npy")
            np.testing.assert_array_equal(first, second)

    def test_incremental_is_local_and_exact(self) -> None:
        baseline = self.root / "incremental-baseline"
        output = self.root / "incremental"
        run_scene(self.scene_root, baseline, resume=False)
        report = run_incremental(
            self.scene_root,
            baseline,
            local_change(),
            output,
        )
        self.assertTrue(report["pass"])
        self.assertTrue(report["not_full_recompute"])
        self.assertLess(report["recomputed_frame_count"], 6)
        self.assertEqual(report["direct_changed_frames"], [2])
        self.assertEqual(report["recomputed_interval"], [2, 4])
        self.assertTrue(report["pixel_comparison"]["all_frames_pixel_exact"])

    def test_snapshot_version_change_is_rejected(self) -> None:
        scene = load_scene(self.scene_root)
        output = self.root / "versioned"
        run_scene(self.scene_root, output, resume=False)
        manifest_path = output / "snapshot" / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["snapshot_version"] = SNAPSHOT_VERSION + 999
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        store = SnapshotStore(output, scene.signature, config_hash(scene.config))
        recovery = store.open()
        self.assertEqual(recovery["status"], "invalidated")
        self.assertEqual(store.next_frame, 0)
        self.assertTrue((output / "snapshot_invalidation.json").exists())

    def test_uncommitted_frame_directory_is_discarded(self) -> None:
        scene = load_scene(self.scene_root)
        output = self.root / "half-commit"
        run_scene(self.scene_root, output, resume=False)
        extra = output / "snapshot" / "frames" / "000099"
        extra.mkdir(parents=True)
        (extra / "final_color.npy").write_bytes(b"not-a-committed-frame")
        store = SnapshotStore(output, scene.signature, config_hash(scene.config))
        recovery = store.open()
        self.assertEqual(recovery["status"], "resumed")
        self.assertEqual(store.next_frame, 6)
        self.assertFalse(extra.exists())

    def test_incremental_force_kill_resumes_from_committed_local_frame(self) -> None:
        baseline = self.root / "incremental-kill-baseline"
        output = self.root / "incremental-kill"
        change_path = self.root / "incremental-change.json"
        change_path.write_text(json.dumps(local_change()), encoding="utf-8")
        run_scene(self.scene_root, baseline, resume=False)
        env = dict(os.environ)
        env["TAA_KILL_AFTER_INCREMENTAL_FRAME"] = "2"
        command = [
            sys.executable,
            "-m",
            "taa_lab",
            "incremental",
            "--scene",
            str(self.scene_root),
            "--run",
            str(baseline),
            "--change",
            str(change_path),
            "--out",
            str(output),
            "--quiet",
        ]
        killed = subprocess.run(command, env=env, cwd=Path(__file__).resolve().parents[1])
        self.assertEqual(killed.returncode, 137)
        state = json.loads((output / "incremental_manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(state["next_frame"], 3)
        report = run_incremental(self.scene_root, baseline, local_change(), output)
        self.assertTrue(report["pass"])
        self.assertEqual(report["processed_this_run"], [3, 4])
        self.assertTrue(report["pixel_comparison"]["all_frames_pixel_exact"])


if __name__ == "__main__":
    unittest.main()
