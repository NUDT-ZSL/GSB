"""候选字幕矩形枚举、遮挡判定与视线跳变评分。

候选矩形只由安全区规则、字号档与允许位置枚举产生；是否压住关键区域
一律使用检测框计算。真值的掌根/指尖框仅用于事后标注遮挡部位。
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .config import FontTier, Rules, Slot, ViewProfile
from .datasynth import HandTruth, Sample
from .geometry import Rect, intersection, intersection_area
from .segments import SegmentAggregate


@dataclass(frozen=True)
class Candidate:
    candidate_id: str
    slot_name: str
    font_name: str
    rect: Rect
    inside_safe_area: bool


@dataclass(frozen=True)
class FrameOcclusion:
    frame_index: int
    overlap_area: int
    overlap_ratio: float
    occludes: bool
    parts: tuple[str, ...]


@dataclass(frozen=True)
class CandidateEvaluation:
    candidate: Candidate
    segment_overlap_area: int
    segment_overlap_ratio: float
    occludes_union: bool
    gaze_jump_deg: float
    composite_score: float
    frame_occlusions: tuple[FrameOcclusion, ...]


def _anchor_rect(slot: Slot, font: FontTier, text: str, rules: Rules) -> Rect:
    width = len(text) * font.char_width
    height = font.line_height
    safe = rules.safe_area

    if slot.h_anchor == "left":
        x = safe.left
    elif slot.h_anchor == "right":
        x = safe.right - width
    else:
        x = (rules.frame_width - width) // 2

    if slot.v_anchor == "bottom":
        y = slot.y - height
    else:
        y = slot.y
    return Rect(x, y, width, height)


def enumerate_candidates(text: str, rules: Rules) -> list[Candidate]:
    """枚举 全部允许位置 × 全部字号档 的候选，不允许漏枚举。"""
    candidates: list[Candidate] = []
    safe = rules.safe_area
    for slot in rules.allowed_slots:
        for font in rules.font_tiers:
            rect = _anchor_rect(slot, font, text, rules)
            inside = (
                rect.x >= safe.left
                and rect.x2 <= safe.right
                and rect.y >= safe.top
                and rect.y2 <= safe.bottom
            )
            candidates.append(
                Candidate(
                    candidate_id=f"{slot.name}|{font.name}",
                    slot_name=slot.name,
                    font_name=font.name,
                    rect=rect,
                    inside_safe_area=inside,
                )
            )
    return candidates


def _occlusion_parts(
    sample: Sample, frame_index: int, rect: Rect
) -> tuple[str, ...]:
    """命中的手部部位（指尖/掌根）；使用真值仅作部位标注。"""
    truth: HandTruth = sample.hand_truth[frame_index]
    parts: list[str] = []
    if not intersection(rect, truth.fingertip).is_empty:
        parts.append("指尖")
    if not intersection(rect, truth.palm).is_empty:
        parts.append("掌根")
    return tuple(parts)


def evaluate_candidate(
    candidate: Candidate,
    aggregate: SegmentAggregate,
    sample: Sample,
    view: ViewProfile,
    rules: Rules,
) -> CandidateEvaluation:
    """计算候选对片段的遮挡、逐帧遮挡表与视线跳变评分。"""
    rect = candidate.rect
    frame_rows: list[FrameOcclusion] = []
    segment_overlap = 0

    for offset, frame_index in enumerate(aggregate.frames):
        key_bbox = aggregate.frame_bboxes[offset]
        area = intersection_area(rect, key_bbox)
        ratio = area / rect.area if rect.area else 0.0
        parts = _occlusion_parts(sample, frame_index, rect) if area > 0 else ()
        frame_rows.append(
            FrameOcclusion(
                frame_index=frame_index,
                overlap_area=area,
                overlap_ratio=ratio,
                occludes=area > 0,
                parts=parts,
            )
        )
        segment_overlap = max(segment_overlap, area)

    segment_ratio = segment_overlap / rect.area if rect.area else 0.0
    gaze = gaze_jump_angle(rect, aggregate.union_bbox, view)
    composite = (
        rules.overlap_weight * segment_ratio + rules.gaze_weight * gaze
    )
    return CandidateEvaluation(
        candidate=candidate,
        segment_overlap_area=segment_overlap,
        segment_overlap_ratio=segment_ratio,
        occludes_union=segment_overlap > 0,
        gaze_jump_deg=gaze,
        composite_score=composite,
        frame_occlusions=tuple(frame_rows),
    )


def gaze_jump_angle(
    subtitle_rect: Rect, key_rect: Rect, view: ViewProfile
) -> float:
    """等效注视跳动角（度）。

    把字幕中心与关键区域中心按像素间距映射到观看距离下的视线平面，
    并加入字幕行高这一垂直跨度，得到往返注视的等效角：
        物理跨度(mm) = sqrt((中心距像素)^2 + 行高^2) × 像素点距
        跳动角(度)   = atan(物理跨度 / 观看距离) × 180 / π
    关键区域为空时退化为只按字幕行高估算。
    """
    sub_cx, sub_cy = subtitle_rect.center
    if key_rect.is_empty:
        pixel_distance = float(subtitle_rect.h)
    else:
        key_cx, key_cy = key_rect.center
        pixel_distance = float(
            np.hypot(sub_cx - key_cx, sub_cy - key_cy)
        )
    effective = float(
        np.hypot(pixel_distance, subtitle_rect.h)
    )
    physical_mm = effective * view.pixel_pitch_mm
    return float(np.degrees(np.arctan(physical_mm / view.distance_mm)))


def rank_evaluations(
    evaluations: list[CandidateEvaluation],
) -> list[CandidateEvaluation]:
    """合成评分升序排序；同分时优先更小行高，再按候选编号保证确定性。"""
    return sorted(
        evaluations,
        key=lambda item: (
            item.composite_score,
            item.candidate.rect.h,
            item.candidate.candidate_id,
        ),
    )


def evaluate_segment(
    aggregate: SegmentAggregate,
    sample: Sample,
    font_name: str,
    view_name: str,
    rules: Rules,
) -> list[CandidateEvaluation]:
    """枚举并评估一个片段在给定视角档下的全部候选。

    候选必须覆盖全部允许位置与全部字号档（业务要求 4），因此这里不按
    当前字号过滤；``font_name`` 仅用于在排序同分、同档候选之间标记当前
    配置档，视角档决定跳变角的物理映射。
    """
    view = rules.view(view_name)
    candidates = enumerate_candidates(aggregate.label, rules)
    evaluations = [
        evaluate_candidate(candidate, aggregate, sample, view, rules)
        for candidate in candidates
        if candidate.inside_safe_area
    ]
    return rank_evaluations(evaluations)
