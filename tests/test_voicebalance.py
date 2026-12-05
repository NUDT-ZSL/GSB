"""Acceptance-oriented unit tests."""

from __future__ import annotations

import filecmp
import copy
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from voicebalance.config import Config
from voicebalance.gains import apply_gains, solve_all
from voicebalance.generator import generate_sample, generate_voice_signals
from voicebalance.incremental import (
    Adjustment,
    compare_pcm_samplewise,
    run_incremental,
)
from voicebalance.measure import measure_all, measure_bar
from voicebalance.pcm import float_to_int16, int16_to_float
from voicebalance.pipeline import analyze_generated, build_full_analysis, load_generated
from voicebalance.score import resolve_score
from voicebalance.verify import _sine_gain_check


def small_raw_config(*, with_weak: bool = True) -> dict:
    weak = []
    if with_weak:
        weak = [
            {
                "id": "weak_inner",
                "voice": 2,
                "bar": 2,
                "start_beat": 1.0,
                "duration_beats": 2.0,
                "attenuation_db": -20.0,
            }
        ]
    return {
        "name": "small_archive",
        "seed": 777,
        "sample_rate": 8000,
        "beats_per_second": 4.0,
        "bars": [
            {
                "index": 1,
                "beats": 4,
                "melody_voice": 1,
                "targets_db": {"1": -8.0, "2": -12.0, "3": -14.0},
                "dynamic_range_limit_db": 12.0,
            },
            {
                "index": 2,
                "beats": 4,
                "melody_voice": 1,
                "targets_db": {"1": -8.0, "2": -12.0, "3": -14.0},
                "dynamic_range_limit_db": 12.0,
            },
        ],
        "voices": [
            {
                "id": 1,
                "name": "melody",
                "notes": [
                    {"bar": 1, "pitch": 72, "start_beat": 0, "duration_beats": 1, "amplitude": 0.25},
                    {"bar": 1, "pitch": 74, "start_beat": 1, "duration_beats": 1, "amplitude": 0.25},
                    {"bar": 1, "pitch": 76, "start_beat": 2, "duration_beats": 1, "amplitude": 0.25},
                    {"bar": 1, "pitch": 74, "start_beat": 3, "duration_beats": 1, "amplitude": 0.25},
                    {"bar": 2, "pitch": 76, "start_beat": 0, "duration_beats": 1, "amplitude": 0.24},
                    {"bar": 2, "pitch": 77, "start_beat": 1, "duration_beats": 1, "amplitude": 0.24},
                    {"bar": 2, "pitch": 79, "start_beat": 2, "duration_beats": 1, "amplitude": 0.24},
                    {"bar": 2, "pitch": 77, "start_beat": 3, "duration_beats": 1, "amplitude": 0.24},
                ],
            },
            {
                "id": 2,
                "name": "inner",
                "gain_db": -1.0,
                "notes": [
                    {"bar": 1, "pitch": 64, "start_beat": 0, "duration_beats": 4, "amplitude": 0.14},
                    {"bar": 2, "pitch": 65, "start_beat": 0, "duration_beats": 4, "amplitude": 0.14},
                ],
            },
            {
                "id": 3,
                "name": "bass",
                "gain_db": -2.0,
                "notes": [
                    {"bar": 1, "pitch": 48, "start_beat": 0, "duration_beats": 4, "amplitude": 0.18},
                    {"bar": 2, "pitch": 50, "start_beat": 0, "duration_beats": 4, "amplitude": 0.18},
                ],
            },
        ],
        "weak_segments": weak,
        "measurement": {
            "window_length": 256,
            "hop_length": 64,
            "verification_tolerance_db": 0.25,
        },
        "gain_limits": {
            "ceiling_dbfs": -1.0,
            "min_gain_db": -24.0,
            "max_gain_db": 24.0,
            "target_tolerance_db": 0.05,
        },
        "detection": {
            "level_threshold_db": 3.0,
            "sample_jump_threshold": 0.02,
            "window_length": 128,
            "hop_length": 32,
            "weak_internal_scan": True,
        },
    }


class GenerationTests(unittest.TestCase):
    def test_fixed_seed_is_byte_identical(self) -> None:
        config = Config.from_dict(small_raw_config())
        with tempfile.TemporaryDirectory() as tmp:
            out_a = Path(tmp) / "a"
            out_b = Path(tmp) / "b"
            generate_sample(config, out_a)
            generate_sample(config, out_b)
            files = sorted(
                path.relative_to(out_a)
                for path in out_a.rglob("*")
                if path.is_file()
            )
            self.assertTrue(files)
            for relative in files:
                self.assertTrue(
                    filecmp.cmp(out_a / relative, out_b / relative, shallow=False),
                    f"files differ: {relative}",
                )

    def test_loudness_matches_embedded_bar_power(self) -> None:
        config = Config.from_dict(small_raw_config())
        with tempfile.TemporaryDirectory() as tmp:
            generated = generate_sample(config, tmp)
            rows, _ = measure_all(
                config,
                generated["stems_float"],
                generated["truth_rows"],
            )
            errors = [abs(row["loudness_error_db"]) for row in rows]
            self.assertLessEqual(
                max(errors), config.measurement.verification_tolerance_db
            )

    def test_wav_roundtrip_and_ceiling_quantization(self) -> None:
        values = np.array([-0.9, -0.1, 0.0, 0.3, 0.85], dtype=np.float64)
        pcm = float_to_int16(values, ceiling_linear=0.8)
        restored = int16_to_float(pcm)
        self.assertLessEqual(float(np.max(np.abs(restored))), 0.8 + 1e-6)
        self.assertAlmostEqual(float(restored[3]), 0.3, places=4)


