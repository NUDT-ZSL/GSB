from __future__ import annotations

import time
from dataclasses import dataclass

import numpy as np

from .completion import complete_frame
from .direction import estimate_direction_field, direction_source_label
from .scoring import score_station_window, score_texture_continuity
from .seams import detect_seam_risks, global_seam_segments
from .stitching import UnfoldedResult, stitch_frames
from .types import AnalysisParameters, FrameRecord, SampleData


@dataclass
class AnalysisResult:
    sample: SampleData
    parameters: AnalysisParameters
    frame_reports: list[dict[str, object]]
    unfolded: UnfoldedResult
    seam_segments: list[dict[str, object]]
    continuity: dict[str, object]
    elapsed_seconds: float
    recomputed_frame_ids: list[str]


class InspectionEngine:
    def __init__(self, sample: SampleData, parameters: AnalysisParameters | None = None):
        self.sample = sample
        self.parameters = parameters or AnalysisParameters()
        self.result: AnalysisResult | None = None

    def _stitch_and_score(self, recomputed_frame_ids: list[str], elapsed: float) -> AnalysisResult:
        unfolded = stitch_frames(self.sample, self.parameters)
        continuity = score_texture_continuity(self.sample, unfolded, self.parameters)
        segments = global_seam_segments(
            unfolded.seam_ratio,
            unfolded.seam_ratio,
            unfolded.seam_jump,
            unfolded.station_grid,
            unfolded.source_frame_index,
            unfolded.source_local_col,
            self.parameters.seam_ratio_threshold,
        )
        frame_reports = [self._frame_report(frame) for frame in self.sample.frames]
        self.result = AnalysisResult(
            sample=self.sample,
            parameters=self.parameters,
            frame_reports=frame_reports,
            unfolded=unfolded,
            seam_segments=segments,
            continuity=continuity,
            elapsed_seconds=elapsed,
            recomputed_frame_ids=recomputed_frame_ids,
        )
        return self.result

    def _frame_report(self, frame: FrameRecord) -> dict[str, object]:
        valid = frame.valid_mask
        missing = frame.missing_mask
        valid_scores = frame.confidence[valid]
        missing_scores = frame.confidence[missing]
        source_counts = {
            direction_source_label(source): int(
                np.count_nonzero(frame.direction_source == source)
            )
            for source in range(1, 5)
        }
        boundary_rows, boundary_cols = np.nonzero(frame.boundary_mask)
        return {
            "frame_id": frame.frame_id,
            "frame_index": frame.index,
            "station_start_m": float(frame.station_start),
            "station_end_m": float(frame.station_end),
            "iri_m_per_km": float(frame.iri_m_per_km),
            "direction": {
                "valid_mean_confidence": float(np.mean(valid_scores))
                if valid_scores.size
                else 0.0,
                "missing_mean_confidence": float(np.mean(missing_scores))
                if missing_scores.size
                else 0.0,
                "reliable_valid_fraction": float(
                    np.count_nonzero(
                        (frame.direction_source == 1) & valid
                    )
                    / max(1, np.count_nonzero(valid))
                ),
                "source_counts": source_counts,
                "angle_range_deg": [0.0, 180.0],
                "periodicity": "pi",
            },
            "boundary_band": {
                "pixel_count": int(boundary_rows.size),
                "row_range": [
                    int(boundary_rows.min()) if boundary_rows.size else -1,
                    int(boundary_rows.max()) if boundary_rows.size else -1,
                ],
                "station_start_m": float(np.min(frame.station_map[boundary_cols]))
                if boundary_cols.size
                else float("nan"),
                "station_end_m": float(np.max(frame.station_map[boundary_cols]))
                if boundary_cols.size
                else float("nan"),
            },
            "completion": {
                "missing_pixels": int(np.count_nonzero(missing)),
                "replacement_pixels": int(frame.replacement_count),
                "replacement_ratio": float(
                    frame.replacement_count / max(1, np.count_nonzero(missing))
                ),
                "diffusion_strength": float(self.parameters.diffusion_strength),
                "edge_tolerance_deg": float(self.parameters.edge_tolerance_deg),
            },
            "seam": {
                "boundary_pixels": int(np.count_nonzero(frame.boundary_mask)),
                "risk_pixels": int(np.count_nonzero(frame.seam_mask)),
                "risk_ratio": float(
                    np.count_nonzero(frame.seam_mask)
                    / max(1, np.count_nonzero(frame.boundary_mask))
                ),
                "max_ratio": float(
                    np.max(frame.seam_ratio[frame.boundary_mask])
                )
                if np.any(frame.boundary_mask)
                else 0.0,
                "mean_ratio": float(
                    np.mean(frame.seam_ratio[frame.boundary_mask])
                )
                if np.any(frame.boundary_mask)
                else 0.0,
                "before_mean_ratio": frame.seam_before_mean_ratio,
                "before_mean_jump": frame.seam_before_mean_jump,
                "after_mean_jump": frame.seam_after_mean_jump,
                "jump_reduction_fraction": frame.seam_jump_reduction_fraction,
            },
        }

    def run_full(
        self, parameters: AnalysisParameters | None = None
    ) -> AnalysisResult:
        if parameters is not None:
            self.parameters = parameters
        started = time.perf_counter()
        for frame in self.sample.frames:
            estimate_direction_field(frame, self.parameters)
            complete_frame(frame, self.parameters)
            detect_seam_risks(frame, self.parameters)
        elapsed = time.perf_counter() - started
        return self._stitch_and_score(
            [frame.frame_id for frame in self.sample.frames],
            elapsed,
        )

    def affected_frame_indices(self, station_start: float, station_end: float) -> list[int]:
        low = min(station_start, station_end)
        high = max(station_start, station_end)
        indices = [
            frame.index
            for frame in self.sample.frames
            if frame.station_start <= high and frame.station_end >= low
        ]
        if not indices:
            nearest = min(
                self.sample.frames,
                key=lambda frame: abs(
                    (frame.station_start + frame.station_end) / 2.0
                    - (low + high) / 2.0
                ),
            )
            indices = [nearest.index]
        return indices

    def recompute_station_window(
        self,
        station_start: float,
        station_end: float,
        parameters: AnalysisParameters,
    ) -> AnalysisResult:
        self.parameters = parameters
        indices = self.affected_frame_indices(station_start, station_end)
        started = time.perf_counter()
        recomputed = []
        for index in indices:
            frame = self.sample.frames[index]
            estimate_direction_field(frame, parameters)
            complete_frame(frame, parameters)
            detect_seam_risks(frame, parameters)
            recomputed.append(frame.frame_id)
        elapsed = time.perf_counter() - started
        return self._stitch_and_score(recomputed, elapsed)

    def select_frame(self, station_m: float) -> FrameRecord:
        candidates = [
            frame
            for frame in self.sample.frames
            if frame.station_start <= station_m <= frame.station_end
        ]
        if not candidates:
            candidates = self.sample.frames
        return min(
            candidates,
            key=lambda frame: abs(
                (frame.station_start + frame.station_end) / 2.0 - station_m
            ),
        )

    def current_segment_score(
        self, station_start: float, station_end: float
    ) -> dict[str, object]:
        if self.result is None:
            raise RuntimeError("尚未运行分析")
        return score_station_window(
            self.result.unfolded,
            self.result.continuity,
            station_start,
            station_end,
        )
