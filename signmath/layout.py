"""字幕排布：全量重排、局部重排与逐帧一致性比对。

局部重排只重算被修订片段及其相邻片段，其余片段直接沿用已有排布；
随后对同一份修订配置做全量重排，并逐帧比对两侧的遮挡判定与最优候选，
任何不一致都显式输出帧号与两侧差异项，绝不静默采用某一侧结果。
"""
from __future__ import annotations

from dataclasses import dataclass

from .assessment import SegmentVerdict, assess_segment
from .datasynth import Sample, SegmentConfig
from .segments import SegmentAggregate


@dataclass(frozen=True)
class FrameComparison:
    frame_index: int
    segment_index: int
    local_candidate_id: str
    full_candidate_id: str
    local_occludes: bool
    full_occludes: bool
    local_overlap_area: int
    full_overlap_area: int
    diffs: tuple[str, ...]


@dataclass(frozen=True)
class LayoutComparison:
    consistent: bool
    recomputed_segments: tuple[int, ...]
    reused_segments: tuple[int, ...]
    frame_diffs: tuple[FrameComparison, ...]


def _assess(
    index: int,
    sample: Sample,
    aggregates: list[SegmentAggregate],
    configs: dict,
) -> SegmentVerdict:
    config: SegmentConfig = configs[index]
    return assess_segment(
        aggregates[index],
        sample,
        config.font_name,
        config.view_name,
        sample.rules,
    )


def full_relayout(
    sample: Sample,
    aggregates: list[SegmentAggregate],
    configs: dict,
) -> dict[int, SegmentVerdict]:
    """对全部片段按当前配置重排。"""
    return {
        spec.index: _assess(spec.index, sample, aggregates, configs)
        for spec in sample.segments
    }


def local_relayout(
    sample: Sample,
    aggregates: list[SegmentAggregate],
    configs: dict,
    baseline: dict[int, SegmentVerdict],
    revised_index: int,
) -> tuple[dict[int, SegmentVerdict], LayoutComparison]:
    """只重算修订片段及其相邻片段，其余沿用 baseline。"""
    indices = [spec.index for spec in sample.segments]
    position = indices.index(revised_index)
    neighborhood = {
        indices[j]
        for j in range(max(0, position - 1), min(len(indices), position + 2))
    }

    local: dict[int, SegmentVerdict] = {}
    for index in indices:
        if index in neighborhood:
            local[index] = _assess(index, sample, aggregates, configs)
        else:
            local[index] = baseline[index]

    full = full_relayout(sample, aggregates, configs)
    comparison = compare_layouts(
        sample, local, full, sorted(neighborhood), indices
    )
    return local, comparison


def _frame_row(verdict: SegmentVerdict, frame_index: int):
    best = verdict.ranked_evaluations[0]
    for row in best.frame_occlusions:
        if row.frame_index == frame_index:
            return row
    raise KeyError(f"片段 {verdict.index} 缺少帧 {frame_index} 的遮挡行")


def compare_layouts(
    sample: Sample,
    local: dict[int, SegmentVerdict],
    full: dict[int, SegmentVerdict],
    recomputed: list[int],
    indices: list[int],
) -> LayoutComparison:
    """逐帧比对两侧最优候选与遮挡判定。"""
    reused = [index for index in indices if index not in recomputed]
    diffs: list[FrameComparison] = []

    for spec in sample.segments:
        left = local[spec.index]
        right = full[spec.index]
        for frame_index in spec.frames:
            left_row = _frame_row(left, frame_index)
            right_row = _frame_row(right, frame_index)
            row_diffs: list[str] = []
            if left.best_candidate_id != right.best_candidate_id:
                row_diffs.append(
                    f"最优候选 局部={left.best_candidate_id} "
                    f"全量={right.best_candidate_id}"
                )
            if left_row.occludes != right_row.occludes:
                row_diffs.append(
                    f"遮挡判定 局部={left_row.occludes} "
                    f"全量={right_row.occludes}"
                )
            if left_row.overlap_area != right_row.overlap_area:
                row_diffs.append(
                    f"重叠面积 局部={left_row.overlap_area} "
                    f"全量={right_row.overlap_area}"
                )
            if row_diffs:
                diffs.append(
                    FrameComparison(
                        frame_index=frame_index,
                        segment_index=spec.index,
                        local_candidate_id=left.best_candidate_id,
                        full_candidate_id=right.best_candidate_id,
                        local_occludes=left_row.occludes,
                        full_occludes=right_row.occludes,
                        local_overlap_area=left_row.overlap_area,
                        full_overlap_area=right_row.overlap_area,
                        diffs=tuple(row_diffs),
                    )
                )

    return LayoutComparison(
        consistent=not diffs,
        recomputed_segments=tuple(recomputed),
        reused_segments=tuple(reused),
        frame_diffs=tuple(diffs),
    )