class GainTests(unittest.TestCase):
    def test_pure_sine_reaches_target_without_peak_overrun(self) -> None:
        check = _sine_gain_check(
            amplitude=0.20, target_db=-12.0, expect_peak_limited=False
        )
        self.assertTrue(check["passed"], check)
        self.assertLessEqual(
            check["output_peak_linear"], check["ceiling_linear"] + 1e-9
        )
        self.assertAlmostEqual(check["actual_output_loudness_db"], -12.0, delta=0.06)

    def test_pure_sine_peak_fallback(self) -> None:
        check = _sine_gain_check(
            amplitude=0.60, target_db=-3.0, expect_peak_limited=True
        )
        self.assertTrue(check["passed"], check)
        self.assertLessEqual(
            check["output_peak_linear"], check["ceiling_linear"] + 1e-9
        )
        self.assertTrue(check["peak_limited"])


class AnalysisTests(unittest.TestCase):
    def test_weak_segments_hit_masking_manifest_and_detection(self) -> None:
        config = Config.from_dict(small_raw_config())
        with tempfile.TemporaryDirectory() as tmp:
            generated = generate_sample(config, tmp)
            full = build_full_analysis(
                config, tmp, sample=generated, write_outputs=False
            )
            self.assertTrue(full["masking"]["summary"]["all_weak_segments_covered"])
            self.assertTrue(full["masking"]["summary"]["all_weak_segments_visible"])
            weak_ids = {event.id for event in full["score"].weak_events}
            manifest_ids = {
                event_id
                for row in full["masking"]["masking"]
                for event_id in row["weak_ids"]
            }
            self.assertEqual(weak_ids, manifest_ids)
            detected_weak_ids = {
                row["weak_id"]
                for row in full["jumps"]
                if row.get("weak_id") is not None
            }
            self.assertTrue(weak_ids.issubset(detected_weak_ids))
            self.assertTrue(
                any(row["kind"] == "bar_boundary" for row in full["jumps"])
            )
            self.assertTrue(
                all(
                    float(row["output_peak"])
                    <= full["gained"]["ceiling_linear"] + 1e-9
                    for row in full["gain_rows"]
                )
            )

    def test_incremental_matches_full_samplewise_and_snapshot_diff(self) -> None:
        config = Config.from_dict(small_raw_config())
        with tempfile.TemporaryDirectory() as tmp:
            generated = generate_sample(config, tmp)
            base = analyze_generated(config, tmp, sample=generated)
            result = run_incremental(
                base,
                Adjustment(voice_id=2, bars=[1], target_db=-6.0),
                tmp,
            )
            self.assertTrue(result["comparison"]["all_identical"])
            self.assertIsNone(result["comparison"]["first_divergence"])
            self.assertTrue(result["analysis_equivalence"]["identical"])
            self.assertEqual(result["affected"]["recomputed_gain_cells"], 1)
            self.assertEqual(result["affected"]["reused_gain_cells"], 5)
            self.assertTrue(
                result["snapshot_diff"]["version_changed"]
            )
            changed = {
                (item["voice_id"], item["bar_index"])
                for item in result["snapshot_diff"]["gain_changed_cells"]
            }
            self.assertIn((2, 1), changed)
            self.assertEqual(
                set(
                    (item["voice_id"], item["bar_index"])
                    for item in result["snapshot_diff"]["target_changed_cells"]
                ),
                {(2, 1)},
            )
            local_gains = {
                (row["voice_id"], row["bar_index"]): row
                for row in result["local_gain_rows"]
            }
            full_gains = {
                (row["voice_id"], row["bar_index"]): row
                for row in result["full_gain_rows"]
            }
            for key in local_gains:
                self.assertAlmostEqual(
                    local_gains[key]["applied_gain_db"],
                    full_gains[key]["applied_gain_db"],
                    places=9,
                )

    def test_first_divergence_reports_sample_bar_and_voice(self) -> None:
        config = Config.from_dict(small_raw_config())
        with tempfile.TemporaryDirectory() as tmp:
            generated = generate_sample(config, tmp)
            full = build_full_analysis(
                config, tmp, sample=generated, write_outputs=False
            )
            local_gained = full["gained"]
            bad_gained = copy.deepcopy(local_gained)
            sample_index = generated["score"].config.bars[0].end_sample + 123
            bad_gained["gained_int16"][2][sample_index] = (
                int(bad_gained["gained_int16"][2][sample_index]) + 1
            )
            comparison = compare_pcm_samplewise(
                generated["score"], local_gained, bad_gained
            )
            self.assertFalse(comparison["all_identical"])
            first = comparison["first_divergence"]
            self.assertEqual(first["voice_id"], 2)
            self.assertEqual(first["sample_index"], sample_index)
            self.assertEqual(first["bar_index"], 2)

    def test_limited_cells_are_reported_with_recommendations(self) -> None:
        raw = small_raw_config(with_weak=False)
        # Force one peak-limited cell by asking for an extremely loud target.
        raw["bars"][0]["targets_db"]["1"] = -2.0
        raw["voices"][0]["notes"][0]["amplitude"] = 0.55
        config = Config.from_dict(raw)
        with tempfile.TemporaryDirectory() as tmp:
            generated = generate_sample(config, tmp)
            full = build_full_analysis(
                config, tmp, sample=generated, write_outputs=False
            )
            limited = [
                row for row in full["gain_rows"] if row["limited"]
            ]
            self.assertTrue(limited)
            for row in limited:
                self.assertIn("recommended_target_db_range", row)
                self.assertEqual(len(row["recommended_target_db_range"]), 2)
                self.assertLessEqual(
                    row["output_peak"],
                    full["gained"]["ceiling_linear"] + 1e-9,
                )


if __name__ == "__main__":
    unittest.main()
