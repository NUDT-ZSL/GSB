"""冻结巡检程序的验收测试：可直接 `python3 -m unittest -v` 运行。"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

from freeze_inspector import (
    SequenceConfig,
    SnapshotError,
    aggregate_intervals,
    compare_recompute,
    detect,
    diff_energy,
    evaluate_intervals,
    frame_signature,
    full_recompute,
    generate_sequence,
    load_snapshot,
    partial_recompute,
    signatures_for_frames,
    write_snapshot,
)
from freeze_inspector.generator import generate_replacement_segment
from freeze_inspector.snapshot import build_snapshot_payload
from freeze_inspector.timeline import render_timeline

ROOT = Path(__file__).resolve().parents[1]


class GeneratorTests(unittest.TestCase):
    def test_replay_is_bit_identical(self) -> None:
        cfg = SequenceConfig()
        first = generate_sequence(cfg)
        second = generate_sequence(cfg)
        np.testing.assert_array_equal(first.frames, second.frames)
        self.assertEqual(first.truth_intervals, second.truth_intervals)
        self.assertEqual(first.static_frames, second.static_frames)
        self.assertEqual(first.timestamps_ms, second.timestamps_ms)

    def test_replay_uses_dedicated_seed_and_noise(self) -> None:
        base = generate_sequence(SequenceConfig(seed=1)).frames
        other_seed = generate_sequence(SequenceConfig(seed=2)).frames
        louder = generate_sequence(SequenceConfig(noise_amplitude=5)).frames
        self.assertFalse(np.array_equal(base, other_seed))
        self.assertFalse(np.array_equal(base, louder))

    def test_freeze_frames_are_exact_pixel_copies(self) -> None:
        cfg = SequenceConfig()
        seq = generate_sequence(cfg)
        for anchor, length, _kind in cfg.freeze_segments:
            for frame_id in range(anchor, min(anchor + length, cfg.gap_after_frame + 1)):
                np.testing.assert_array_equal(
                    seq.frames[frame_id], seq.frames[anchor]
                )


class SignatureTests(unittest.TestCase):
    def test_fixed_length_integer_signature(self) -> None:
        cfg = SequenceConfig()
        seq = generate_sequence(cfg)
        signatures = signatures_for_frames(seq.frames, cfg)
        self.assertEqual(signatures.shape, (cfg.frame_count, 16 * 16))
        self.assertTrue(np.issubdtype(signatures.dtype, np.integer))
        lengths = {
            frame_signature(frame, cfg.grid_rows, cfg.grid_cols, cfg.quant_step).size
            for frame in seq.frames
        }
        self.assertEqual(lengths, {16 * 16})

    def test_identical_frames_have_identical_signatures(self) -> None:
        cfg = SequenceConfig()
        seq = generate_sequence(cfg)
        signatures = signatures_for_frames(seq.frames, cfg)
        np.testing.assert_array_equal(signatures[12], signatures[13])


class DiffAndIntervalTests(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = SequenceConfig()
        self.seq = generate_sequence(self.cfg)
        self.signatures = signatures_for_frames(self.seq.frames, self.cfg)
        self.records = diff_energy(
            self.signatures,
            self.seq.frame_ids,
            self.seq.timestamps_ms,
            self.cfg.frame_interval_ms,
        )

    def test_first_and_gap_frames_marked_incomparable(self) -> None:
        self.assertFalse(self.records[0]["comparable"])
        self.assertIsNone(self.records[0]["energy"])
        gap_record = self.records[self.cfg.gap_after_frame + 1]
        self.assertFalse(gap_record["comparable"])
        self.assertIsNone(gap_record["energy"])
        self.assertIn("时间戳间断", gap_record["reason"])

    def test_no_synthetic_energy_at_gap(self) -> None:
        for record in self.records:
            if not record["comparable"]:
                self.assertIsNone(record["energy"])

    def test_threshold_separates_motion_and_freeze(self) -> None:
        low = [
            record["energy"]
            for record in self.records
            if record["comparable"] and record["energy"] < self.cfg.diff_threshold
        ]
        high = [
            record["energy"]
            for record in self.records
            if record["comparable"] and record["energy"] >= self.cfg.diff_threshold
        ]
        self.assertLessEqual(max(low), 67)
        self.assertGreaterEqual(min(high), 198)

    def test_short_freeze_not_swallowed(self) -> None:
        intervals = aggregate_intervals(self.records, self.cfg.diff_threshold)
        starts = {interval["start_frame"] for interval in intervals}
        self.assertIn(24, starts)
        short = next(item for item in intervals if item["start_frame"] == 24)
        self.assertEqual(short["duration_frames"], 2)

    def test_gap_splits_freeze_into_two_intervals(self) -> None:
        intervals = aggregate_intervals(self.records, self.cfg.diff_threshold)
        gap_pair = [
            interval
            for interval in intervals
            if interval["start_frame"] in (36, 40)
        ]
        self.assertEqual(len(gap_pair), 2)
        self.assertEqual([item["end_frame"] for item in gap_pair], [39, 44])


class CauseAndEvaluationTests(unittest.TestCase):
    def test_detection_matches_truth_interval_by_interval(self) -> None:
        cfg = SequenceConfig()
        seq = generate_sequence(cfg)
        result = detect(cfg, seq.frames)
        report = evaluate_intervals(result.intervals, seq.truth_intervals)
        self.assertEqual(report["missed_count"], 0)
        self.assertEqual(report["false_alarm_count"], 0)
        self.assertEqual(report["matched_count"], len(seq.truth_intervals))
        self.assertEqual(
            report["cause_correct_count"], len(seq.truth_intervals)
        )
        self.assertTrue(
            all(item["duration_delta_frames"] == 0 for item in report["matches"])
        )

    def test_adjacent_freeze_and_static_independently_labeled(self) -> None:
        cfg = SequenceConfig()
        seq = generate_sequence(cfg)
        result = detect(cfg, seq.frames)
        by_start = {item["start_frame"]: item for item in result.intervals}
        self.assertEqual(by_start[66]["cause"], "transmission_freeze")
        self.assertEqual(by_start[71]["cause"], "true_static")

    def test_missed_and_false_alarm_own_frames(self) -> None:
        truth = [
            {
                "start_frame": 10,
                "end_frame": 12,
                "duration_frames": 3,
                "cause": "transmission_freeze",
            },
            {
                "start_frame": 30,
                "end_frame": 31,
                "duration_frames": 2,
                "cause": "true_static",
            },
        ]
        detected = [
            {
                "start_frame": 10,
                "end_frame": 13,
                "duration_frames": 4,
                "cause": "transmission_freeze",
            },
            {
                "start_frame": 50,
                "end_frame": 51,
                "duration_frames": 2,
                "cause": "true_static",
            },
        ]
        report = evaluate_intervals(detected, truth)
        self.assertEqual(report["missed_intervals"][0]["owned_frames"], [30, 31])
        self.assertEqual(
            report["false_alarm_intervals"][0]["owned_frames"], [50, 51]
        )
        self.assertEqual(report["matches"][0]["duration_delta_frames"], 1)


class ReprocessTests(unittest.TestCase):
    def test_partial_recompute_equals_full_recompute(self) -> None:
        cfg = SequenceConfig()
        seq = generate_sequence(cfg)
        base_sig = signatures_for_frames(seq.frames, cfg)
        partial = partial_recompute(
            cfg, seq.frames, base_sig, 18, 26, replacement_seed=999
        )
        full = full_recompute(cfg, partial["frames"])
        comparison = compare_recompute(partial, full)
        self.assertTrue(comparison.consistent)
        self.assertIsNone(comparison.first_mismatch)
        self.assertEqual(
            comparison.recomputed_signature_frames, list(range(18, 27))
        )
        self.assertNotIn(22, comparison.reused_signature_frames)
        self.assertIn(0, comparison.reused_signature_frames)

    def test_stale_partial_result_reports_first_mismatch(self) -> None:
        cfg = SequenceConfig()
        seq = generate_sequence(cfg)
        base_sig = signatures_for_frames(seq.frames, cfg)
        partial = partial_recompute(
            cfg, seq.frames, base_sig, 18, 26, replacement_seed=999
        )
        full = full_recompute(cfg, partial["frames"])
        partial["signatures"][22] = base_sig[22]
        partial["result"] = detect(
            cfg, partial["frames"], signatures=partial["signatures"]
        )
        comparison = compare_recompute(partial, full)
        self.assertFalse(comparison.consistent)
        self.assertEqual(comparison.first_mismatch["frame_id"], 22)
        self.assertEqual(comparison.first_mismatch["field"], "signature")

    def test_replacement_segment_is_deterministic(self) -> None:
        cfg = SequenceConfig()
        first = generate_replacement_segment(cfg, 10, 15, 123)
        second = generate_replacement_segment(cfg, 10, 15, 123)
        np.testing.assert_array_equal(first, second)


class SnapshotAndTimelineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = SequenceConfig()
        self.seq = generate_sequence(self.cfg)
        self.result = detect(self.cfg, self.seq.frames)

    def test_snapshot_roundtrip_and_stale_guards(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "snapshot.json"
            payload = build_snapshot_payload(
                self.cfg,
                self.result,
                self.seq.frame_ids,
                self.seq.timestamps_ms,
            )
            write_snapshot(path, payload)
            loaded = load_snapshot(
                path,
                self.cfg.sequence_version,
                0,
                self.cfg.frame_count - 1,
                self.cfg.frame_count,
            )
            self.assertEqual(
                loaded["frame_coverage"]["frame_count"], self.cfg.frame_count
            )
            with self.assertRaises(SnapshotError):
                load_snapshot(
                    path, "stale-version", 0, self.cfg.frame_count - 1,
                    self.cfg.frame_count,
                )
            with self.assertRaises(SnapshotError):
                load_snapshot(
                    path, self.cfg.sequence_version, 1,
                    self.cfg.frame_count - 1, self.cfg.frame_count,
                )

    def test_timeline_contains_gap_and_cause_markers(self) -> None:
        text = render_timeline(
            self.result.intervals,
            self.result.frame_records,
            self.cfg.frame_interval_ms,
        )
        self.assertIn("时间戳间断", text)
        self.assertIn("[冻结]", text)
        self.assertIn("[静止]", text)


class CliTests(unittest.TestCase):
    def test_cli_end_to_end_outputs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proc = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "inspect_freeze.py"),
                    "--output-dir",
                    tmp,
                    "--scene",
                    "heatexchanger",
                    "--seed",
                    "4242",
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertIn("时间轴视图", proc.stdout)
            summary = json.loads((Path(tmp) / "run_summary.json").read_text("utf-8"))
            self.assertTrue(summary["determinism_check"]["passed"])
            self.assertEqual(summary["evaluation"]["missed_count"], 0)
            self.assertTrue(summary["recompute_check"]["healthy_consistent"])
            self.assertFalse(summary["recompute_check"]["tampered_consistent"])
            for filename in (
                "frame_signatures.csv",
                "frame_diff_energy.csv",
                "freeze_intervals.csv",
                "ground_truth.json",
                "snapshot.json",
                "timeline.txt",
            ):
                self.assertTrue((Path(tmp) / filename).exists())


if __name__ == "__main__":
    unittest.main()
