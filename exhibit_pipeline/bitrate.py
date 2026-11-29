from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from .config import Project
from .timeline import StagePlan


@dataclass
class BitrateAllocation:
    stage_id: str
    terminal_id: str
    activity: float
    activity_level: str
    allocated_video_kbps: int
    min_video_kbps: int
    budget_kbps: int
    available_video_kbps: int
    audio_kbps: int
    interpolated_frames: int
    real_frames_used: int
    excluding_interpolated: bool
    feasible: bool

    @property
    def total_allocation_kbps(self) -> int:
        return self.allocated_video_kbps + self.audio_kbps

    def report_row(self) -> dict[str, Any]:
        return {
            "terminal_id": self.terminal_id,
            "stage_id": self.stage_id,
            "texture_activity": round(self.activity, 9),
            "activity_level": self.activity_level,
            "allocated_video_kbps": self.allocated_video_kbps,
            "min_video_kbps": self.min_video_kbps,
            "audio_kbps_program": self.audio_kbps,
            "program_budget_kbps": self.budget_kbps,
            "available_video_kbps": self.available_video_kbps,
            "fit_feasible": self.feasible,
            "interpolated_frames": self.interpolated_frames,
            "real_frames_used": self.real_frames_used,
            "bitrate_statistics_exclude_interpolated": self.excluding_interpolated,
        }


@dataclass
class TerminalAllocation:
    terminal_id: str
    budget_kbps: int
    audio_kbps: int
    available_video_kbps: int
    allocated_video_kbps: int
    feasible: bool
    stages: list[BitrateAllocation]


def allocate_terminal(project: Project, terminal_id: str, stages: list[StagePlan]) -> TerminalAllocation:
    terminal = project.terminal(terminal_id)
    budget = int(terminal["budget_kbps"])
    audio_kbps = int(terminal.get("audio_kbps", 0))
    reserve_fraction = float(terminal.get("budget_reserve_fraction", 0.10))
    available = max(0, int(math.floor(budget * (1.0 - reserve_fraction)))) - audio_kbps
    min_video = int(terminal.get("min_video_kbps", 0))
    minimum_required = min_video * len(stages)
    feasible = available >= minimum_required and available > 0

    if not stages:
        return TerminalAllocation(terminal_id, budget, audio_kbps, available, 0, feasible, [])

    activities = [max(stage.texture_activity, 0.05) for stage in stages]
    if not feasible:
        allocations = [min_video] * len(stages)
        levels = ["budget-infeasible"] * len(stages)
    else:
        levels = [_activity_level(value) for value in activities]
        base = available / len(stages)
        multipliers = {
            "L1-low": 0.65,
            "L2-medium": 0.82,
            "L3-high": 1.00,
            "L4-very-high": 1.15,
        }
        allocations = [
            max(min_video, int(math.floor(base * multipliers[level] / 10.0)) * 10)
            for level in levels
        ]
        if sum(allocations) > available:
            weights = [math.log1p(value) ** 1.4 for value in activities]
            allocations = _waterfill(weights, available, min_video)
    total_video = int(sum(allocations))
    rows: list[BitrateAllocation] = []
    for stage, activity, allocated, level in zip(stages, activities, allocations, levels):
        rows.append(
            BitrateAllocation(
                stage_id=stage.stage_id,
                terminal_id=terminal_id,
                activity=activity,
                activity_level=level,
                allocated_video_kbps=int(allocated),
                min_video_kbps=min_video,
                budget_kbps=budget,
                available_video_kbps=available,
                audio_kbps=audio_kbps,
                interpolated_frames=stage.interpolated_frames,
                real_frames_used=stage.real_frames_used,
                excluding_interpolated=True,
                feasible=feasible,
            )
        )
    return TerminalAllocation(
        terminal_id=terminal_id,
        budget_kbps=budget,
        audio_kbps=audio_kbps,
        available_video_kbps=available,
        allocated_video_kbps=total_video,
        feasible=feasible,
        stages=rows,
    )


def allocate_all(project: Project, stages: list[StagePlan]) -> dict[str, TerminalAllocation]:
    return {terminal_id: allocate_terminal(project, terminal_id, stages) for terminal_id in project.raw["terminals"]}


def _waterfill(weights: list[float], budget: int, floor: int) -> list[int]:
    remaining = [index for index in range(len(weights))]
    result = [0] * len(weights)
    budget_left = float(budget)
    while remaining:
        weight_sum = sum(weights[index] for index in remaining)
        if weight_sum <= 0:
            share = budget_left / len(remaining)
            for index in remaining:
                result[index] = int(share)
            break
        tentative = {index: budget_left * weights[index] / weight_sum for index in remaining}
        newly_clamped = [index for index in remaining if tentative[index] < floor]
        if not newly_clamped:
            for index in remaining:
                result[index] = int(math.floor(tentative[index]))
            break
        for index in newly_clamped:
            result[index] = floor
            budget_left -= floor
            remaining.remove(index)
    # Distribute the sub-kbps remainder to the highest-activity clips.
    remainder = budget - sum(result)
    order = sorted(range(len(weights)), key=lambda idx: weights[idx], reverse=True)
    for index in order:
        if remainder <= 0:
            break
        result[index] += 1
        remainder -= 1
    return result


def _activity_level(activity: float) -> str:
    if activity < 6.5:
        return "L1-low"
    if activity < 8.0:
        return "L2-medium"
    if activity < 9.5:
        return "L3-high"
    return "L4-very-high"

