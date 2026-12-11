from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterable

import numpy as np

from .geo import bearing_deg
from .inputs import Landmark, Task, TerrainSegment, angle_delta, wrap_deg


RESOLUTION_PER_DEG = 20
PANORAMA_SAMPLES = 360 * RESOLUTION_PER_DEG


@dataclass(slots=True)
class FrameSample:
    angles_deg: np.ndarray
    heights_m: np.ndarray
    kinds: np.ndarray
    segment_ids: list[str]
    coverage: np.ndarray
    ridge_y_norm: np.ndarray
    ridge_rendered: np.ndarray


class TerrainModel:
    """A single 360-degree terrain truth shared by every direction of one task."""

    def __init__(self, task: Task) -> None:
        self.task = task
        self.n = PANORAMA_SAMPLES
        self.angles = np.linspace(0.0, 360.0, self.n, endpoint=False, dtype=np.float64)
        self.raw_heights = np.full(self.n, np.nan, dtype=np.float64)
        self.coverage = np.zeros(self.n, dtype=bool)
        self.segment_ids = np.full(self.n, "", dtype=object)
        self.aspects = np.full(self.n, "", dtype=object)
        self.pitch_min = np.full(self.n, np.nan, dtype=np.float64)
        self.pitch_max = np.full(self.n, np.nan, dtype=np.float64)
        self.segments = sorted(task.terrain_segments, key=lambda item: item.center_deg)
        self.segment_by_id = {segment.segment_id: segment for segment in self.segments}
        self._build()

    def _build(self) -> None:
        for segment in self.segments:
            self._rasterize_segment(segment)
        if np.any(np.isnan(self.raw_heights)):
            self._fill_gaps()
        self.smooth_heights = self._circular_smooth(self.raw_heights, 61)
        long_average = self._circular_smooth(self.raw_heights, 1201)
        self.relative_relief = self.smooth_heights - long_average
        self.kinds = np.zeros(self.n, dtype=np.int8)
        self.kinds[self.relative_relief > 18.0] = 1
        self.kinds[self.relative_relief < -18.0] = 2
        valid_values = self.raw_heights[self.coverage]
        if valid_values.size:
            self.lo_height = float(np.percentile(valid_values, 2))
            self.hi_height = float(np.percentile(valid_values, 98))
        else:
            self.lo_height = 0.0
            self.hi_height = 1.0
        if self.hi_height - self.lo_height < 1.0:
            self.hi_height = self.lo_height + 1.0
        self.control_points = self._build_control_points()

    def _rasterize_segment(self, segment: TerrainSegment) -> None:
        span = segment.span_deg
        step = 360.0 / self.n
        sample_count = max(2, int(round(span / step)) + 1)
        local_angles = np.linspace(
            segment.azimuth_start_deg,
            segment.azimuth_start_deg + span,
            sample_count,
        )
        local_heights = np.interp(
            np.linspace(0.0, 1.0, sample_count),
            np.linspace(0.0, 1.0, len(segment.heights_m)),
            np.asarray(segment.heights_m, dtype=np.float64),
        )
        for angle, height in zip(local_angles, local_heights):
            index = int(round(wrap_deg(angle) * RESOLUTION_PER_DEG)) % self.n
            if not self.coverage[index]:
                self.raw_heights[index] = height
                self.coverage[index] = True
                self.segment_ids[index] = segment.segment_id
                self.pitch_min[index] = segment.pitch_min_deg
                self.pitch_max[index] = segment.pitch_max_deg
                if segment.slope_aspects:
                    relative = (angle - segment.azimuth_start_deg) % 360.0
                    fraction = min(1.0, max(0.0, relative / max(span, 1e-9)))
                    aspect_index = min(
                        len(segment.slope_aspects) - 1,
                        int(round(fraction * (len(segment.slope_aspects) - 1))),
                    )
                    self.aspects[index] = segment.slope_aspects[aspect_index]
    def _fill_gaps(self) -> None:
        valid_indices = np.flatnonzero(self.coverage)
        if valid_indices.size == 0:
            self.raw_heights[:] = 0.0
            self.coverage[:] = False
            self.segment_ids[:] = ""
            self.pitch_min[:] = -15.0
            self.pitch_max[:] = 35.0
            return
        valid_angles = valid_indices / RESOLUTION_PER_DEG
        extended_angles = np.concatenate([valid_angles - 360.0, valid_angles, valid_angles + 360.0])
        extended_heights = np.concatenate(
            [
                self.raw_heights[valid_indices],
                self.raw_heights[valid_indices],
                self.raw_heights[valid_indices],
            ]
        )
        gap_indices = np.flatnonzero(~self.coverage)
        gap_angles = gap_indices / RESOLUTION_PER_DEG
        self.raw_heights[gap_indices] = np.interp(
            gap_angles, extended_angles, extended_heights
        )
        nearest = np.searchsorted(extended_angles, gap_angles)
        nearest = np.clip(nearest, 1, len(extended_angles) - 1)
        left = extended_angles[nearest - 1]
        right = extended_angles[nearest]
        nearest_valid = np.where(
            (gap_angles - left) <= (right - gap_angles),
            valid_indices[(nearest - 1) % valid_indices.size],
            valid_indices[nearest % valid_indices.size],
        )
        self.segment_ids[gap_indices] = self.segment_ids[nearest_valid]
        self.aspects[gap_indices] = self.aspects[nearest_valid]
        self.pitch_min[gap_indices] = self.pitch_min[nearest_valid]
        self.pitch_max[gap_indices] = self.pitch_max[nearest_valid]

    @staticmethod
    def _circular_smooth(values: np.ndarray, kernel_size: int) -> np.ndarray:
        kernel_size = max(3, int(kernel_size) | 1)
        pad = kernel_size // 2
        padded = np.concatenate([values[-pad:], values, values[:pad]])
        kernel = np.ones(kernel_size, dtype=np.float64) / kernel_size
        return np.convolve(padded, kernel, mode="same")[pad:-pad]

    def _build_control_points(self) -> list[dict[str, object]]:
        points: list[dict[str, object]] = []
        gradient = np.gradient(self.smooth_heights)
        for index in range(self.n):
            previous = int((index - 1) % self.n)
            following = int((index + 1) % self.n)
            is_transition = self.kinds[index] != self.kinds[previous]
            curvature_turn = (
                self.kinds[index] == 1
                and np.sign(gradient[previous]) != np.sign(gradient[following])
                and abs(gradient[index]) > 0.05
            )
            if is_transition or curvature_turn:
                points.append(
                    {
                        "point_id": f"RP{len(points) + 1:04d}",
                        "azimuth_deg": float(index / RESOLUTION_PER_DEG),
                        "height_m": float(self.smooth_heights[index]),
                        "kind": self._kind_name(int(self.kinds[index])),
                        "segment_id": str(self.segment_ids[index]),
                    }
                )
        if not points:
            for index in range(0, self.n, 360):
                points.append(
                    {
                        "point_id": f"RP{len(points) + 1:04d}",
                        "azimuth_deg": float(index / RESOLUTION_PER_DEG),
                        "height_m": float(self.smooth_heights[index]),
                        "kind": self._kind_name(int(self.kinds[index])),
                        "segment_id": str(self.segment_ids[index]),
                    }
                )
        return points

    @staticmethod
    def _kind_name(kind: int) -> str:
        return {1: "ridge", 2: "valley"}.get(kind, "slope")

    def _indices_for_span(self, center: float, span: float) -> np.ndarray:
        count = max(2, int(math.ceil(span * RESOLUTION_PER_DEG)) + 1)
        return np.rint(
            ((center - span / 2.0 + np.linspace(0.0, span, count)) % 360.0)
            * RESOLUTION_PER_DEG
        ).astype(int) % self.n

    def sample_profile(self, center: float, fov: float, width: int) -> FrameSample:
        width = max(2, int(width))
        angles = center - fov / 2.0 + (np.arange(width) + 0.5) * fov / width
        indices = np.rint((angles % 360.0) * RESOLUTION_PER_DEG).astype(int) % self.n
        heights = self.smooth_heights[indices]
        normalized = np.clip(
            (heights - self.lo_height) / (self.hi_height - self.lo_height), 0.0, 1.0
        )
        y_norm = 0.70 - 0.44 * normalized
        return FrameSample(
            angles_deg=angles,
            heights_m=heights,
            kinds=self.kinds[indices],
            segment_ids=[str(self.segment_ids[index]) for index in indices],
            coverage=self.coverage[indices],
            ridge_y_norm=y_norm,
            ridge_rendered=self.kinds[indices] == 1,
        )

    def kind_at(self, angle: float) -> str:
        index = int(round(wrap_deg(angle) * RESOLUTION_PER_DEG)) % self.n
        return self._kind_name(int(self.kinds[index]))

    def segment_at(self, angle: float) -> TerrainSegment | None:
        index = int(round(wrap_deg(angle) * RESOLUTION_PER_DEG)) % self.n
        return self.segment_by_id.get(str(self.segment_ids[index]))

    def coverage_fraction(self, center: float, fov: float) -> float:
        indices = self._indices_for_span(center, fov)
        return float(np.mean(self.coverage[indices]))

    def gap_spans(self, center: float, fov: float) -> list[dict[str, float]]:
        indices = self._indices_for_span(center, fov)
        covered = self.coverage[indices]
        spans: list[dict[str, float]] = []
        start: int | None = None
        for offset, is_covered in enumerate(covered):
            if not is_covered and start is None:
                start = offset
            if is_covered and start is not None:
                spans.append(
                    {
                        "start_offset_deg": (start / max(1, len(covered) - 1)) * fov - fov / 2.0,
                        "end_offset_deg": (offset / max(1, len(covered) - 1)) * fov - fov / 2.0,
                    }
                )
                start = None
        if start is not None:
            spans.append(
                {
                    "start_offset_deg": (start / max(1, len(covered) - 1)) * fov - fov / 2.0,
                    "end_offset_deg": fov / 2.0,
                }
            )
        return spans

    def pitch_range(self, center: float, fov: float) -> tuple[float, float]:
        indices = self._indices_for_span(center, fov)
        minimum = self.pitch_min[indices]
        maximum = self.pitch_max[indices]
        min_value = float(np.nanmin(minimum)) if np.any(~np.isnan(minimum)) else -15.0
        max_value = float(np.nanmax(maximum)) if np.any(~np.isnan(maximum)) else 35.0
        return min_value, max_value

    def frame_control_points(self, center: float, fov: float) -> list[dict[str, object]]:
        selected: list[dict[str, object]] = []
        for point in self.control_points:
            delta = angle_delta(float(point["azimuth_deg"]), center)
            if abs(delta) <= fov / 2.0 + 1e-9:
                item = dict(point)
                item["relative_deg"] = delta
                item["x_norm"] = 0.5 + delta / fov
                selected.append(item)
        return selected

    def segment_ids_in_frame(self, center: float, fov: float) -> list[str]:
        indices = self._indices_for_span(center, fov)
        seen: set[str] = set()
        result: list[str] = []
        for index in indices:
            segment_id = str(self.segment_ids[index])
            if segment_id and segment_id not in seen:
                seen.add(segment_id)
                result.append(segment_id)
        return result

    def landmark_bearing(self, landmark: Landmark) -> float | None:
        if not landmark.valid_coordinates:
            return None
        assert landmark.lat is not None and landmark.lon is not None
        return bearing_deg(
            self.task.observer.lat,
            self.task.observer.lon,
            landmark.lat,
            landmark.lon,
        )

    def rescue_bearing(self) -> float | None:
        point = self.task.rescue_point
        if not (
            math.isfinite(point.lat)
            and math.isfinite(point.lon)
            and -90.0 <= point.lat <= 90.0
            and -180.0 <= point.lon <= 180.0
        ):
            return None
        if (
            abs(point.lat - self.task.observer.lat) < 1e-9
            and abs(point.lon - self.task.observer.lon) < 1e-9
        ):
            return None
        return bearing_deg(
            self.task.observer.lat,
            self.task.observer.lon,
            point.lat,
            point.lon,
        )

    def landmark_height_norm(self, landmark: Landmark) -> float:
        if landmark.elevation_m is None:
            return 0.5
        return float(
            np.clip(
                (landmark.elevation_m - self.lo_height)
                / max(1.0, self.hi_height - self.lo_height),
                0.0,
                1.0,
            )
        )

    def terrain_segment_payload(self) -> Iterable[dict[str, object]]:
        for segment in self.task.terrain_segments:
            yield {
                "segment_id": segment.segment_id,
                "azimuth_start_deg": segment.azimuth_start_deg,
                "azimuth_end_deg": segment.azimuth_end_deg,
                "pitch_min_deg": segment.pitch_min_deg,
                "pitch_max_deg": segment.pitch_max_deg,
                "version": segment.version,
                "heights_m": segment.heights_m,
                "slope_aspects": segment.slope_aspects,
            }
