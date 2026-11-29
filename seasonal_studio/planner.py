from __future__ import annotations

import math
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from .constants import CONFLICT_CODES
from .models import (
    AssetAnnotation,
    CandidateShot,
    Classification,
    PlannedShot,
    Requirement,
    ZoneDesign,
    ZonePlan,
)
from .utils import round_number


@dataclass(frozen=True)
class _Slot:
    requirement: Requirement
    ordinal: int


@dataclass(frozen=True)
class _Solution:
    quality: float
    fit: float
    duration_ms: int
    choices: tuple[CandidateShot, ...]


def _conflict(
    code: str,
    zone: ZoneDesign,
    message: str,
    *,
    requirement: Requirement | None = None,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "code": code,
        "severity": "error",
        "zone_id": zone.zone_id,
        "requirement_id": requirement.requirement_id if requirement else None,
        "tier": requirement.tier if requirement else None,
        "species": requirement.species if requirement else None,
        "message": message,
        "description": CONFLICT_CODES.get(code, ""),
        "constraints": details or {},
    }


def _candidate_windows(
    annotation: AssetAnnotation,
    classification: Classification,
    requirement: Requirement,
    zone: ZoneDesign,
    transition_duration_s: float,
) -> list[CandidateShot]:
    fps = float(annotation.fps or 0.0)
    if fps <= 0.0 or annotation.frame_count is None:
        return []
    total_frames = int(annotation.frame_count)
    planning_min = zone.min_shot_duration_s + transition_duration_s
    min_frames = max(1, int(math.ceil(planning_min * fps - 1e-9)))
    if min_frames > total_frames:
        return []
    target_frames = max(min_frames, int(round(requirement.target_duration_s * fps)))
    max_frames = min(total_frames, target_frames)
    step = max(1, int(round(0.25 * fps)))
    lengths = {min_frames, max_frames}
    lengths.update(range(min_frames, max_frames + 1, step))
    result: list[CandidateShot] = []
    target_duration = max(requirement.target_duration_s, 1e-9)
    for length in sorted(lengths):
        if length <= 0 or length > total_frames:
            continue
        starts = {0, max(0, (total_frames - length) // 2), max(0, total_frames - length)}
        for start in sorted(starts):
            end = start + length
            if end > total_frames:
                continue
            duration = length / fps
            fit = max(0.0, 1.0 - abs(duration - target_duration) / target_duration)
            time_fit = 1.0 if (
                zone.preferred_time_slots
                and annotation.time_slot in zone.preferred_time_slots
            ) else 0.0
            result.append(
                CandidateShot(
                    asset_id=annotation.asset_id,
                    requirement_id=requirement.requirement_id,
                    zone_id=zone.zone_id,
                    tier=classification.predicted_tier,
                    species=annotation.species,
                    start_frame=start,
                    end_frame=end,
                    source_fps=fps,
                    quality=float(annotation.quality),
                    target_fit=round_number(fit),
                    time_slot=annotation.time_slot,
                    time_fit=time_fit,
                )
            )
    unique: dict[tuple[int, int], CandidateShot] = {}
    for candidate in result:
        unique[(candidate.start_frame, candidate.end_frame)] = candidate
    return [unique[key] for key in sorted(unique)]


def _candidate_maps(
    zone: ZoneDesign,
    annotations: dict[str, AssetAnnotation],
    classifications: dict[str, Classification],
    transition_duration_s: float,
) -> tuple[
    dict[str, list[CandidateShot]],
    dict[str, dict[str, int]],
    list[dict[str, Any]],
]:
    by_requirement: dict[str, list[CandidateShot]] = {}
    diagnostics: dict[str, dict[str, int]] = {}
    short_assets: list[dict[str, Any]] = []
    ordered_assets = [
        annotations[asset_id]
        for asset_id in sorted(annotations)
        if asset_id in classifications
    ]
    for requirement in zone.requirements:
        candidates: list[CandidateShot] = []
        tier_assets = 0
        species_assets = 0
        for annotation in ordered_assets:
            classification = classifications[annotation.asset_id]
            if classification.predicted_tier != requirement.tier:
                continue
            tier_assets += 1
            if requirement.species not in annotation.species:
                continue
            species_assets += 1
            windows = _candidate_windows(
                annotation,
                classification,
                requirement,
                zone,
                transition_duration_s,
            )
            if not windows:
                short_assets.append(
                    {
                        "asset_id": annotation.asset_id,
                        "requirement_id": requirement.requirement_id,
                        "available_duration_s": round_number(
                            (annotation.frame_count or 0) / float(annotation.fps or 1.0)
                        ),
                        "required_source_duration_s": round_number(
                            zone.min_shot_duration_s + transition_duration_s
                        ),
                    }
                )
            candidates.extend(windows)
        candidates.sort(
            key=lambda candidate: (
                -candidate.quality,
                candidate.asset_id,
                candidate.start_frame,
                candidate.end_frame,
            )
        )
        by_requirement[requirement.requirement_id] = candidates
        diagnostics[requirement.requirement_id] = {
            "tier_assets": tier_assets,
            "species_tier_assets": species_assets,
            "qualified_windows": len(candidates),
            "distinct_assets": len({candidate.asset_id for candidate in candidates}),
        }
    return by_requirement, diagnostics, short_assets


def _slot_sequence(zone: ZoneDesign) -> list[_Slot]:
    slots: list[_Slot] = []
    for requirement in zone.requirements:
        for ordinal in range(requirement.min_shots):
            slots.append(_Slot(requirement=requirement, ordinal=ordinal))
    return slots


def _solution_key(solution: _Solution) -> tuple[Any, ...]:
    return (
        -solution.quality,
        -solution.fit,
        solution.duration_ms,
        tuple(
            (
                choice.requirement_id,
                choice.asset_id,
                choice.start_frame,
                choice.end_frame,
            )
            for choice in solution.choices
        ),
    )


def plan_zone(
    zone: ZoneDesign,
    annotations: dict[str, AssetAnnotation],
    classifications: dict[str, Classification],
    transition_duration_s: float,
    total_duration_limit_s: float | None = None,
) -> ZonePlan:
    limit = float(
        zone.total_duration_limit_s
        if total_duration_limit_s is None
        else total_duration_limit_s
    )
    conflicts: list[dict[str, Any]] = []
    for unresolved in zone.unresolved_requirements:
        code = (
            "C_MISSING_TIER"
            if unresolved.get("reason") == "D_TIER_NOT_IN_ROTATION"
            else "C_MISSING_SPECIES_TIER"
        )
        conflicts.append(
            _conflict(
                code,
                zone,
                "planting-list requirement could not be resolved against the rotation table",
                details={
                    "species": unresolved.get("species"),
                    "tier": unresolved.get("tier"),
                    "design_issue": unresolved.get("reason"),
                },
            )
        )
    if conflicts:
        return ZonePlan(zone=zone, shots=[], feasible=False, conflicts=conflicts)
    if not zone.requirements:
        conflicts.append(
            _conflict("C_NO_REQUIREMENTS", zone, "zone has no resolved shot requirements")
        )
        return ZonePlan(zone=zone, shots=[], feasible=False, conflicts=conflicts)

    by_requirement, diagnostics, short_assets = _candidate_maps(
        zone, annotations, classifications, transition_duration_s
    )
    missing = False
    insufficient = False
    for requirement in zone.requirements:
        counts = diagnostics[requirement.requirement_id]
        if counts["species_tier_assets"] == 0:
            code = (
                "C_MISSING_TIER"
                if counts["tier_assets"] == 0
                else "C_MISSING_SPECIES_TIER"
            )
            conflicts.append(
                _conflict(
                    code,
                    zone,
                    f"no usable asset satisfies {requirement.tier}/{requirement.species}",
                    requirement=requirement,
                    details=counts,
                )
            )
            missing = True
        elif counts["distinct_assets"] < requirement.min_shots:
            conflicts.append(
                _conflict(
                    "C_INSUFFICIENT_QUALIFIED_SHOTS",
                    zone,
                    f"requires {requirement.min_shots} distinct shots, found {counts['distinct_assets']}",
                    requirement=requirement,
                    details=counts,
                )
            )
            insufficient = True
    if missing or insufficient:
        for item in short_assets:
            requirement = next(
                (
                    candidate
                    for candidate in zone.requirements
                    if candidate.requirement_id == item["requirement_id"]
                ),
                None,
            )
            if requirement is not None:
                conflicts.append(
                    _conflict(
                        "C_MIN_SHOT_DURATION_CONFLICT",
                        zone,
                        "asset interval cannot provide minimum duration after transition reservation",
                        requirement=requirement,
                        details=item,
                    )
                )
        return ZonePlan(zone=zone, shots=[], feasible=False, conflicts=conflicts)

    slots = _slot_sequence(zone)
    transition_ms = int(round(transition_duration_s * 1000))
    limit_ms = int(math.floor(limit * 1000 + 1e-7))
    ordered_asset_ids = sorted(annotations)
    asset_bits = {asset_id: 1 << index for index, asset_id in enumerate(ordered_asset_ids)}
    shortest_total = 0
    for index, slot in enumerate(slots):
        options = by_requirement[slot.requirement.requirement_id]
        shortest = min(
            int(round(candidate.duration_s * 1000)) for candidate in options
        )
        shortest_total += shortest - (transition_ms if index else 0)
    if shortest_total > limit_ms:
        for requirement in zone.requirements:
            conflicts.append(
                _conflict(
                    "C_TOTAL_DURATION_EXCEEDED",
                    zone,
                    f"shortest feasible combination needs {shortest_total / 1000:.3f}s, limit is {limit:.3f}s",
                    requirement=requirement,
                    details={
                        "minimum_required_s": round_number(shortest_total / 1000),
                        "total_duration_limit_s": round_number(limit),
                        "transition_duration_s": round_number(transition_duration_s),
                    },
                )
            )
        return ZonePlan(zone=zone, shots=[], feasible=False, conflicts=conflicts)

    @lru_cache(maxsize=None)
    def solve(slot_index: int, used_assets: int, timeline_ms: int) -> _Solution | None:
        if slot_index >= len(slots):
            return _Solution(quality=0.0, fit=0.0, duration_ms=timeline_ms, choices=())
        slot = slots[slot_index]
        best: _Solution | None = None
        for choice in by_requirement[slot.requirement.requirement_id]:
            bit = asset_bits[choice.asset_id]
            if used_assets & bit:
                continue
            duration_ms = int(round(choice.duration_s * 1000))
            next_timeline = timeline_ms + duration_ms - (transition_ms if slot_index else 0)
            if next_timeline > limit_ms:
                continue
            remainder = solve(slot_index + 1, used_assets | bit, next_timeline)
            if remainder is None:
                continue
            combined = _Solution(
                quality=round_number(remainder.quality + choice.quality),
                fit=round_number(
                    remainder.fit + choice.target_fit + 0.25 * choice.time_fit
                ),
                duration_ms=remainder.duration_ms,
                choices=(choice,) + remainder.choices,
            )
            if best is None or _solution_key(combined) < _solution_key(best):
                best = combined
        return best

    solution = solve(0, 0, 0)
    if solution is None:
        details = {
            "total_duration_limit_s": round_number(limit),
            "transition_duration_s": round_number(transition_duration_s),
            "requirement_count": len(zone.requirements),
            "required_slots": len(slots),
        }
        for requirement in zone.requirements:
            conflicts.append(
                _conflict(
                    "C_CONSTRAINT_CONFLICT",
                    zone,
                    "no assignment satisfies distinct-shot, duration and minimum-count constraints together",
                    requirement=requirement,
                    details={**details, **diagnostics[requirement.requirement_id]},
                )
            )
        return ZonePlan(zone=zone, shots=[], feasible=False, conflicts=conflicts)

    tier_rank = {
        tier: index + 1
        for index, tier in enumerate(
            dict.fromkeys([requirement.tier for requirement in zone.requirements])
        )
    }
    shots: list[PlannedShot] = []
    ordinal_by_requirement: dict[str, int] = {}
    for candidate in solution.choices:
        requirement = next(
            item for item in zone.requirements if item.requirement_id == candidate.requirement_id
        )
        ordinal = ordinal_by_requirement.get(requirement.requirement_id, 0) + 1
        ordinal_by_requirement[requirement.requirement_id] = ordinal
        classification = classifications[candidate.asset_id]
        reason = (
            f"分区 {zone.zone_id} 的需求 {requirement.requirement_id} "
            f"({requirement.tier}/{requirement.species}) 第 {ordinal} 个镜头；"
            f"季相分类 {classification.predicted_tier} 置信度 {classification.confidence:.6f}；"
            f"标注质量 {candidate.quality:.3f}；区间 {candidate.start_frame}-{candidate.end_frame} 帧"
            f"；拍摄时段 {candidate.time_slot}"
        )
        shots.append(
            PlannedShot(
                candidate=candidate,
                classified_tier=classification.predicted_tier,
                confidence=classification.confidence,
                annotated_quality=candidate.quality,
                reason=reason,
            )
        )
    selected_duration = sum(shot.candidate.duration_s for shot in shots)
    timeline_duration = solution.duration_ms / 1000.0
    return ZonePlan(
        zone=zone,
        shots=shots,
        feasible=True,
        conflicts=[],
        selected_duration_s=round_number(selected_duration),
        timeline_duration_s=round_number(timeline_duration),
        objective={
            "quality_sum": solution.quality,
            "quality_mean": round_number(
                solution.quality / len(shots) if shots else 0.0
            ),
            "target_fit_sum": solution.fit,
            "total_duration_limit_s": round_number(limit),
            "transition_duration_s": round_number(transition_duration_s),
            "tier_order_used": list(tier_rank),
            "dynamic_programming": "requirements-by-slot memoized assignment with asset uniqueness and duration state",
        },
    )
