from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .types import AnalysisParameters, SampleData
from .utils import connected_components


@dataclass
class UnfoldedResult:
    image: np.ndarray
    direction: np.ndarray
    confidence: np.ndarray
    support_confidence: np.ndarray
    repair_mask: np.ndarray
    boundary_mask: np.ndarray
    seam_ratio: np.ndarray
    seam_jump: np.ndarray
    station_grid: np.ndarray
    source_frame_index: np.ndarray
    source_local_col: np.ndarray
    ownership_score: np.ndarray
    candidate_frame_count: np.ndarray
    gap_mask: np.ndarray
    repair_labels: np.ndarray
    repair_marks: list[dict[str, object]]
    frame_ids: list[str]
    station_start_m: float
    station_end_m: float
    resolution_m: float


def _frame_column_widths(sample: SampleData) -> float:
    widths = []
    for frame in sample.frames:
        differences = np.diff(frame.station_map.astype(np.float64))
        positive = differences[differences > 1e-7]
        widths.extend(positive.tolist())
    if not widths:
        return 1.0 / sample.px_per_m
    return float(np.median(widths))


def _stational_owner_map(
    sample: SampleData,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    station_start = min(frame.station_start for frame in sample.frames)
    station_end = max(frame.station_end for frame in sample.frames)
    resolution = _frame_column_widths(sample)
    column_count = int(round((station_end - station_start) / resolution)) + 1
    station_grid = station_start + np.arange(column_count, dtype=np.float64) * resolution
    scores = np.full(column_count, -1.0, dtype=np.float64)
    owners = np.full(column_count, -1, dtype=np.int32)
    owner_local_cols = np.full(column_count, -1, dtype=np.int32)
    duplicate_candidates = np.zeros(column_count, dtype=np.int32)

    for frame_index, frame in enumerate(sample.frames):
        local_cols = np.arange(frame.width, dtype=np.int32)
        mapped = np.rint(
            (frame.station_map.astype(np.float64) - station_start) / resolution
        ).astype(np.int32)
        valid = (mapped >= 0) & (mapped < column_count)
        mapped = mapped[valid]
        local_cols = local_cols[valid]
        edge_distance = np.minimum(
            local_cols,
            frame.width - 1 - local_cols,
        ).astype(np.float64)
        quality = edge_distance + 1.0 / (frame.index + 2.0)
        duplicate_candidates[mapped] += 1
        improved = quality > scores[mapped]
        winners = mapped[improved]
        scores[winners] = quality[improved]
        owners[winners] = frame_index
        owner_local_cols[winners] = local_cols[improved]
    return station_grid, owners, owner_local_cols, scores, duplicate_candidates


def _repair_marks(
    sample: SampleData,
    result_image: np.ndarray,
    repair_mask: np.ndarray,
    source_frame_index: np.ndarray,
    source_local_col: np.ndarray,
    frame_ids: list[str],
    station_grid: np.ndarray,
) -> tuple[np.ndarray, list[dict[str, object]]]:
    labels, components = connected_components(repair_mask, connectivity=8)
    marks: list[dict[str, object]] = []
    ordered = sorted(
        [
            (
                int(np.min(xs)),
                int(np.min(ys)),
                ys,
                xs,
                int(labels[ys[0], xs[0]]),
            )
            for ys, xs in components
            if ys.size
        ],
        key=lambda item: (item[0], item[1]),
    )
    for mark_index, (col_start, row_start, ys, xs, region_label) in enumerate(
        ordered, start=1
    ):
        frame_values = source_frame_index[ys, xs]
        valid_sources = frame_values[frame_values >= 0]
        source_ids = sorted({frame_ids[int(index)] for index in valid_sources})
        station_values = station_grid[xs]
        finite_station = station_values[np.isfinite(station_values)]
        replacement_pixels = 0
        for frame_index in np.unique(valid_sources):
            if frame_index < 0:
                continue
            selected = valid_sources == frame_index
            local_cols = source_local_col[ys[selected], xs[selected]]
            local_rows = ys[selected]
            replacement_pixels += int(
                np.count_nonzero(
                    sample.frames[int(frame_index)].direction_replaced[
                        local_rows, local_cols
                    ]
                )
            )
        if finite_station.size:
            station_start = float(np.min(finite_station))
            station_end = float(np.max(finite_station))
        else:
            station_start = float("nan")
            station_end = float("nan")
        marks.append(
            {
                "repair_id": f"RM-{mark_index:04d}",
                "region_label": int(region_label),
                "pixel_count": int(ys.size),
                "row_start": int(np.min(ys)),
                "row_end": int(np.max(ys)),
                "unfolded_col_start": int(np.min(xs)),
                "unfolded_col_end": int(np.max(xs)),
                "station_start_m": station_start,
                "station_end_m": station_end,
                "source_frame_ids": source_ids,
                "replacement_pixels": replacement_pixels,
                "marker_rgb": [255, 146, 48],
            }
        )
    return labels.astype(np.int32), marks


def stitch_frames(
    sample: SampleData, parameters: AnalysisParameters
) -> UnfoldedResult:
    (
        station_grid,
        owners,
        owner_local_cols,
        ownership_score,
        duplicate_candidates,
    ) = _stational_owner_map(sample)
    column_count = station_grid.size
    height = sample.frames[0].height
    frame_ids = [frame.frame_id for frame in sample.frames]

    image = np.full((height, column_count), 0.20, dtype=np.float32)
    direction = np.full((height, column_count), np.nan, dtype=np.float32)
    confidence = np.zeros((height, column_count), dtype=np.float32)
    support_confidence = np.zeros((height, column_count), dtype=np.float32)
    repair_mask = np.zeros((height, column_count), dtype=bool)
    boundary_mask = np.zeros((height, column_count), dtype=bool)
    seam_ratio = np.zeros((height, column_count), dtype=np.float32)
    seam_jump = np.zeros((height, column_count), dtype=np.float32)
    source_frame_index = np.full((height, column_count), -1, dtype=np.int16)
    source_local_col = np.full((height, column_count), -1, dtype=np.int32)
    gap_mask = np.ones((height, column_count), dtype=bool)

    for global_col in range(column_count):
        owner = int(owners[global_col])
        if owner < 0:
            continue
        local_col = int(owner_local_cols[global_col])
        frame = sample.frames[owner]
        image[:, global_col] = frame.repaired[:, local_col]
        direction[:, global_col] = frame.corrected_direction[:, local_col]
        confidence[:, global_col] = frame.confidence[:, local_col]
        support_confidence[:, global_col] = frame.support_confidence[:, local_col]
        repair_mask[:, global_col] = frame.missing_mask[:, local_col]
        boundary_mask[:, global_col] = frame.boundary_mask[:, local_col]
        seam_ratio[:, global_col] = frame.seam_ratio[:, local_col]
        seam_jump[:, global_col] = frame.seam_jump[:, local_col]
        source_frame_index[:, global_col] = owner
        source_local_col[:, global_col] = local_col
        gap_mask[:, global_col] = False

    repair_labels, repair_marks = _repair_marks(
        sample,
        image,
        repair_mask,
        source_frame_index,
        source_local_col,
        frame_ids,
        station_grid,
    )

    return UnfoldedResult(
        image=np.clip(image, 0.0, 1.0),
        direction=direction,
        confidence=confidence,
        support_confidence=support_confidence,
        repair_mask=repair_mask,
        boundary_mask=boundary_mask,
        seam_ratio=seam_ratio,
        seam_jump=seam_jump,
        station_grid=station_grid,
        source_frame_index=source_frame_index,
        source_local_col=source_local_col,
        ownership_score=ownership_score,
        candidate_frame_count=duplicate_candidates,
        gap_mask=gap_mask,
        repair_labels=repair_labels,
        repair_marks=repair_marks,
        frame_ids=frame_ids,
        station_start_m=float(station_grid[0]),
        station_end_m=float(station_grid[-1]),
        resolution_m=float(station_grid[1] - station_grid[0])
        if station_grid.size > 1
        else 1.0 / sample.px_per_m,
    )


def unfolded_source_records(
    unfolded: UnfoldedResult, frame_ids: list[str]
) -> list[dict[str, object]]:
    records = []
    for index, station in enumerate(unfolded.station_grid):
        frame_index = int(unfolded.source_frame_index[0, index])
        gap = bool(unfolded.gap_mask[0, index])
        records.append(
            {
                "unfolded_col": index,
                "station_m": float(station),
                "frame_id": "" if frame_index < 0 else frame_ids[frame_index],
                "local_col": int(unfolded.source_local_col[0, index]),
                "ownership_score": float(unfolded.ownership_score[index]),
                "gap": gap,
            }
        )
    return records
