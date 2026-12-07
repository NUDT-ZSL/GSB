"""VAD 切分性质与题目标注对齐校验测试。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from rhythm_audit.annotation import (
    ERROR_PAUSE_BEYOND_END,
    ERROR_PAUSE_OUTSIDE_WORD,
    ERROR_PAUSE_COUNT,
    ERROR_SYLLABLE_COUNT,
    load_annotation,
    validate_annotation,
)
from rhythm_audit.config import load_config
from rhythm_audit.vad import detect_voiced_segments
from rhythm_audit.wavio import read_wav

REPO_ROOT = Path(__file__).resolve().parent.parent
CONFIG = load_config(REPO_ROOT / "data" / "config" / "tolerance.json")
ANNOTATION_PATH = REPO_ROOT / "data" / "annotations" / "rhythm_drill_001.json"


class VadPropertyTest(unittest.TestCase):
    def test_segment_boundaries_monotonic_and_in_range(self) -> None:
        samples, sample_rate = read_wav(REPO_ROOT / "data" / "samples" / "comprehensive.wav")
        vad = detect_voiced_segments(samples, sample_rate, CONFIG)
        voiced = vad["voiced_segments"]
        self.assertGreaterEqual(len(voiced), 4)
        previous_end = -1
        for segment in voiced:
            self.assertGreaterEqual(segment["start_sample"], 0)
            self.assertLessEqual(segment["end_sample"], len(samples))
            self.assertLess(segment["start_sample"], segment["end_sample"])
            self.assertGreater(segment["start_sample"], previous_end)
            previous_end = segment["end_sample"]

        silences = vad["silence_segments"]
        for silence in silences:
            self.assertGreaterEqual(silence["start_sample"], 0)
            self.assertLessEqual(silence["end_sample"], len(samples))
            self.assertLess(silence["start_sample"], silence["end_sample"])

    def test_silences_complement_voiced_segments(self) -> None:
        samples, sample_rate = read_wav(REPO_ROOT / "data" / "samples" / "qualified.wav")
        vad = detect_voiced_segments(samples, sample_rate, CONFIG)
        timeline = sorted(
            [("v", item["start_sample"], item["end_sample"]) for item in vad["voiced_segments"]]
            + [("s", item["start_sample"], item["end_sample"]) for item in vad["silence_segments"]],
            key=lambda item: item[1],
        )
        self.assertEqual(timeline[0][1], 0)
        self.assertEqual(timeline[-1][2], len(samples))
        for earlier, later in zip(timeline, timeline[1:]):
            self.assertEqual(earlier[2], later[1])

    def test_short_breath_gap_does_not_split_voiced_segment(self) -> None:
        sample_rate = 16000
        duration = int(sample_rate * 1.2)
        waveform = np.random.default_rng(1).normal(0, 0.005, duration)
        tone_t = np.arange(int(sample_rate * 0.4)) / sample_rate
        tone = 0.5 * np.sin(2 * np.pi * 220 * tone_t)
        waveform[int(sample_rate * 0.2) : int(sample_rate * 0.2) + len(tone)] += tone
        waveform[int(sample_rate * 0.64) : int(sample_rate * 0.64) + len(tone)] += tone
        vad = detect_voiced_segments(waveform, sample_rate, CONFIG)
        # 两段发音之间约 40ms 气口，应被合并为单个发音段
        self.assertEqual(len(vad["voiced_segments"]), 1)


class AnnotationValidationTest(unittest.TestCase):
    def setUp(self) -> None:
        self.base = load_annotation(ANNOTATION_PATH)

    def test_valid_annotation_is_ready(self) -> None:
        conclusion = validate_annotation(self.base, 16000, total_samples=50000)
        self.assertTrue(conclusion["ready_for_alignment"])
        self.assertEqual(conclusion["misalignments"], [])

    def test_syllable_and_pause_count_mismatch_are_located(self) -> None:
        annotation = json.loads(json.dumps(self.base))
        annotation["expected_syllable_count"] = 99
        annotation["expected_pause_count"] = 8
        conclusion = validate_annotation(annotation, 16000, total_samples=50000)
        codes = {record["code"] for record in conclusion["misalignments"]}
        self.assertIn(ERROR_SYLLABLE_COUNT, codes)
        self.assertIn(ERROR_PAUSE_COUNT, codes)
        self.assertFalse(conclusion["ready_for_alignment"])

    def test_pause_outside_word_and_beyond_end_are_located(self) -> None:
        annotation = json.loads(json.dumps(self.base))
        annotation["sentences"][0]["pauses"][0]["after_syllable_index"] = 0
        annotation["sentences"][0]["pauses"][1]["position_ms"] = 99999.0
        conclusion = validate_annotation(annotation, 16000, total_samples=50000)
        codes = {record["code"] for record in conclusion["misalignments"]}
        self.assertIn(ERROR_PAUSE_OUTSIDE_WORD, codes)
        self.assertIn(ERROR_PAUSE_BEYOND_END, codes)
        for record in conclusion["misalignments"]:
            self.assertIn("sentence_id", record)

    def test_recording_too_short_blocks_alignment(self) -> None:
        conclusion = validate_annotation(self.base, 16000, total_samples=100)
        self.assertFalse(conclusion["ready_for_alignment"])

    def test_pipeline_emits_not_computed_status_on_invalid_annotation(self) -> None:
        from rhythm_audit.pipeline import analyze_recording

        annotation = json.loads(json.dumps(self.base))
        annotation["expected_syllable_count"] = 99
        with tempfile.TemporaryDirectory() as tmp:
            bad_annotation = Path(tmp) / "bad.json"
            bad_annotation.write_text(json.dumps(annotation, ensure_ascii=False), encoding="utf-8")
            result = analyze_recording(
                REPO_ROOT / "data" / "samples" / "qualified.wav",
                bad_annotation,
                REPO_ROOT / "data" / "config" / "tolerance.json",
                "stu", "batch", "rec", "run",
            )
            self.assertEqual(result["status"], "not_computed")
            self.assertFalse(result["validation"]["ready_for_alignment"])
            self.assertIsNone(result["segmentation"])


if __name__ == "__main__":
    unittest.main()

