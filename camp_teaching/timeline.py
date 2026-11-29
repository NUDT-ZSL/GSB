from __future__ import annotations

from typing import Any

from .errors import BusinessCode, ValidationFailure, diagnostic
from .util import finite_number, round_half_up


def build_timeline(project: dict[str, Any]) -> dict[str, Any]:
    errors = []
    fps = project.get("fps")
    action_range = project.get("action_range")
    steps = project.get("steps")
    if not isinstance(fps, int) or isinstance(fps, bool) or fps <= 0:
        errors.append(
            diagnostic(
                BusinessCode.FRAME_SCHEDULE_INVALID,
                "fps must be a positive integer",
                "fps",
            )
        )
    if not isinstance(action_range, dict):
        errors.append(
            diagnostic(
                BusinessCode.ACTION_TIME_INVALID,
                "action_range must be an object",
                "action_range",
            )
        )
    if not isinstance(steps, list) or not steps:
        errors.append(
            diagnostic(
                BusinessCode.PROJECT_SCHEMA_INVALID,
                "steps must be a non-empty array",
                "steps",
            )
        )
    if errors:
        raise ValidationFailure(errors)

    action_start = action_range.get("start_seconds")
    action_end = action_range.get("end_seconds")
    if not finite_number(action_start) or not finite_number(action_end):
        raise ValidationFailure(
            [
                diagnostic(
                    BusinessCode.ACTION_TIME_INVALID,
                    "action_range start_seconds and end_seconds must be finite numbers",
                    "action_range",
                )
            ]
        )
    action_start = float(action_start)
    action_end = float(action_end)
    if action_end <= action_start:
        raise ValidationFailure(
            [
                diagnostic(
                    BusinessCode.ACTION_TIME_INVALID,
                    "action_range end_seconds must be greater than start_seconds",
                    "action_range.end_seconds",
                )
            ]
        )

    weighted = [step for step in steps if "duration_weight" in step]
    if weighted and len(weighted) != len(steps):
        raise ValidationFailure(
            [
                diagnostic(
                    BusinessCode.STEP_TIMELINE_INVALID,
                    "duration_weight is supported only when every step uses it",
                    "steps",
                )
            ]
        )

    derived_durations: list[float] = []
    if weighted:
        weights = []
        for index, step in enumerate(steps):
            weight = step.get("duration_weight")
            if not finite_number(weight) or float(weight) <= 0:
                errors.append(
                    diagnostic(
                        BusinessCode.STEP_TIMELINE_INVALID,
                        "duration_weight must be a positive finite number",
                        f"steps[{index}].duration_weight",
                    )
                )
            else:
                weights.append(float(weight))
        if errors:
            raise ValidationFailure(errors)
        total_weight = sum(weights)
        span = action_end - action_start
        derived_durations = [span * weight / total_weight for weight in weights]
    else:
        for index, step in enumerate(steps):
            duration = step.get("duration_seconds")
            if not finite_number(duration) or float(duration) <= 0:
                errors.append(
                    diagnostic(
                        BusinessCode.STEP_TIMELINE_INVALID,
                        "duration_seconds must be a positive finite number",
                        f"steps[{index}].duration_seconds",
                    )
                )
            else:
                derived_durations.append(float(duration))
        if errors:
            raise ValidationFailure(errors)

    action_start_frame_global = round_half_up(action_start * fps)
    cursor = action_start
    previous_end = action_start
    output_steps = []
    for index, step in enumerate(steps):
        duration = derived_durations[index]
        explicit_start = step.get("start_seconds")
        if explicit_start is not None:
            if not finite_number(explicit_start):
                errors.append(
                    diagnostic(
                        BusinessCode.STEP_TIMELINE_INVALID,
                        "start_seconds must be finite when supplied",
                        f"steps[{index}].start_seconds",
                    )
                )
                continue
            start = float(explicit_start)
        else:
            start = cursor
        end = start + duration

        if start < action_start - 1e-9:
            errors.append(
                diagnostic(
                    BusinessCode.STEP_TIMELINE_INVALID,
                    "step starts before action_range.start_seconds",
                    f"steps[{index}].start_seconds",
                )
            )
        if start < previous_end - 1e-9:
            errors.append(
                diagnostic(
                    BusinessCode.STEP_TIMELINE_INVALID,
                    "step time ranges must be monotonic and non-overlapping",
                    f"steps[{index}].start_seconds",
                )
            )
        if end > action_end + 1e-9:
            errors.append(
                diagnostic(
                    BusinessCode.STEP_TIMELINE_INVALID,
                    "step ends after action_range.end_seconds",
                    f"steps[{index}].duration_seconds",
                )
            )

        start_frame = round_half_up((start - action_start) * fps)
        end_frame = round_half_up((end - action_start) * fps)
        global_start_frame = round_half_up(start * fps)
        global_end_frame = round_half_up(end * fps)
        frame_count = end_frame - start_frame
        if frame_count <= 0:
            errors.append(
                diagnostic(
                    BusinessCode.FRAME_SCHEDULE_INVALID,
                    "step duration collapses to zero integer frames",
                    f"steps[{index}].duration_seconds",
                )
            )

        budget_seconds = step.get("budget_seconds", duration)
        if not finite_number(budget_seconds) or float(budget_seconds) <= 0:
            errors.append(
                diagnostic(
                    BusinessCode.STEP_TIMELINE_INVALID,
                    "budget_seconds must be a positive finite number",
                    f"steps[{index}].budget_seconds",
                )
            )
            budget_frames = 0
        else:
            budget_frames = round_half_up(float(budget_seconds) * fps)
        deviation = frame_count - budget_frames
        if deviation > 0:
            budget_status = "over_budget"
        elif deviation < 0:
            budget_status = "surplus"
        else:
            budget_status = "on_budget"

        output_steps.append(
            {
                "step_id": step.get("step_id"),
                "order": index,
                "start_seconds": round(start, 9),
                "end_seconds": round(end, 9),
                "duration_seconds": round(duration, 9),
                "start_frame": start_frame,
                "end_frame": end_frame,
                "global_start_frame": global_start_frame,
                "global_end_frame": global_end_frame,
                "frame_count": frame_count,
                "budget_seconds": float(budget_seconds),
                "budget_frames": budget_frames,
                "budget_status": budget_status,
                "deviation_frames": deviation,
                "over_budget_frames": max(0, deviation),
                "surplus_frames": max(0, -deviation),
            }
        )
        cursor = max(cursor, end)
        previous_end = max(previous_end, end)

    if errors:
        raise ValidationFailure(errors)

    return {
        "fps": fps,
        "action_start_seconds": action_start,
        "action_end_seconds": action_end,
        "action_start_frame_global": action_start_frame_global,
        "frame_boundary_rule": "round_half_up(seconds * fps)",
        "steps": output_steps,
    }
