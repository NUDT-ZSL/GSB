"""Acceptance tests for deterministic generation, inspection and error codes."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]


def run_cli(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, *arguments],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
    )


def payload(result: subprocess.CompletedProcess[str]) -> dict:
    lines = [line for line in result.stdout.splitlines() if line.strip()]
    return json.loads(lines[-1])


class GeneratorTests(unittest.TestCase):
    def test_same_seed_is_byte_identical(self) -> None:
        from gsb.generator import generate_dataset, load_generator_config

        config = load_generator_config(ROOT / "config" / "generate.json")
        with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
            generate_dataset(config, first)
            generate_dataset(config, second)
            for roll in config["rolls"]:
                roll_id = roll["roll_id"]
                for filename in (
                    "fabric.npy",
                    "fabric.png",
                    "truth_mask.npy",
                    "truth_mask.png",
                    "truth_metadata.json",
                    "meters.json",
                    "roll.json",
                ):
                    first_bytes = (Path(first) / roll_id / filename).read_bytes()
                    second_bytes = (Path(second) / roll_id / filename).read_bytes()
                    self.assertEqual(
                        first_bytes,
                        second_bytes,
                        f"{roll_id}/{filename} 在相同种子下不一致",
                    )


class EndToEndTests(unittest.TestCase):
    def test_roll_metrics_repeatability_and_lookup(self) -> None:
        with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
            first_run = run_cli(
                "analyze.py",
                "--roll-dir",
                "data/rolls/roll_001",
                "--config",
                "config/analysis.json",
                "--output",
                first,
                "--repeat-check",
            )
            self.assertEqual(first_run.returncode, 0, first_run.stdout + first_run.stderr)
            second_run = run_cli(
                "analyze.py",
                "--roll-dir",
                "data/rolls/roll_001",
                "--config",
                "config/analysis.json",
                "--output",
                second,
                "--repeat-check",
            )
            self.assertEqual(second_run.returncode, 0, second_run.stdout + second_run.stderr)

            first_files = Path(first) / "roll_001"
            second_files = Path(second) / "roll_001"
            for filename in (
                "anomaly_mask.npy",
                "anomaly_mask.png",
                "regions.json",
                "metrics.json",
                "parameter_snapshot.json",
                "residual_heatmap.npy",
                "block_baseline.npy",
                "normalized_texture_features.npy",
            ):
                self.assertEqual(
                    (first_files / filename).read_bytes(),
                    (second_files / filename).read_bytes(),
                    f"{filename} 重跑不一致",
                )

            metrics_doc = json.loads((first_files / "metrics.json").read_text())
            metrics = metrics_doc["metrics"]
            self.assertGreaterEqual(metrics["defect_recall"], 0.95)
            self.assertGreaterEqual(metrics["broken_end_recall"], 0.95)
            self.assertGreaterEqual(metrics["iou"], 0.40)
            self.assertLessEqual(
                metrics["edge_band"]["false_positive_fraction_of_image"], 0.01
            )

            regions = json.loads((first_files / "regions.json").read_text())
            self.assertEqual(regions["region_count"], 3)
            self.assertEqual(regions["inspection_count"], 3)
            self.assertEqual(
                regions["grade_counts"],
                {"确认": 2, "可疑": 1, "忽略": 0},
            )
            self.assertEqual(
                len(regions["inspection_list"]), regions["inspection_count"]
            )
            for region in regions["inspection_list"]:
                self.assertLessEqual(region["meter_start"], region["meter_end"])

            snapshot = json.loads((first_files / "parameter_snapshot.json").read_text())
            params = snapshot["processing_parameters"]
            self.assertEqual(params["block_height_px"], 24)
            self.assertEqual(params["block_width_px"], 24)
            self.assertEqual(params["lighting_poly_degree"], 2)
            self.assertEqual(params["residual_threshold"], 1.05)
            self.assertEqual(params["dictionary_blocks"], 96)
            self.assertEqual(params["dictionary_blocks_used"], 96)
            self.assertFalse(snapshot["source"]["truth_used_for_detection"])

            lookup = run_cli(
                "-m",
                "gsb.cli",
                "lookup",
                "--result-dir",
                first,
                "--roll-id",
                "roll_001",
                "--meter",
                "3.0",
            )
            self.assertEqual(lookup.returncode, 0, lookup.stdout + lookup.stderr)
            lookup_doc = json.loads(lookup.stdout)
            self.assertEqual(lookup_doc["status"], "ok")
            self.assertGreaterEqual(len(lookup_doc["regions"]), 1)
            self.assertEqual(
                lookup_doc["processing_parameters"]["dictionary_blocks"], 96
            )
            self.assertTrue(
                any(item["region_id"] == "R001" for item in lookup_doc["regions"])
            )

    def test_truth_is_not_used_by_detection(self) -> None:
        from gsb.analysis import analyze_roll, load_roll
        from gsb.config import load_config

        roll = load_roll(ROOT / "data" / "rolls" / "roll_001")
        config = load_config(ROOT / "config" / "analysis.json")
        original = analyze_roll(roll, config)
        roll.truth_mask = np.zeros_like(roll.truth_mask)
        roll.truth_metadata = {"defects": []}
        repeated = analyze_roll(roll, config)
        self.assertEqual(original.signature, repeated.signature)


class ErrorCodeTests(unittest.TestCase):
    def _run_with_config(self, config: dict) -> subprocess.CompletedProcess[str]:
        with tempfile.TemporaryDirectory() as temp:
            config_path = Path(temp) / "analysis.json"
            config_path.write_text(json.dumps(config), encoding="utf-8")
            return run_cli(
                "analyze.py",
                "--roll-dir",
                "data/rolls/roll_001",
                "--config",
                str(config_path),
                "--output",
                str(Path(temp) / "out"),
            )

    def test_missing_config_file_is_e_conf(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            result = run_cli(
                "analyze.py",
                "--roll-dir",
                "data/rolls/roll_001",
                "--config",
                str(Path(temp) / "missing.json"),
                "--output",
                str(Path(temp) / "out"),
            )
        self.assertEqual(result.returncode, 2)
        self.assertEqual(payload(result)["code"], "E_CONF")
        self.assertEqual(payload(result)["field"], "config")

    def test_malformed_or_missing_field_is_e_conf(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            config_path = Path(temp) / "bad.json"
            config_path.write_text("{", encoding="utf-8")
            result = run_cli(
                "analyze.py",
                "--roll-dir",
                "data/rolls/roll_001",
                "--config",
                str(config_path),
                "--output",
                str(Path(temp) / "out"),
            )
            self.assertEqual(result.returncode, 2)
            self.assertEqual(payload(result)["code"], "E_CONF")
            self.assertEqual(payload(result)["field"], "config")

        config = json.loads((ROOT / "config" / "analysis.json").read_text())
        del config["block"]["height"]
        result = self._run_with_config(config)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(payload(result)["code"], "E_CONF")
        self.assertEqual(payload(result)["field"], "block.height")

    def test_out_of_range_and_dictionary_shortage_are_e_para(self) -> None:
        config = json.loads((ROOT / "config" / "analysis.json").read_text())
        config["detection"]["residual_threshold"] = -1.0
        result = self._run_with_config(config)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(payload(result)["code"], "E_PARA")
        self.assertEqual(payload(result)["field"], "detection.residual_threshold")

        config = json.loads((ROOT / "config" / "analysis.json").read_text())
        config["dictionary"]["blocks"] = 1000
        result = self._run_with_config(config)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(payload(result)["code"], "E_PARA")
        self.assertEqual(payload(result)["field"], "dictionary.blocks")

    def test_empty_candidates_is_e_empty_with_roll_id(self) -> None:
        config = json.loads((ROOT / "config" / "analysis.json").read_text())
        config["detection"]["residual_threshold"] = 100.0
        with tempfile.TemporaryDirectory() as temp:
            roll_dir = Path(temp) / "empty_roll"
            roll_dir.mkdir()
            np.save(roll_dir / "fabric.npy", np.full((720, 480), 128, dtype=np.uint8))
            (roll_dir / "meters.json").write_text(
                json.dumps(
                    {
                        "start_meter": 0.0,
                        "end_meter": 9.6,
                        "pixels_per_meter": 75.0,
                        "ticks": [],
                    }
                ),
                encoding="utf-8",
            )
            (roll_dir / "roll.json").write_text(
                json.dumps(
                    {
                        "roll_id": "empty_roll",
                        "image_file": "fabric.npy",
                        "meters_file": "meters.json",
                    }
                ),
                encoding="utf-8",
            )
            config_path = Path(temp) / "analysis.json"
            config_path.write_text(json.dumps(config), encoding="utf-8")
            result = run_cli(
                "analyze.py",
                "--roll-dir",
                str(roll_dir),
                "--config",
                str(config_path),
                "--output",
                str(Path(temp) / "out"),
            )
        self.assertEqual(result.returncode, 3)
        error = payload(result)
        self.assertEqual(error["code"], "E_EMPTY")
        self.assertIn("empty_roll", error["detail"])


if __name__ == "__main__":
    unittest.main()
