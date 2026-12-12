from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from .model import Camera, MotionSpec


@dataclass
class Trajectory:
    positions: list[tuple[int, int]]
    pitch_deg: list[float]
    total_requested: float
    total_applied: tuple[float, float]
    pan_total: tuple[float, float]
    pitch_shift_applied: float
    clamped: bool
    schedule: str
    max_step: float
    median_step: float

    def as_dict(self) -> dict[str, Any]:
        return {
            "positions_px": [[int(x), int(y)] for x, y in self.positions],
            "pitch_deg": [round(value, 6) for value in self.pitch_deg],
            "total_requested_px": round(self.total_requested, 6),
            "total_applied_px": [round(self.total_applied[0], 6), round(self.total_applied[1], 6)],
            "pan_total_px": [round(self.pan_total[0], 6), round(self.pan_total[1], 6)],
            "pitch_shift_applied_px": round(self.pitch_shift_applied, 6),
            "clamped": self.clamped,
            "schedule": self.schedule,
            "max_step_px": round(self.max_step, 6),
            "median_step_px": round(self.median_step, 6),
        }


def _step_stats(positions: list[tuple[int, int]]) -> tuple[float, float]:
    if len(positions) < 2:
        return 0.0, 0.0
    steps = [
        math.hypot(positions[index][0] - positions[index - 1][0], positions[index][1] - positions[index - 1][1])
        for index in range(1, len(positions))
    ]
    return max(steps), float(sorted(steps)[len(steps) // 2])


def _uniform_positions(total_x: int, total_y: int, frames: int) -> list[tuple[int, int]]:
    return [
        (
            int(round(total_x * index / (frames - 1))) if frames > 1 else 0,
            int(round(total_y * index / (frames - 1))) if frames > 1 else 0,
        )
        for index in range(frames)
    ]


def _distribute_moves(total_x: int, total_y: int, frames: int, move_indices: list[int]) -> list[tuple[int, int]]:
    """Place integer move vectors on selected intervals, summing exactly."""

    positions: list[tuple[int, int]] = [(0, 0)]
    cursor_x = 0
    cursor_y = 0
    move_count = len(move_indices)
    move_set = set(move_indices)
    for interval in range(frames - 1):
        if interval in move_set:
            rank = sorted(move_set).index(interval) + 1
            target_x = int(round(total_x * rank / move_count))
            target_y = int(round(total_y * rank / move_count))
            cursor_x, cursor_y = target_x, target_y
        positions.append((cursor_x, cursor_y))
    positions[-1] = (int(total_x), int(total_y))
    return positions


def _move_indices(n_intervals: int, count: int) -> list[int]:
    count = max(1, min(count, n_intervals))
    raw = [int(round((index + 0.5) * n_intervals / count - 0.5)) for index in range(count)]
    result: list[int] = []
    for value in raw:
        value = max(0, min(n_intervals - 1, value))
        while value in result:
            value = (value + 1) % n_intervals
        result.append(value)
    return sorted(result)


def _mixed_positions(total_x: int, total_y: int, frames: int, max_step: float) -> list[tuple[int, int]] | None:
    """First half slow, second half carries the remainder.

    The slow phase is built from integer unit steps (possibly one unit on both
    axes), so its frame-to-frame magnitude is at most sqrt(2).  At least half
    of all intervals therefore lie below the 1.5 px median bound.
    """

    n_intervals = frames - 1
    if n_intervals < 2:
        return None
    small_count = n_intervals // 2 + (n_intervals % 2)
    large_count = n_intervals - small_count
    length = math.hypot(total_x, total_y)
    if length < 1e-9:
        return [(0, 0) for _ in range(frames)]

    def unit_distribution(total: int, count: int) -> list[int]:
        if count <= 0:
            return []
        values: list[int] = []
        cursor = 0
        for index in range(count):
            next_cursor = int(round(total * (index + 1) / count))
            values.append(next_cursor - cursor)
            cursor = next_cursor
        return values

    small_total_x = int(math.copysign(min(abs(total_x), small_count), total_x)) if total_x else 0
    small_total_y = int(math.copysign(min(abs(total_y), small_count), total_y)) if total_y else 0
    small_x = unit_distribution(small_total_x, small_count)
    small_y = unit_distribution(small_total_y, small_count)
    remaining_x = total_x - small_total_x
    remaining_y = total_y - small_total_y
    large_x = unit_distribution(remaining_x, large_count)
    large_y = unit_distribution(remaining_y, large_count)
    if any(math.hypot(x, y) > max_step + 1e-9 for x, y in zip(large_x, large_y)):
        return None
    positions: list[tuple[int, int]] = [(0, 0)]
    cursor_x = 0
    cursor_y = 0
    for step_x, step_y in list(zip(small_x, small_y)) + list(zip(large_x, large_y)):
        cursor_x += step_x
        cursor_y += step_y
        positions.append((cursor_x, cursor_y))
    positions[-1] = (int(total_x), int(total_y))
    return positions


def build_trajectory(motion: MotionSpec, camera: Camera | None = None) -> Trajectory:
    frames = max(1, int(motion.frames))
    pan_x, pan_y = motion.pan_vector
    pitch_shift_y = -float(motion.pitch_px)
    pan_total_x = pan_x
    pan_total_y = pan_y
    applied_pitch = pitch_shift_y
    total_x = int(round(pan_total_x))
    total_y = int(round(pan_total_y + applied_pitch))
    requested = math.hypot(pan_x, pan_y)
    n_intervals = frames - 1
    clamped = False

    if n_intervals <= 0:
        positions = [(0, 0)]
        schedule = "single"
    else:
        # An integer frame-to-frame budget of 4 px is the hard requirement.  A
        # pitch shift is allowed to be stabilised (sign preserved) when its
        # full tangent-derived magnitude would consume the entire jump budget.
        if abs(applied_pitch) > 0.0:
            budget = 1.45 * n_intervals
            combined = math.hypot(total_x, total_y)
            if combined > budget:
                allowed = math.sqrt(max(0.0, budget * budget - total_x * total_x))
                applied_pitch = math.copysign(min(abs(applied_pitch), allowed), applied_pitch)
                total_y = int(round(pan_total_y + applied_pitch))
        length = math.hypot(total_x, total_y)
        if length > 4.0 * n_intervals:
            scale = 4.0 * n_intervals / length
            total_x = int(round(total_x * scale))
            total_y = int(round(total_y * scale))
            clamped = True

        candidates: list[tuple[str, list[tuple[int, int]] | None]] = [
            ("uniform", _uniform_positions(total_x, total_y, frames))
        ]
        length = math.hypot(total_x, total_y)
        if length >= 1e-9:
            count = max(1, int(math.ceil(length / 3.7)))
            max_move_count = max(1, (n_intervals - 1) // 2)
            if count <= max_move_count:
                candidates.append(
                    (
                        "burst",
                        _distribute_moves(total_x, total_y, frames, _move_indices(n_intervals, count)),
                    )
                )
            candidates.append(("mixed", _mixed_positions(total_x, total_y, frames, 4.0)))

        positions = None
        schedule = "static"
        for name, candidate in candidates:
            if candidate is None:
                continue
            candidate_max, candidate_median = _step_stats(candidate)
            if candidate_max <= 4.0 + 1e-9 and candidate_median <= 1.5 + 1e-9:
                positions = candidate
                schedule = name
                break
        if positions is None:
            # The requested displacement cannot satisfy both the median and
            # maximum jump bounds at this frame count.  Clamp the displacement
            # along the requested direction and flag the sequence so the
            # verifier can report the failure instead of hiding it.
            length = math.hypot(total_x, total_y)
            if length < 1e-9:
                positions = [(0, 0) for _ in range(frames)]
                schedule = "static"
            else:
                max_length = 1.0 * (n_intervals // 2 + 1) + 4.0 * (n_intervals - (n_intervals // 2 + 1))
                ratio = min(1.0, max_length / length)
                if ratio < 1.0:
                    total_x = int(round(total_x * ratio))
                    total_y = int(round(total_y * ratio))
                    clamped = True
                    applied_pitch = float(total_y - int(round(pan_total_y)))
                positions = _mixed_positions(total_x, total_y, frames, 4.0)
                schedule = "mixed_clamped"
                if positions is None:
                    positions = [(0, 0) for _ in range(frames)]
                    schedule = "static_fallback"

    max_step, median_step = _step_stats(positions)
    pitch_values: list[float] = []
    for index in range(frames):
        progress = index / (frames - 1) if frames > 1 else 0.0
        pitch_values.append(
            float(motion.pitch_start_deg + (motion.pitch_end_deg - motion.pitch_start_deg) * progress)
        )
    return Trajectory(
        positions=positions,
        pitch_deg=pitch_values,
        total_requested=requested,
        total_applied=(float(positions[-1][0]), float(positions[-1][1])),
        pan_total=(float(pan_total_x), float(pan_total_y)),
        pitch_shift_applied=float(positions[-1][1] - round(pan_total_y)),
        clamped=clamped,
        schedule=schedule,
        max_step=max_step,
        median_step=median_step,
    )
