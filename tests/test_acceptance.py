"""Self-contained acceptance tests for the offline facial pipeline."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run_command(*arguments: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    process = subprocess.run(
        [sys.executable, "-m", "facepipe", *arguments],
        cwd=ROOT,
        text=True,
        capture_output=True,
    )
    if check and process.returncode != 0:
        raise AssertionError(
            f"command failed ({process.returncode}):\nstdout={process.stdout}\nstderr={process.stderr}"
        )
    return process


class AcceptanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temporary = tempfile.TemporaryDirectory(prefix="facepipe-test-")
        cls.work = Path(cls.temporary.name)
        cls.sample = cls.work / "sample"
        run_command(
            "generate-sample",
            "--output-dir",
            str(cls.sample),
            "--seed",
            "20261204",
            "--frame-shift",
            "0.04",
        )
        cls.run_a = cls.work / "run_a"
        cls.run_b = cls.work / "run_b"
        run_command("run", "--sample-dir", str(cls.sample), "--output-dir", str(cls.run_a))
        run_command("run", "--sample-dir", str(cls.sample), "--output-dir", str(cls.run_b))

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temporary.cleanup()

    def test_truth_recall_and_correction_clear(self) -> None:
        truth = json.loads((self.sample / "truth.json").read_text(encoding="utf-8"))
        report = json.loads((self.run_a / "report.json").read_text(encoding="utf-8"))
        flagged_overshoot = {
            frame["frame"]
            for frame in report["frames"]
            if frame["raw"]["violation_count"] > 0
        }
        flagged_intersection = {
            frame["frame"]
            for frame in report["frames"]
            if frame["raw"]["triangle_pair_count"] > 0
        }
        expected_overshoot = set(truth["overshoot_frames"])
        expected_intersection = set(truth["intersection_frames"])
        self.assertGreater(len(expected_overshoot), 0)
        self.assertGreater(len(expected_intersection), 0)
        self.assertEqual(expected_overshoot.intersection(flagged_overshoot), expected_overshoot)
        self.assertEqual(
            expected_intersection.intersection(flagged_intersection), expected_intersection
        )
        self.assertTrue(report["summary"]["all_joints_legal_after_correction"])
        self.assertTrue(report["summary"]["all_intersections_clear_after_correction"])
        self.assertTrue(report["summary"]["envelope_within_tolerance"])
        self.assertEqual(report["summary"]["stubborn_frame_count"], 0)
        self.assertTrue(report["summary"]["binary_header_consistent"])
        self.assertTrue(report["summary"]["ok"])

    def test_binary_readback_and_checksum(self) -> None:
        sys.path.insert(0, str(ROOT))
        from facepipe.animation import MAGIC, HEADER_SIZE, read_animation

        readback = read_animation(self.run_a / "animation.bin")
        self.assertEqual(readback.checks["magic"], MAGIC.decode("ascii"))
        self.assertEqual(readback.checks["header_size"], HEADER_SIZE)
        self.assertEqual(
            readback.checks["declared_frame_count"],
            readback.checks["actual_frame_count"],
        )
        self.assertEqual(
            readback.checks["declared_joint_count"],
            readback.checks["actual_joint_count"],
        )
        self.assertEqual(
            readback.checks["declared_sample_vertex_count"],
            readback.checks["actual_sample_vertex_count"],
        )
        self.assertEqual(
            readback.checks["declared_checksum"], readback.checks["actual_checksum"]
        )
        self.assertEqual(
            readback.checks["declared_payload_bytes"],
            readback.checks["actual_payload_bytes"],
        )

    def test_byte_for_byte_determinism(self) -> None:
        names = sorted(path.name for path in self.run_a.iterdir() if path.is_file())
        self.assertEqual(
            names, sorted(path.name for path in self.run_b.iterdir() if path.is_file())
        )
        for name in names:
            hash_a = hashlib.sha256((self.run_a / name).read_bytes()).hexdigest()
            hash_b = hashlib.sha256((self.run_b / name).read_bytes()).hexdigest()
            self.assertEqual(hash_a, hash_b, f"non-deterministic output: {name}")

    def test_missing_input_uses_e_input(self) -> None:
        missing_sample = self.work / "does-not-exist"
        process = run_command(
            "run",
            "--sample-dir",
            str(missing_sample),
            "--output-dir",
            str(self.work / "bad-output"),
            check=False,
        )
        self.assertEqual(process.returncode, 2)
        payload = json.loads(process.stderr)
        self.assertEqual(payload["code"], "E_INPUT")
        self.assertIn("missing", payload)

    def test_missing_audio_track_uses_e_input(self) -> None:
        broken_sample = self.work / "broken-audio"
        shutil.copytree(self.sample, broken_sample)
        (broken_sample / "audio" / "laugh.wav").unlink()
        process = run_command(
            "run",
            "--sample-dir",
            str(broken_sample),
            "--output-dir",
            str(self.work / "broken-audio-output"),
            check=False,
        )
        self.assertEqual(process.returncode, 2)
        payload = json.loads(process.stderr)
        self.assertEqual(payload["code"], "E_INPUT")
        self.assertTrue(any("laugh.wav" in path for path in payload["missing"]))

    def test_unknown_bind_axis_uses_e_bind(self) -> None:
        broken_sample = self.work / "broken-bind"
        shutil.copytree(self.sample, broken_sample)
        constraints_path = broken_sample / "bind_constraints.json"
        constraints = json.loads(constraints_path.read_text(encoding="utf-8"))
        jaw_limits = constraints["joint_limits"]["jaw"]
        jaw_limits["w"] = jaw_limits.pop("x")
        constraints_path.write_text(
            json.dumps(constraints, ensure_ascii=False, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        process = run_command(
            "run",
            "--sample-dir",
            str(broken_sample),
            "--output-dir",
            str(self.work / "broken-output"),
            check=False,
        )
        self.assertEqual(process.returncode, 3)
        payload = json.loads(process.stderr)
        self.assertEqual(payload["code"], "E_BIND")
        self.assertIn("joint_limits.jaw.w", payload["entry"])


if __name__ == "__main__":
    unittest.main()
