from __future__ import annotations

import contextlib
import io
import json
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

from draw_sim.analytics import expected_forced_draws
from draw_sim.cli import main
from draw_sim.model import load_event_pool, resolve_rare_policy
from draw_sim.timeline import render_timeline

ROOT = Path(__file__).resolve().parents[1]


def write_json(path: Path, data: object) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


class SimulatorTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._temp.name)
        self.events_path = self.tmp / "events.json"
        self.events_data = [
            {"id": 1, "name": "普通甲", "weight": 3, "rarity": "common"},
            {"id": 2, "name": "普通乙", "weight": 1, "rarity": "common"},
            {"id": 10, "name": "稀有甲", "weight": 2, "rarity": "rare"},
            {"id": 11, "name": "零权重稀有", "weight": 0, "rarity": "rare"},
            {"id": 99, "name": "零权重普通", "weight": 0, "rarity": "common"},
        ]
        write_json(self.events_path, self.events_data)

    def tearDown(self) -> None:
        self._temp.cleanup()

    def run_cli(self, output_dir: Path, *extra: str) -> int:
        return main(
            [
                "run",
                "--seed",
                "42",
                "--events",
                str(self.events_path),
                "--threshold",
                "3",
                "--draws",
                "80",
                "--output-dir",
                str(output_dir),
                "--rare-ids",
                "10,11",
                *extra,
            ]
        )

    def test_deterministic_records_zero_weights_and_compliance(self) -> None:
        first_output = self.tmp / "run-a"
        second_output = self.tmp / "run-b"
        self.assertEqual(self.run_cli(first_output), 0)
        self.assertEqual(self.run_cli(second_output), 0)

        records = load_json(first_output / "draw_records.json")
        repeated_records = (second_output / "draw_records.json").read_bytes()
        self.assertEqual((first_output / "draw_records.json").read_bytes(), repeated_records)
        self.assertEqual(len(records), 80)

        selected_ids = {record["selected_event_id"] for record in records}
        self.assertTrue(selected_ids.issubset({1, 2, 10}))
        self.assertNotIn(11, selected_ids)
        self.assertNotIn(99, selected_ids)

        expected_first_roll = random.Random(42).randrange(6)
        self.assertEqual(records[0]["weighted_random_integer"], expected_first_roll)
        self.assertEqual(records[0]["selected_event_id"], 10)

        compliance = load_json(first_output / "compliance_checklist.json")
        self.assertEqual(compliance["status"], "pass")
        self.assertEqual(compliance["violation_count"], 0)
        self.assertGreater(compliance["trigger_count"], 0)
        for trigger in compliance["trigger_records"]:
            record = records[trigger["round"] - 1]
            self.assertEqual(trigger["counter_before"], 3)
            self.assertTrue(record["forced_by_guarantee"])
            self.assertIn(record["selected_event_id"], {10, 11})

        report = load_json(first_output / "frequency_deviation_report.json")
        counts = {row["event_id"]: row["actual_count"] for row in report["events"]}
        for event_id in (1, 2, 10, 11, 99):
            self.assertEqual(
                counts[event_id],
                sum(1 for record in records if record["selected_event_id"] == event_id),
            )

    def test_theory_expectation_matches_independent_dynamic_program(self) -> None:
        output_dir = self.tmp / "theory"
        self.assertEqual(self.run_cli(output_dir), 0)
        report = load_json(output_dir / "frequency_deviation_report.json")

        for draws, threshold, q in [
            (10, 1, 0.5),
            (50, 3, 4 / 6),
            (200, 8, 0.88),
            (30, 2, 0.1),
        ]:
            distribution = {0: 1.0}
            expected_forced = 0.0
            for _ in range(draws):
                for counter, probability in distribution.items():
                    if counter == threshold:
                        expected_forced += probability
                next_distribution: dict[int, float] = {}
                for counter, probability in distribution.items():
                    if counter == threshold:
                        next_distribution[0] = (
                            next_distribution.get(0, 0.0) + probability
                        )
                    else:
                        next_distribution[0] = (
                            next_distribution.get(0, 0.0) + probability * (1 - q)
                        )
                        next_counter = counter + 1
                        next_distribution[next_counter] = (
                            next_distribution.get(next_counter, 0.0)
                            + probability * q
                        )
                distribution = next_distribution
            actual = expected_forced_draws(draws, threshold, q)
            np.testing.assert_allclose(actual, expected_forced, rtol=1e-10, atol=1e-12)

        verify = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "verify_outputs.py"), str(output_dir)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(verify.returncode, 0, msg=verify.stderr + verify.stdout)

    def test_empty_rare_set_warns_and_disables_pity(self) -> None:
        events_path = self.tmp / "common-only.json"
        write_json(
            events_path,
            [
                {"id": 1, "name": "普通甲", "weight": 5, "rarity": "normal"},
                {"id": 2, "name": "普通乙", "weight": 1, "rarity": "normal"},
            ],
        )
        output_dir = self.tmp / "empty-rare"
        code = main(
            [
                "run",
                "--seed",
                "7",
                "--events",
                str(events_path),
                "--threshold",
                "2",
                "--draws",
                "20",
                "--output-dir",
                str(output_dir),
                "--rare-rarity",
                "rare",
            ]
        )
        self.assertEqual(code, 0)

        report = load_json(output_dir / "frequency_deviation_report.json")
        compliance = load_json(output_dir / "compliance_checklist.json")
        records = load_json(output_dir / "draw_records.json")

        self.assertFalse(report["rare_policy"]["enabled"])
        self.assertFalse(compliance["pity_enabled"])
        self.assertEqual(compliance["violation_count"], 0)
        self.assertTrue(any(warning["code"] == "rare_set_empty" for warning in report["warnings"]))
        self.assertTrue(any(record["pity_counter_before"] >= 2 for record in records))
        self.assertFalse(any(record["forced_by_guarantee"] for record in records))

        policy = resolve_rare_policy(load_event_pool(events_path), rare_ids=[])
        self.assertFalse(policy.enabled)
        self.assertIn("rare_set_empty", [warning["code"] for warning in policy.warnings])

    def test_invalid_inputs_return_input_error_code(self) -> None:
        negative_path = self.tmp / "negative.json"
        write_json(
            negative_path,
            [{"id": 1, "weight": -2, "rarity": "common"}],
        )
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            code = main(
                [
                    "run",
                    "--seed",
                    "1",
                    "--events",
                    str(negative_path),
                    "--threshold",
                    "3",
                    "--draws",
                    "10",
                    "--output-dir",
                    str(self.tmp / "negative-out"),
                ]
            )
        self.assertEqual(code, 2)
        self.assertIn("负数", stderr.getvalue())

        empty_path = self.tmp / "empty.json"
        write_json(empty_path, [])
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            code = main(
                [
                    "run",
                    "--seed",
                    "1",
                    "--events",
                    str(empty_path),
                    "--threshold",
                    "3",
                    "--draws",
                    "10",
                    "--output-dir",
                    str(self.tmp / "empty-out"),
                ]
            )
        self.assertEqual(code, 2)
        self.assertIn("不能为空", stderr.getvalue())

        valid_path = self.events_path
        for option, value in [("--threshold", "0"), ("--draws", "-1")]:
            with self.assertRaises(SystemExit) as context:
                main(
                    [
                        "run",
                        "--seed",
                        "1",
                        "--events",
                        str(valid_path),
                        option,
                        value,
                        "--output-dir",
                        str(self.tmp / "bad-arg"),
                    ]
                )
            self.assertEqual(context.exception.code, 2)

        missing_rare_output = self.tmp / "missing-rare-out"
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            code = main(
                [
                    "run",
                    "--seed",
                    "1",
                    "--events",
                    str(valid_path),
                    "--threshold",
                    "3",
                    "--draws",
                    "10",
                    "--output-dir",
                    str(missing_rare_output),
                    "--rare-ids",
                    "9999",
                ]
            )
        self.assertEqual(code, 2)
        self.assertIn("不存在", stderr.getvalue())

    def test_root_script_subprocess_and_flat_arguments(self) -> None:
        output_dir = self.tmp / "subprocess-out"
        result = subprocess.run(
            [
                sys.executable,
                str(ROOT / "draw_simulator.py"),
                "--seed",
                "1",
                "--events",
                str(self.events_path),
                "--threshold",
                "3",
                "--draws",
                "5",
                "--output-dir",
                str(output_dir),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr + result.stdout)
        self.assertTrue((output_dir / "draw_records.json").exists())

        bad = subprocess.run(
            [
                sys.executable,
                str(ROOT / "draw_simulator.py"),
                "--seed",
                "1",
                "--events",
                str(self.events_path),
                "--threshold",
                "0",
                "--draws",
                "5",
                "--output-dir",
                str(self.tmp / "subprocess-bad"),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(bad.returncode, 2)
        self.assertTrue(bad.stderr.strip())

    def test_parameter_comparison_locates_first_divergence(self) -> None:
        adjusted_events = self.tmp / "adjusted.json"
        write_json(
            adjusted_events,
            [
                {"id": 1, "name": "普通甲", "weight": 1, "rarity": "common"},
                {"id": 10, "name": "稀有甲", "weight": 19, "rarity": "rare"},
            ],
        )
        base_events = self.tmp / "two-event-base.json"
        write_json(
            base_events,
            [
                {"id": 1, "name": "普通甲", "weight": 10, "rarity": "common"},
                {"id": 10, "name": "稀有甲", "weight": 10, "rarity": "rare"},
            ],
        )
        base_output = self.tmp / "compare-base"
        adjusted_output = self.tmp / "compare-adjusted"
        code = main(
            [
                "run",
                "--seed",
                "7",
                "--events",
                str(base_events),
                "--threshold",
                "2",
                "--draws",
                "30",
                "--output-dir",
                str(base_output),
                "--compare-events",
                str(adjusted_events),
                "--compare-threshold",
                "2",
                "--compare-output-dir",
                str(adjusted_output),
            ]
        )
        self.assertEqual(code, 0)
        comparison = load_json(base_output / "parameter_comparison.json")
        self.assertTrue(comparison["comparison_performed"])
        self.assertTrue(comparison["same_original_seed"])
        self.assertTrue(comparison["parameter_changes"]["events_changed"])
        self.assertFalse(comparison["parameter_changes"]["threshold_changed"])

        base_records = load_json(base_output / "draw_records.json")
        adjusted_records = load_json(adjusted_output / "draw_records.json")
        expected_first = next(
            (
                base["round"]
                for base, adjusted in zip(base_records, adjusted_records)
                if base["selected_event_id"] != adjusted["selected_event_id"]
            ),
            None,
        )
        self.assertEqual(
            comparison["sequence_divergence"]["first_sequence_divergence_round"],
            expected_first,
        )
        self.assertTrue((base_output / "parameter_comparison.md").exists())

        threshold_output = self.tmp / "threshold-compare"
        code = main(
            [
                "run",
                "--seed",
                "7",
                "--events",
                str(base_events),
                "--threshold",
                "2",
                "--draws",
                "30",
                "--output-dir",
                str(threshold_output),
                "--compare-threshold",
                "1",
                "--compare-output-dir",
                str(self.tmp / "threshold-n1"),
            ]
        )
        self.assertEqual(code, 0)
        threshold_comparison = load_json(threshold_output / "parameter_comparison.json")
        self.assertTrue(threshold_comparison["parameter_changes"]["threshold_changed"])
        self.assertFalse(threshold_comparison["parameter_changes"]["events_changed"])

    def test_timeline_range_matches_records(self) -> None:
        output_dir = self.tmp / "timeline"
        self.assertEqual(self.run_cli(output_dir), 0)
        range_path = output_dir / "range.txt"
        code = main(
            [
                "timeline",
                "--records",
                str(output_dir / "draw_records.json"),
                "--events",
                str(self.events_path),
                "--rare-ids",
                "10,11",
                "--start",
                "5",
                "--end",
                "12",
                "--width",
                "4",
                "--output",
                str(range_path),
            ]
        )
        self.assertEqual(code, 0)
        range_text = range_path.read_text(encoding="utf-8")
        self.assertIn("-- rounds 5-8 --", range_text)
        self.assertIn("-- rounds 9-12 --", range_text)
        self.assertNotIn("-- rounds 1-4 --", range_text)

        records = load_json(output_dir / "draw_records.json")
        events = load_event_pool(self.events_path)
        first = render_timeline(records, events, {10, 11}, start_round=5, end_round=12)
        second = render_timeline(records, events, {10, 11}, start_round=5, end_round=12)
        self.assertEqual(first, second)


if __name__ == "__main__":
    unittest.main()
