"""离线喷码质检组件的端到端与单元测试。"""

import io
import os
import tempfile
import unittest

import numpy as np
from PIL import Image

from inkjet_qc import PipelineConfig, QualityPipeline, generate_dataset
from inkjet_qc.alignment import align_field, compare_report
from inkjet_qc.decoder import prefix_beam_search
from inkjet_qc.errors import E_BEAM_INVALID, E_SEED_INVALID, E_THRESHOLD_INVALID, InkjetQCError
from inkjet_qc.features import BLANK, build_matrix
from inkjet_qc.generator import render_frame
from inkjet_qc.geometry import normalize_line, segment_strip
from inkjet_qc.storage import load_run, query_character
from inkjet_qc.voting import vote_frames

SEED = 20261208


def _png_bytes(image):
    buffer = io.BytesIO()
    Image.fromarray(image, mode="L").save(buffer, format="PNG", compress_level=6)
    return buffer.getvalue()


class GeneratorTests(unittest.TestCase):
    def test_deterministic_byte_identical(self):
        first = generate_dataset(SEED, 3)
        second = generate_dataset(SEED, 3)
        for frame_a, frame_b in zip(first, second):
            self.assertEqual(_png_bytes(frame_a["image"]), _png_bytes(frame_b["image"]))
            self.assertEqual(frame_a["truth"], frame_b["truth"])

    def test_truth_contains_char_positions_and_defects(self):
        image, truth = render_frame(SEED, 2)
        self.assertEqual(image.dtype, np.uint8)
        self.assertEqual(image.ndim, 2)
        line = truth["lines"][0]
        self.assertTrue(line["characters"])
        self.assertTrue(all("origin" in char for char in line["characters"]))
        self.assertIn("touch", truth["defects"])
        self.assertIn("broken", truth["defects"])

    def test_invalid_seed_raises_business_code(self):
        with self.assertRaises(InkjetQCError) as context:
            generate_dataset(-3, 2)
        self.assertEqual(context.exception.code, E_SEED_INVALID)


class GeometryTests(unittest.TestCase):
    def setUp(self):
        self.image, self.truth = render_frame(SEED, 2)
        self.line = self.truth["lines"][0]
        self.strip, self.provenance, self.to_original = normalize_line(
            self.image, self.line["line_box"]
        )

    def test_normalization_provenance(self):
        self.assertEqual(self.strip.ndim, 2)
        self.assertIn("angle_rad", self.provenance)
        self.assertEqual(self.provenance["line_box"], self.line["line_box"])
        point = self.to_original(0, 0)
        self.assertEqual(len(point), 2)

    def test_segment_count_matches_truth_characters(self):
        segments, meta = segment_strip(self.strip)
        real_chars = [char for char in self.line["characters"] if not char["space"]]
        touch_pairs = len(self.truth["defects"]["touch"].get(self.line["line_key"], [])) // 2
        self.assertEqual(meta["segment_count"], len(real_chars) - touch_pairs)

    def test_touch_segment_has_candidate_split(self):
        segments, _ = segment_strip(self.strip)
        touch = [segment for segment in segments if segment["type"] == "touch_candidate"]
        self.assertTrue(touch)
        self.assertTrue(all(segment["candidate_splits"] for segment in touch))

    def test_broken_glyph_not_split_into_two_segments(self):
        segments, meta = segment_strip(self.strip)
        real_chars = [char for char in self.line["characters"] if not char["space"]]
        touch_pairs = len(self.truth["defects"]["touch"].get(self.line["line_key"], [])) // 2
        self.assertEqual(len(segments), len(real_chars) - touch_pairs)
        merged = [segment for segment in segments if segment["merged_broken_gap"]]
        self.assertIsInstance(merged, list)

    def test_invalid_line_box_raises(self):
        with self.assertRaises(InkjetQCError):
            normalize_line(self.image, [0, 0, self.image.shape[1] + 50, 10])


class MatrixTests(unittest.TestCase):
    def setUp(self):
        image, truth = render_frame(SEED, 1)
        line = truth["lines"][0]
        self.strip, _, _ = normalize_line(image, line["line_box"])
        self.segments, _ = segment_strip(self.strip)
        self.bundle = build_matrix(self.strip, self.segments)

    def test_matrix_is_valid_probability_distribution(self):
        matrix = self.bundle["matrix"]
        self.assertEqual(matrix.shape[1], BLANK + 1)
        np.testing.assert_allclose(matrix.sum(axis=1), 1.0, atol=1e-9)
        self.assertTrue(np.all(matrix >= 0.0))

    def test_blank_columns_explicit_outside_segments(self):
        segment_columns = set()
        for segment in self.segments:
            segment_columns.update(range(segment["start"], segment["end"] + 1))
        blank_index = self.bundle["blank_index"]
        for col in range(self.strip.shape[1]):
            if col not in segment_columns and not (self.strip[:, col] < 160).any():
                self.assertGreater(self.bundle["matrix"][col, blank_index], 0.9)

    def test_timestep_intervals_cover_every_column(self):
        intervals = self.bundle["timestep_intervals"]
        self.assertEqual(len(intervals), self.strip.shape[1])
        self.assertEqual(intervals[0]["timestep"], 0)


