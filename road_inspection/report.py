from __future__ import annotations

import csv
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from .direction import SOURCE_ESTIMATED
from .io import frame_unified_index
from .pipeline import AnalysisResult
from .stitching import unfolded_source_records
from .utils import (
    confidence_rgb,
    file_hash,
    orientation_rgb,
    station_text,
)
from .validation import validate_result


def _sanitize(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _sanitize(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_sanitize(item) for item in value]
    if isinstance(value, np.ndarray):
        return _sanitize(value.tolist())
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        return float(value)
    if isinstance(value, Path):
        return str(value)
    return value


def _json_write(path: Path, value: Any) -> None:
    path.write_text(
        json.dumps(_sanitize(value), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _save_rgb(path: Path, array: np.ndarray) -> None:
    Image.fromarray(np.clip(array, 0, 255).astype(np.uint8)).save(path)


def _save_gray(path: Path, array: np.ndarray) -> None:
    Image.fromarray(np.clip(array, 0, 255).astype(np.uint8)).save(path)


def _overlay(
    base: np.ndarray,
    mask: np.ndarray,
    color: tuple[int, int, int],
    alpha: float,
) -> np.ndarray:
    result = base.astype(np.float64).copy()
    color_array = np.asarray(color, dtype=np.float64)
    result[mask] = result[mask] * (1.0 - alpha) + color_array * alpha
    return np.clip(result, 0, 255).astype(np.uint8)


class ReportWriter:
    def __init__(self, project_root: Path, output_root: Path):
        self.project_root = Path(project_root)
        self.output_root = Path(output_root)
        self.frames_dir = self.output_root / "frames"

    def _relative(self, path: Path) -> str:
        path = Path(path)
        try:
            return str(path.relative_to(self.project_root))
        except ValueError:
            return str(path)

    def _write_boundary_csv(self, result: AnalysisResult, path: Path) -> int:
        index = 0
        with path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(
                [
                    "boundary_id",
                    "frame_id",
                    "local_row",
                    "local_col",
                    "station_m",
                    "station_text",
                    "masked_neighbour_count",
                ]
            )
            for frame in result.sample.frames:
                rows, cols = np.nonzero(frame.boundary_mask)
                for row, col in zip(rows, cols):
                    index += 1
                    neighbours = 0
                    for dy in (-1, 0, 1):
                        for dx in (-1, 0, 1):
                            yy = int(row) + dy
                            xx = int(col) + dx
                            if (
                                0 <= yy < frame.height
                                and 0 <= xx < frame.width
                                and not frame.valid_mask[yy, xx]
                            ):
                                neighbours += 1
                    writer.writerow(
                        [
                            f"BB-{index:05d}",
                            frame.frame_id,
                            int(row),
                            int(col),
                            f"{float(frame.station_map[col]):.6f}",
                            station_text(float(frame.station_map[col])),
                            neighbours,
                        ]
                    )
        return index

    def _write_replacement_csv(self, result: AnalysisResult, path: Path) -> int:
        count = 0
        with path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(
                [
                    "replacement_id",
                    "frame_id",
                    "local_row",
                    "local_col",
                    "station_m",
                    "station_text",
                    "candidate_angle_deg",
                    "edge_constrained_angle_deg",
                    "confidence",
                ]
            )
            for frame in result.sample.frames:
                rows, cols = np.nonzero(frame.direction_replaced)
                for row, col in zip(rows, cols):
                    count += 1
                    writer.writerow(
                        [
                            f"DR-{count:05d}",
                            frame.frame_id,
                            int(row),
                            int(col),
                            f"{float(frame.station_map[col]):.6f}",
                            station_text(float(frame.station_map[col])),
                            f"{float(np.degrees(frame.replaced_from[row, col])):.4f}",
                            f"{float(np.degrees(frame.corrected_direction[row, col])):.4f}",
                            f"{float(frame.confidence[row, col]):.6f}",
                        ]
                    )
        return count

    def _write_source_csv(self, result: AnalysisResult, path: Path) -> None:
        with path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(
                [
                    "unfolded_col",
                    "station_m",
                    "station_text",
                    "frame_id",
                    "local_col",
                    "ownership_score",
                    "candidate_frame_count",
                    "gap",
                ]
            )
            records = unfolded_source_records(
                result.unfolded, [frame.frame_id for frame in result.sample.frames]
            )
            for record in records:
                column = int(record["unfolded_col"])
                writer.writerow(
                    [
                        column,
                        f"{float(record['station_m']):.6f}",
                        station_text(float(record["station_m"])),
                        record["frame_id"],
                        int(record["local_col"]),
                        f"{float(record['ownership_score']):.6f}",
                        int(result.unfolded.candidate_frame_count[column]),
                        int(bool(record["gap"])),
                    ]
                )

    def _write_frame_outputs(
        self, result: AnalysisResult
    ) -> tuple[list[dict[str, object]], dict[str, object]]:
        self.frames_dir.mkdir(parents=True, exist_ok=True)
        frame_outputs = []
        source_block = {
            "angle_range_deg": [0.0, 180.0],
            "periodicity": "pi",
            "estimated_source_code": 1,
        }
        for frame in result.sample.frames:
            prefix = f"frame_{frame.index + 1:03d}"
            before_rgb = np.stack([frame.image] * 3, axis=-1)
            repaired_rgb = np.stack(
                [(frame.repaired * 255.0).astype(np.uint8)] * 3, axis=-1
            )
            direction_rgb = orientation_rgb(
                frame.corrected_direction, frame.confidence
            )
            confidence_image = confidence_rgb(frame.confidence)
            degraded = (
                (frame.direction_source != SOURCE_ESTIMATED)
                | (frame.confidence < result.parameters.confidence_threshold)
            )
            degraded_image = np.where(degraded, 255, 0).astype(np.uint8)
            replacement_image = np.where(
                frame.direction_replaced, 255, 0
            ).astype(np.uint8)
            mask_image = np.where(frame.valid_mask, 255, 0).astype(np.uint8)
            boundary_image = np.where(frame.boundary_mask, 255, 0).astype(np.uint8)
            files = {
                "before": self.frames_dir / f"{prefix}_before.png",
                "repaired": self.frames_dir / f"{prefix}_repaired.png",
                "direction": self.frames_dir / f"{prefix}_direction.png",
                "confidence": self.frames_dir / f"{prefix}_confidence.png",
                "degraded": self.frames_dir / f"{prefix}_degraded.png",
                "direction_replaced": self.frames_dir
                / f"{prefix}_direction_replaced.png",
                "valid_mask": self.frames_dir / f"{prefix}_valid_mask.png",
                "boundary_band": self.frames_dir / f"{prefix}_boundary_band.png",
                "arrays": self.frames_dir / f"{prefix}_fields.npz",
            }
            _save_rgb(files["before"], before_rgb)
            _save_rgb(files["repaired"], repaired_rgb)
            _save_rgb(files["direction"], direction_rgb)
            _save_rgb(files["confidence"], confidence_image)
            _save_gray(files["degraded"], degraded_image)
            _save_gray(files["direction_replaced"], replacement_image)
            _save_gray(files["valid_mask"], mask_image)
            _save_gray(files["boundary_band"], boundary_image)
            np.savez_compressed(
                files["arrays"],
                angle=frame.direction,
                corrected_angle=frame.corrected_direction,
                confidence=frame.confidence,
                support_confidence=frame.support_confidence,
                source_code=frame.direction_source,
                direction_replaced=frame.direction_replaced,
                replaced_from=frame.replaced_from,
                repaired=frame.repaired,
                seam_ratio=frame.seam_ratio,
                seam_jump=frame.seam_jump,
                station_map=frame.station_map,
            )
            frame_outputs.append(
                {
                    "frame_id": frame.frame_id,
                    "frame_index": frame.index,
                    "station_start_m": float(frame.station_start),
                    "station_start_text": station_text(frame.station_start),
                    "station_end_m": float(frame.station_end),
                    "station_end_text": station_text(frame.station_end),
                    "files": {
                        key: self._relative(path)
                        for key, path in files.items()
                    },
                }
            )
        return frame_outputs, source_block

    def _write_unfolded_outputs(self, result: AnalysisResult) -> dict[str, object]:
        unfolded = result.unfolded
        repaired_rgb = np.stack(
            [(unfolded.image * 255.0).astype(np.uint8)] * 3, axis=-1
        )
        direction_safe = np.where(np.isfinite(unfolded.direction), unfolded.direction, 0.0)
        direction_image = orientation_rgb(direction_safe, unfolded.confidence)
        confidence_image = confidence_rgb(unfolded.confidence)
        repair_overlay = _overlay(
            repaired_rgb,
            unfolded.repair_mask,
            (255, 146, 48),
            0.48,
        )
        repair_overlay = _overlay(
            repair_overlay,
            unfolded.boundary_mask,
            (62, 214, 255),
            0.52,
        )
        risk_mask = unfolded.seam_ratio >= result.parameters.seam_ratio_threshold
        seam_overlay = _overlay(
            repair_overlay,
            risk_mask,
            (240, 42, 64),
            0.78,
        )
        marks_mask = np.where(unfolded.repair_labels > 0, 255, 0).astype(np.uint8)
        gap_image = np.where(unfolded.gap_mask, 255, 0).astype(np.uint8)
        files = {
            "repaired": self.output_root / "unfolded_repaired.png",
            "direction": self.output_root / "unfolded_direction.png",
            "confidence": self.output_root / "unfolded_confidence.png",
            "repair_overlay": self.output_root / "unfolded_repair_overlay.png",
            "seam_risk_overlay": self.output_root / "unfolded_seam_risk.png",
            "repair_marks": self.output_root / "unfolded_repair_marks.png",
            "coverage_gaps": self.output_root / "unfolded_coverage_gaps.png",
            "arrays": self.output_root / "unfolded_fields.npz",
            "source_index": self.output_root / "unfolded_source_index.csv",
        }
        _save_rgb(files["repaired"], repaired_rgb)
        _save_rgb(files["direction"], direction_image)
        _save_rgb(files["confidence"], confidence_image)
        _save_rgb(files["repair_overlay"], repair_overlay)
        _save_rgb(files["seam_risk_overlay"], seam_overlay)
        _save_gray(files["repair_marks"], marks_mask)
        _save_gray(files["coverage_gaps"], gap_image)
        np.savez_compressed(
            files["arrays"],
            repaired=unfolded.image,
            direction=unfolded.direction,
            confidence=unfolded.confidence,
            support_confidence=unfolded.support_confidence,
            repair_mask=unfolded.repair_mask,
            boundary_mask=unfolded.boundary_mask,
            seam_ratio=unfolded.seam_ratio,
            seam_jump=unfolded.seam_jump,
            station_grid=unfolded.station_grid,
            source_frame_index=unfolded.source_frame_index,
            source_local_col=unfolded.source_local_col,
            repair_labels=unfolded.repair_labels,
            gap_mask=unfolded.gap_mask,
        )
        self._write_source_csv(result, files["source_index"])
        return {
            "station_start_m": unfolded.station_start_m,
            "station_start_text": station_text(unfolded.station_start_m),
            "station_end_m": unfolded.station_end_m,
            "station_end_text": station_text(unfolded.station_end_m),
            "resolution_m": unfolded.resolution_m,
            "image_shape": list(unfolded.image.shape),
            "coverage_gap_columns": int(np.count_nonzero(unfolded.gap_mask[0])),
            "overlap_columns_resolved": int(
                np.count_nonzero(unfolded.candidate_frame_count > 1)
            ),
            "repair_pixels": int(np.count_nonzero(unfolded.repair_mask)),
            "files": {
                key: self._relative(path) for key, path in files.items()
            },
        }

    def write(self, result: AnalysisResult, verify_recompute: bool = True) -> dict[str, object]:
        self.output_root.mkdir(parents=True, exist_ok=True)
        self.frames_dir.mkdir(parents=True, exist_ok=True)
        frame_outputs, source_block = self._write_frame_outputs(result)
        unfolded_output = self._write_unfolded_outputs(result)

        boundary_csv = self.output_root / "boundary_index.csv"
        replacement_csv = self.output_root / "direction_replacements.csv"
        boundary_count = self._write_boundary_csv(result, boundary_csv)
        replacement_count = self._write_replacement_csv(result, replacement_csv)

        marks = []
        for mark in result.unfolded.repair_marks:
            item = dict(mark)
            item["station_start_text"] = station_text(float(mark["station_start_m"]))
            item["station_end_text"] = station_text(float(mark["station_end_m"]))
            marks.append(item)
        segments = []
        for segment in result.seam_segments:
            item = dict(segment)
            item["station_start_text"] = station_text(
                float(segment["station_start_m"])
            )
            item["station_end_text"] = station_text(
                float(segment["station_end_m"])
            )
            segments.append(item)

        marks_path = self.output_root / "repair_marks.json"
        segments_path = self.output_root / "seam_segments.json"
        continuity_path = self.output_root / "texture_continuity.json"
        index_path = self.output_root / "unified_index.json"
        _json_write(marks_path, marks)
        _json_write(segments_path, segments)
        _json_write(continuity_path, result.continuity)
        unified_index = frame_unified_index(result.sample)
        for record in unified_index:
            record["smoothness_exceedance"] = bool(
                result.sample.smoothness[record["frame_id"]][1]
            )
        _json_write(index_path, unified_index)

        validation = validate_result(result, verify_recompute=verify_recompute)
        validation_path = self.output_root / "validation.json"
        _json_write(validation_path, validation)

        manifest_path = result.sample.root / result.sample.manifest["files"]["road_sample"]
        masks_path = result.sample.root / result.sample.manifest["files"]["masks"]
        trajectory_path = result.sample.root / result.sample.manifest["files"]["trajectory"]
        smoothness_path = result.sample.root / result.sample.manifest["files"]["smoothness"]
        frame_reports = []
        for report in result.frame_reports:
            item = dict(report)
            item["station_start_text"] = station_text(float(report["station_start_m"]))
            item["station_end_text"] = station_text(float(report["station_end_m"]))
            frame_reports.append(item)
        summary = {
            "frame_count": len(result.sample.frames),
            "station_start_m": float(result.unfolded.station_start_m),
            "station_start_text": station_text(result.unfolded.station_start_m),
            "station_end_m": float(result.unfolded.station_end_m),
            "station_end_text": station_text(result.unfolded.station_end_m),
            "missing_pixels": int(
                sum(report["completion"]["missing_pixels"] for report in frame_reports)
            ),
            "direction_replacement_pixels": replacement_count,
            "boundary_pixels": boundary_count,
            "repair_region_count": len(marks),
            "seam_risk_segment_count": len(segments),
            "texture_continuity_score": float(result.continuity["overall_score"]),
            "exceedance_count": int(
                len(result.continuity["exceed_items"]) + len(segments)
            ),
            "validation_passed": bool(validation["passed"]),
            "analysis_elapsed_seconds": float(result.elapsed_seconds),
        }
        report = {
            "schema_version": "road-inspection-report-v1",
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "input": {
                "sample_directory": self._relative(result.sample.root),
                "seed": int(result.sample.seed),
                "manifest": self._relative(result.sample.root / "manifest.json"),
                "file_sha256": {
                    "road_sample": file_hash(manifest_path),
                    "masks": file_hash(masks_path),
                    "trajectory": file_hash(trajectory_path),
                    "smoothness": file_hash(smoothness_path),
                },
                "band": result.sample.manifest["band"],
                "frame_definition": result.sample.manifest["frame"],
                "frame_index": unified_index,
                "smoothness_readings": [
                    {
                        "frame_id": frame.frame_id,
                        "iri_m_per_km": float(frame.iri_m_per_km),
                        "exceedance": bool(
                            result.sample.smoothness[frame.frame_id][1]
                        ),
                    }
                    for frame in result.sample.frames
                ],
            },
            "parameters": result.parameters.as_dict(),
            "summary": summary,
            "direction_field": {
                **source_block,
                "degraded_source_codes": {
                    "2": "one_sided_degraded",
                    "3": "low_confidence_fallback",
                    "4": "no_valid_support_fallback",
                },
                "frames": frame_reports,
                "files": frame_outputs,
            },
            "boundary_band": {
                "pixel_count": boundary_count,
                "file": self._relative(boundary_csv),
                "frame_station_indexed": True,
            },
            "completion": {
                "replacement_pixels": replacement_count,
                "replacement_file": self._relative(replacement_csv),
                "per_frame": [
                    {
                        "frame_id": report["frame_id"],
                        "missing_pixels": report["completion"]["missing_pixels"],
                        "replacement_pixels": report["completion"][
                            "replacement_pixels"
                        ],
                        "replacement_ratio": report["completion"][
                            "replacement_ratio"
                        ],
                    }
                    for report in frame_reports
                ],
            },
            "seam_risks": {
                "threshold": float(result.parameters.seam_ratio_threshold),
                "segments": segments,
                "file": self._relative(segments_path),
            },
            "repair_marks": {
                "marks": marks,
                "file": self._relative(marks_path),
                "projection": "single-owner station columns from trajectory",
            },
            "unfolded": unfolded_output,
            "texture_continuity": {
                **result.continuity,
                "file": self._relative(continuity_path),
            },
            "validation": {
                **validation,
                "file": self._relative(validation_path),
            },
            "outputs": {
                "report": self._relative(self.output_root / "report.json"),
                "report_markdown": self._relative(self.output_root / "report.md"),
            },
        }
        report_path = self.output_root / "report.json"
        _json_write(report_path, report)
        self._write_markdown(report, self.output_root / "report.md")
        return report

    def _write_markdown(self, report: dict[str, object], path: Path) -> None:
        summary = report["summary"]
        validation = report["validation"]
        continuity = report["texture_continuity"]
        lines = [
            "# 道路连续带修复复核报告",
            "",
            f"- 样本种子: `{report['input']['seed']}`",
            f"- 桩号范围: `{summary['station_start_text']}` - `{summary['station_end_text']}`",
            f"- 帧数 / 缺损像素: `{summary['frame_count']}` / `{summary['missing_pixels']}`",
            f"- 方向替代像素: `{summary['direction_replacement_pixels']}`",
            f"- 修复区域 / 接缝风险区段: `{summary['repair_region_count']}` / `{summary['seam_risk_segment_count']}`",
            f"- 纹理连续性评分: `{summary['texture_continuity_score']:.2f}`",
            f"- 真值验收: `{'通过' if validation['passed'] else '未通过'}`",
            "",
            "## 关键指标",
            "",
            f"- 有效区方向中位误差: `{validation['direction']['valid_median_error_deg']}°`",
            f"- 裂缝贯穿缺损区方向中位误差: `{validation['direction']['missing_crack_median_error_deg']}°`",
            f"- 缺损边界跳变下降: `{100.0 * validation['boundary_continuity']['median_jump_reduction_fraction']:.2f}%`",
            f"- 修复掩码桩号对齐 IoU: `{validation['station_alignment']['repair_mask_iou']}`",
            f"- 局部重算与全量重算一致: `{validation['local_recompute']['equivalent']}`",
            "",
            "## 接缝风险区段",
            "",
        ]
        if report["seam_risks"]["segments"]:
            for segment in report["seam_risks"]["segments"]:
                lines.append(
                    f"- `{segment['segment_id']}` {segment['station_start_text']} - "
                    f"{segment['station_end_text']}，最大跳变比 "
                    f"`{segment['max_jump_ratio']:.3f}`，像素 `{segment['pixel_count']}`"
                )
        else:
            lines.append("- 当前阈值下无超限区段。")
        lines.extend(
            [
                "",
                "## 纹理连续性复核",
                "",
                f"整体评分 `{continuity['overall_score']:.2f}`；"
                f"真实方向错乱 `{continuity['direction_conflict_count']}` 项，"
                f"低置信度复核 `{continuity['low_confidence_uncertain_count']}` 项。",
            ]
        )
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
