from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def run_cli(*arguments: str, cwd: Path) -> subprocess.CompletedProcess:
    environment = dict(os.environ)
    environment["PYTHONPATH"] = str(ROOT)
    environment["PV_THERMAL_FORCE_ASCII"] = "1"
    return subprocess.run(
        [sys.executable, str(ROOT / "main.py"), *arguments],
        cwd=cwd,
        env=environment,
        text=True,
        capture_output=True,
        timeout=30,
    )


class CliAnomalyTests(unittest.TestCase):
    def _common(self, directory: Path) -> list[str]:
        return [
            "run",
            "--seed",
            "77",
            "--components",
            "PV-01,PV-02,PV-03",
            "--frames",
            "1",
            "--width",
            "48",
            "--height",
            "40",
            "--db",
            str(directory / "inspection.db"),
        ]

    def test_zero_frame_exits_zero(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            arguments = self._common(temp) + [
                "--anomaly",
                "zero-frame",
                "--anomaly-component",
                "PV-02",
                "--batch",
                "ZERO",
            ]
            result = run_cli(*arguments, cwd=temp)
            self.assertEqual(result.returncode, 0, result.stderr)
            payload = json.loads(result.stdout)
            self.assertEqual(payload["validation"]["zero_frames"], {"PV-02": 1})
            self.assertTrue((temp / "inspection.db").exists())

    def test_gain_overflow_exits_two(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            arguments = self._common(temp) + [
                "--anomaly",
                "gain-overflow",
                "--anomaly-component",
                "PV-01",
                "--batch",
                "GAIN",
            ]
            result = run_cli(*arguments, cwd=temp)
            self.assertEqual(result.returncode, 2)
            self.assertIn("E_GAIN", result.stderr)
            self.assertIn("PV-01", result.stderr)

    def test_shadow_mismatch_exits_three(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            arguments = self._common(temp) + [
                "--anomaly",
                "shadow-mismatch",
                "--anomaly-component",
                "PV-03",
                "--batch",
                "SHADOW",
            ]
            result = run_cli(*arguments, cwd=temp)
            self.assertEqual(result.returncode, 3)
            self.assertIn("E_SHADOW", result.stderr)
            self.assertIn("PV-03", result.stderr)

    def test_ascii_view_in_headless_mode(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            result = run_cli(
                "view",
                "--seed",
                "77",
                "--components",
                "PV-01",
                "--frames",
                "1",
                "--width",
                "48",
                "--height",
                "40",
                "--ascii",
                cwd=temp,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            for marker in (
                "RAW TEMPERATURE",
                "GAIN FIELD",
                "SHADOW MASK",
                "DE-SHADOWED TEMPERATURE",
                "SHADOW DEVIATION PIXELS",
            ):
                self.assertIn(marker, result.stdout)


if __name__ == "__main__":
    unittest.main()