class DecoderTests(unittest.TestCase):
    def test_blank_folding_and_repeat_merging(self):
        labels = ["a", "b", "<blank>"]
        blank = 2
        matrix = np.full((8, 3), 0.02)
        matrix[:, blank] = 0.96
        for col in range(1, 4):
            matrix[col] = [0.94, 0.03, 0.03]
        for col in range(5, 7):
            matrix[col] = [0.03, 0.94, 0.03]
        beams, _ = prefix_beam_search(matrix, labels, blank, beam_width=4)
        self.assertEqual("".join(labels[i] for i in beams[0].merged), "ab")

    def test_invalid_beam_width_raises(self):
        config = PipelineConfig(beam_width=0)
        with self.assertRaises(InkjetQCError) as context:
            QualityPipeline(config)
        self.assertEqual(context.exception.code, E_BEAM_INVALID)

    def test_invalid_threshold_raises(self):
        with self.assertRaises(InkjetQCError) as context:
            PipelineConfig(confidence_threshold=1.5).validate()
        self.assertEqual(context.exception.code, E_THRESHOLD_INVALID)


class AlignmentTests(unittest.TestCase):
    def test_missing_digit_classification(self):
        result = align_field("123", "1243", "batch")
        self.assertTrue(result["length_mismatch"])
        kinds = {difference["type"] for difference in result["differences"]}
        self.assertIn("missing_digit", kinds)

    def test_visual_confusion_classification(self):
        result = align_field("0", "8", "batch")
        self.assertEqual(result["differences"][0]["type"], "visual_confusion")

    def test_position_shift_classification(self):
        result = align_field("2", "4", "batch")
        self.assertEqual(result["differences"][0]["type"], "position_shift")

    def test_compare_report_splits_fields(self):
        result = compare_report("AB-1 08:30", "AB-1", "08:30")
        self.assertEqual(result["verdict"], "pass")
        self.assertIn("batch_result", result)
        self.assertIn("time_result", result)


class VotingTests(unittest.TestCase):
    def _decode(self, character, confidence):
        return {
            "text": character,
            "score": -1.0,
            "characters": [
                {
                    "char_index": 0,
                    "char": character,
                    "confidence": confidence,
                    "second_choice": {"char": "x", "score": 0.1},
                    "low_confidence": False,
                }
            ],
        }

    def test_majority_vote_and_divergent_frames(self):
        frames = [self._decode("1", 0.9), self._decode("1", 0.8), self._decode("7", 0.4)]
        result = vote_frames(frames, batch_id="B")
        self.assertEqual(result["final_text"], "1")
        self.assertEqual(len(result["divergent_frames"]), 1)
        self.assertEqual(result["divergent_frames"][0]["frame_index"], 2)

    def test_tie_broken_by_confidence(self):
        frames = [self._decode("1", 0.9), self._decode("7", 0.95)]
        result = vote_frames(frames)
        self.assertEqual(result["final_text"], "7")
        self.assertTrue(result["position_votes"][0]["tie_broken_by_confidence"])


class PipelinePersistenceTests(unittest.TestCase):
    def test_end_to_end_persistence_and_lookup(self):
        frames = generate_dataset(SEED, 4)
        pipeline = QualityPipeline(PipelineConfig(beam_width=5, confidence_threshold=0.55))
        truth_line = frames[0]["truth"]["lines"][0]
        reported = truth_line["text"].split(" ")
        with tempfile.TemporaryDirectory() as tmpdir:
            result = pipeline.process_dataset(
                frames,
                output_dir=tmpdir,
                reported_batch=reported[0],
                reported_time=reported[1],
            )
            self.assertTrue(os.path.isfile(os.path.join(tmpdir, "run_report.json")))
            self.assertTrue(os.path.isfile(os.path.join(tmpdir, "character_index.json")))
            loaded = load_run(tmpdir)
            self.assertEqual(loaded["frame_count"], 4)
            batch_id = result["voting"]["batch_id"]
            lookup = query_character(tmpdir, batch_id, char_index=0)
            self.assertEqual(len(lookup), 4)
            self.assertTrue(all("confidence" in item for item in lookup))

    def test_decoded_length_matches_segments(self):
        frames = generate_dataset(SEED, 2)
        pipeline = QualityPipeline(PipelineConfig(beam_width=5))
        record = pipeline.process_frame(
            frames[0]["image"],
            [line["line_box"] for line in frames[0]["truth"]["lines"]],
            "batch",
            0,
        )
        for line in record["lines"]:
            self.assertEqual(len(line["decoded"]["characters"]), len(line["segments"]))
            for character in line["decoded"]["characters"]:
                self.assertIn("original_position", character)


if __name__ == "__main__":
    unittest.main()
