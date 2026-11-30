from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class CliTests(unittest.TestCase):
    def _run(self, config: dict[str, object], data: object) -> tuple[subprocess.CompletedProcess[str], Path]:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        directory = Path(temporary.name)
        data_path = directory / "data.json"
        config_path = directory / "config.json"
        output_path = directory / "report.json"
        data_path.write_text(json.dumps(data, allow_nan=True), encoding="utf-8")
        config["data_file"] = str(data_path)
        config_path.write_text(json.dumps(config), encoding="utf-8")
        completed = subprocess.run(
            [
                sys.executable,
                "-m",
                "topk_nucleus",
                "--config",
                str(config_path),
                "--output",
                str(output_path),
                "--no-benchmark",
            ],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
        )
        return completed, output_path

    def test_invalid_inputs_return_same_code_in_json_and_stderr(self) -> None:
        base_config: dict[str, object] = {
            "k": 2,
            "p": 0.9,
            "block_sizes": [2],
            "seed": 3,
            "precision": "fp32",
            "tolerance": 1e-9,
        }
        cases = [
            (
                {**base_config, "k": 4},
                {"steps": [{"logits": [1.0, 2.0]}]},
                "E_TOPK_K_OUT_OF_RANGE",
            ),
            (
                {**base_config, "p": 0.0},
                {"steps": [{"logits": [1.0, 2.0]}]},
                "E_NUCLEUS_P_OUT_OF_RANGE",
            ),
            (
                {**base_config, "p": float("nan")},
                {"steps": [{"logits": [1.0, 2.0]}]},
                "E_NUCLEUS_P_OUT_OF_RANGE",
            ),
            (
                {**base_config, "block_sizes": [0]},
                {"steps": [{"logits": [1.0, 2.0]}]},
                "E_BLOCK_SIZE_INVALID",
            ),
            (
                base_config,
                {"steps": [{"logits": [1.0, float("nan")]}]},
                "E_LOGITS_NON_FINITE",
            ),
            (
                base_config,
                {"steps": [{"logits": [float("inf"), 2.0]}]},
                "E_LOGITS_NON_FINITE",
            ),
        ]
        for config, data, expected_code in cases:
            with self.subTest(code=expected_code, config=config, data=data):
                completed, output_path = self._run(dict(config), data)
                self.assertEqual(completed.returncode, 2)
                report = json.loads(output_path.read_text(encoding="utf-8"))
                stderr = json.loads(completed.stderr.strip())
                self.assertEqual(report["status"], "error")
                self.assertEqual(report["error"]["code"], expected_code)
                self.assertEqual(stderr["error"]["code"], expected_code)

    def test_empty_nucleus_sample_passes_end_to_end(self) -> None:
        config = {
            "k": 2,
            "p": 0.8,
            "block_sizes": [1, 2, 5],
            "seed": 11,
            "precision": "bf16",
            "tolerance": 1e-9,
        }
        completed, output_path = self._run(
            config,
            {"steps": [{"step_id": 99, "logits": [4.0, 2.0, 1.0, -1.0]}]},
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        report = json.loads(output_path.read_text(encoding="utf-8"))
        self.assertEqual(report["status"], "ok")
        self.assertTrue(report["validation"]["passed"])


if __name__ == "__main__":
    unittest.main()
