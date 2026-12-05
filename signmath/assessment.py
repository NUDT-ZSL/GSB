"""逐片段观感适配结论、不达标帧清单与整改建议。

达标条件（业务要求 6）：最优候选的重叠比例为零，且视线跳变评分不超过
``gaze_pass_threshold_deg``。片段级结论必须与逐帧遮挡判定表逐项自洽，
本模块在构建结论时做显式断言，不一致直接报错而不是静默吞掉。
"""
from __future__ import annotations

from dataclasses import dataclass

from .config import DEFAULT_RULES, Rules
from .datasynth import Sample
from .segments import SegmentAggregate
from .subtitles import CandidateEvaluation, evaluate_segment


@dataclass(frozen=True)
class FailingFrame:
    frame_index: int
    overlap_area: int
    overlap_ratio: float
    parts: tuple[str, ...]


@dataclass(frozen=True)
class Remediation:
    achievable: bool
    font_name: str | None
    view_name: str | None
    slot_name: str | None
    gaze_jump_deg: float | None
    note: str


@dataclass(frozen=True)
class SegmentVerdict:
    index: int
    label: str
    start: int
    end: int
    font_name: str
    view_name: str
    passed: bool
    best_candidate_id: str
    best_slot_name: str
    overlap_area: int
    overlap_ratio: float
    gaze_jump_deg: float
    composite_score: float
    threshold_breaches: tuple[str, ...]
    failing_frames: tuple[FailingFrame, ...]
    remediation: Remediation
    ranked_evaluations: tuple[CandidateEvaluation, ...]


def _best_passing(
    aggregate: SegmentAggregate,
    sample: Sample,
    rules: Rules,
    current_font: str,
    current_view: str,
) -> tuple[CandidateEvaluation, str, str] | None:
    """搜索首个可达标候选。

    先在当前规则（含固定字幕条约束）内按“改动最小”搜索；若无解，再放宽
    到全部安全位置（``DEFAULT_RULES``）搜索，对应教师重排字幕位置。
    """
    search_order = [rules]
    if rules.fixed_slot is not None:
        search_order.append(DEFAULT_RULES)

    for search_rules in search_order:
        for view in search_rules.view_profiles:
            for font in search_rules.font_tiers:
                ranked = evaluate_segment(
                    aggregate, sample, font.name, view.name, search_rules
                )
                if not ranked:
                    continue
                best = ranked[0]
                if (
                    best.segment_overlap_ratio == 0.0
                    and best.gaze_jump_deg <= search_rules.gaze_pass_threshold_deg
                ):
                    return best, font.name, view.name
    return None


def assess_segment(
    aggregate: SegmentAggregate,
    sample: Sample,
    font_name: str,
    view_name: str,
    rules: Rules,
) -> SegmentVerdict:
    ranked = evaluate_segment(aggregate, sample, font_name, view_name, rules)
    if not ranked:
        raise RuntimeError(f"片段 {aggregate.index} 没有安全区内候选字幕")
    best = ranked[0]

    breaches: list[str] = []
    if best.segment_overlap_ratio > 0:
        breaches.append("字幕压住关键区域")
    if best.gaze_jump_deg > rules.gaze_pass_threshold_deg:
        breaches.append(
            f"视线跳变 {best.gaze_jump_deg:.3f}° 超过阈值 "
            f"{rules.gaze_pass_threshold_deg:.3f}°"
        )

    failing_frames = tuple(
        FailingFrame(
            frame_index=row.frame_index,
            overlap_area=row.overlap_area,
            overlap_ratio=row.overlap_ratio,
            parts=row.parts,
        )
        for row in best.frame_occlusions
        if row.occludes
    )

    passed = not breaches
    if passed:
        remediation = Remediation(
            achievable=True,
            font_name=None,
            view_name=None,
            slot_name=None,
            gaze_jump_deg=None,
            note="当前最优候选已达标，无需调整",
        )
    else:
        found = _best_passing(
            aggregate, sample, rules, font_name, view_name
        )
        if found is None:
            remediation = Remediation(
                achievable=False,
                font_name=None,
                view_name=None,
                slot_name=None,
                gaze_jump_deg=None,
                note="全部字号档/视角档/位置均无法达标，需人工重排安全区规则",
            )
        else:
            passing_eval, target_font, target_view = found
            changes: list[str] = []
            if (
                rules.fixed_slot is not None
                and passing_eval.candidate.slot_name != rules.fixed_slot
            ):
                changes.append(
                    f"字幕位置由固定 {rules.fixed_slot} 重排为 "
                    f"{passing_eval.candidate.slot_name}"
                )
            if target_font != font_name:
                changes.append(f"字号档改为 {target_font}")
            if target_view != view_name:
                changes.append(f"视角档改为 {target_view}")
            if not changes:
                changes.append(f"字幕位置改为 {passing_eval.candidate.slot_name}")
            remediation = Remediation(
                achievable=True,
                font_name=target_font,
                view_name=target_view,
                slot_name=passing_eval.candidate.slot_name,
                gaze_jump_deg=passing_eval.gaze_jump_deg,
                note="；".join(changes),
            )

    verdict = SegmentVerdict(
        index=aggregate.index,
        label=aggregate.label,
        start=aggregate.start,
        end=aggregate.end,
        font_name=font_name,
        view_name=view_name,
        passed=passed,
        best_candidate_id=best.candidate.candidate_id,
        best_slot_name=best.candidate.slot_name,
        overlap_area=best.segment_overlap_area,
        overlap_ratio=best.segment_overlap_ratio,
        gaze_jump_deg=best.gaze_jump_deg,
        composite_score=best.composite_score,
        threshold_breaches=tuple(breaches),
        failing_frames=failing_frames,
        remediation=remediation,
        ranked_evaluations=tuple(ranked),
    )
    _assert_self_consistent(verdict)
    return verdict


def _assert_self_consistent(verdict: SegmentVerdict) -> None:
    """片段级遮挡结论必须与逐帧遮挡判定表逐项自洽。"""
    best = verdict.ranked_evaluations[0]
    table_occluded = [row for row in best.frame_occlusions if row.occludes]

    if verdict.overlap_ratio > 0:
        assert table_occluded, (
            f"片段 {verdict.index} 片段级有重叠但逐帧表无遮挡帧"
        )
        assert len(table_occluded) == len(verdict.failing_frames), (
            f"片段 {verdict.index} 不达标帧数量与逐帧表不一致"
        )
        for row, failing in zip(table_occluded, verdict.failing_frames):
            assert row.frame_index == failing.frame_index
            assert row.overlap_area == failing.overlap_area
            assert row.parts == failing.parts
    else:
        assert not table_occluded, (
            f"片段 {verdict.index} 片段级零重叠但逐帧表存在遮挡帧"
        )
        assert not verdict.failing_frames

    # 直接用 breaches 元组核对达标位，避免逻辑分叉
    assert verdict.passed == (not verdict.threshold_breaches)
