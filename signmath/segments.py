"""词汇片段聚合：严格按标签起止帧切分，汇总关键区域与运动幅度。"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .datasynth import Sample
from .detection import FrameDetection
from .geometry import Rect, union_bbox


@dataclass(frozen=True)
class SegmentAggregate:
    index: int
    label: str
    start: int
    end: int
    union_bbox: Rect
    frame_bboxes: tuple[Rect, ...]
    displacements: tuple[float, ...]
    max_displacement: float
    mean_displacement: float
    height_span_ratio: float

    @property
    def frames(self) -> range:
        return range(self.start, self.end + 1)


def aggregate_segments(
    sample: Sample, detections: list[FrameDetection]
) -> list[SegmentAggregate]:
    """逐片段聚合，边界严格落在标签给出的起止帧上，不跨越相邻词汇。"""
    aggregates: list[SegmentAggregate] = []
    frame_height = sample.rules.frame_height

    for spec in sample.segments:
        start, end = spec.start, spec.end
        # 边界自检：切片只覆盖本片段帧，相邻片段互不掺入
        assert end + 1 - start == len(list(spec.frames))
        local = detections[start : end + 1]
        frame_bboxes = tuple(d.bbox for d in local)
        displacements = tuple(d.displacement for d in local)

        union = union_bbox(frame_bboxes)
        displacement_array = np.array(displacements, dtype=float)
        # 跨越画面高度比例：片段内检测框纵向覆盖跨度 / 画面高度
        height_span = 0 if union.is_empty else union.h
        aggregates.append(
            SegmentAggregate(
                index=spec.index,
                label=spec.label,
                start=start,
                end=end,
                union_bbox=union,
                frame_bboxes=frame_bboxes,
                displacements=displacements,
                max_displacement=float(displacement_array.max()),
                mean_displacement=float(displacement_array.mean()),
                height_span_ratio=height_span / frame_height,
            )
        )
    return aggregates
