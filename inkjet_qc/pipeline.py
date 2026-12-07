"""离线质检主流水线。"""

from dataclasses import dataclass

from .alignment import compare_report
from .decoder import decode
from .errors import E_BATCH_INVALID, E_BEAM_INVALID, E_IMAGE_INVALID, E_THRESHOLD_INVALID, InkjetQCError
from .features import build_matrix
from .geometry import normalize_line, segment_strip
from .glyphs import ALPHABET
from .storage import save_run
from .voting import vote_frames


@dataclass
class PipelineConfig:
    beam_width: int = 5
    confidence_threshold: float = 0.55

    def validate(self):
        if not isinstance(self.beam_width, int) or isinstance(self.beam_width, bool) or self.beam_width < 1:
            raise InkjetQCError(E_BEAM_INVALID, f"解码路径数必须是正整数，收到 {self.beam_width!r}")
        if not 0.0 < self.confidence_threshold <= 1.0:
            raise InkjetQCError(
                E_THRESHOLD_INVALID,
                f"置信度阈值必须在 (0, 1] 内，收到 {self.confidence_threshold}",
            )


class QualityPipeline:
    def __init__(self, config=None):
        self.config = config or PipelineConfig()
        self.config.validate()

    def process_line(self, gray, line_box, line_key):
        strip, provenance, to_original = normalize_line(gray, line_box)
        segments, segment_meta = segment_strip(strip)
        matrix_bundle = build_matrix(strip, segments)
        decoded = decode(
            matrix_bundle,
            beam_width=self.config.beam_width,
            confidence_threshold=self.config.confidence_threshold,
        )
        for character in decoded["characters"]:
            start, end = character["timestep_span"]
            character["original_position"] = {
                "top_left": to_original(start, 0),
                "bottom_right": to_original(end, strip.shape[0] - 1),
                "line_key": line_key,
            }
        for ambiguity in decoded["ambiguities"]:
            if "primary_timestep_span" in ambiguity:
                start, end = ambiguity["primary_timestep_span"]
                ambiguity["original_position"] = {
                    "top_left": to_original(start, 0),
                    "bottom_right": to_original(end, strip.shape[0] - 1),
                }
        for feature in matrix_bundle["segment_features"]:
            feature["original_bounds"] = {
                "top_left": to_original(feature["start"], 0),
                "bottom_right": to_original(feature["end"], strip.shape[0] - 1),
            }
        return {
            "line_key": line_key,
            "normalized_height": strip.shape[0],
            "normalized_width": strip.shape[1],
            "provenance": provenance,
            "segments": segments,
            "segment_meta": segment_meta,
            "matrix": {
                "shape": list(matrix_bundle["matrix"].shape),
                "labels": matrix_bundle["labels"],
                "blank_index": matrix_bundle["blank_index"],
                "timestep_intervals": matrix_bundle["timestep_intervals"],
            },
            "segment_features": matrix_bundle["segment_features"],
            "decoded": decoded,
        }

    def process_frame(self, image, line_boxes, batch_id, frame_index):
        if not isinstance(image, object) or not hasattr(image, "ndim"):
            raise InkjetQCError(E_IMAGE_INVALID, "图像必须是 NumPy 二维灰度数组")
        if image.ndim != 2 or image.dtype.name != "uint8":
            raise InkjetQCError(E_IMAGE_INVALID, "图像必须是二维 uint8 灰度数组")
        if not isinstance(line_boxes, list) or not line_boxes:
            raise InkjetQCError(E_BATCH_INVALID, "每帧至少需要一个文本行框")
        lines = [
            self.process_line(image, line_boxes[index], f"line_{index}")
            for index in range(len(line_boxes))
        ]
        return {
            "batch_id": batch_id,
            "frame_index": frame_index,
            "line_texts": [line["decoded"]["text"] for line in lines],
            "lines": lines,
        }

    def process_dataset(self, frames, output_dir=None, reported_batch=None, reported_time=None):
        frame_records = []
        line0_decodes = []
        for frame in frames:
            image = frame["image"]
            truth = frame["truth"]
            line_boxes = [line["line_box"] for line in truth["lines"]]
            batch_id = truth["lines"][0]["text"].split(" ", 1)[0]
            record = self.process_frame(image, line_boxes, batch_id, truth["frame_index"])
            frame_records.append(record)
            line0_decodes.append(record["lines"][0]["decoded"])

        voting_result = vote_frames(line0_decodes, batch_id=frame_records[0]["batch_id"])
        comparison = None
        if reported_batch is not None or reported_time is not None:
            final_text = voting_result["final_text"]
            from .alignment import split_fields

            final_batch, final_time = split_fields(final_text)
            comparison = compare_report(
                final_text,
                reported_batch or final_batch,
                reported_time or final_time,
            )
        if output_dir is not None:
            save_run(output_dir, frames[0]["truth"]["seed"], frame_records, voting_result, comparison)
        return {
            "frames": frame_records,
            "voting": voting_result,
            "comparison": comparison,
        }
