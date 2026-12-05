"""Error-budget ledger and exhaustion projection."""

from __future__ import annotations
from typing import Any

from .model import WindowConfig


def build_budget_ledger(
    window_rows: list[dict[str, Any]], config: WindowConfig
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    ledger: list[dict[str, Any]] = []
    cumulative = 0
    latest_observed: dict[str, Any] | None = None

    for row in window_rows:
        deduction = int(row["failed_frames"])
        cumulative += deduction
        if cumulative > config.quota_failed_frames:
            raise ValueError(
                f"BUDGET_QUOTA_EXCEEDED: cumulative {cumulative} > quota "
                f"{config.quota_failed_frames} at {row['window_id']}"
            )
        remaining = config.quota_failed_frames - cumulative

        if not row["is_empty"]:
            latest_observed = row

        reference = row if not row["is_empty"] else latest_observed
        if reference is None or reference["failure_rate"] in (None, 0):
            exhaustion_time: float | None = None
            projection_rate = 0.0
            reference_window_id = None if reference is None else reference["window_id"]
            projection_status = "ZERO_FAILURE_RATE_NO_EXHAUSTION"
            projected_additional_frames: float | None = None
        else:
            projection_rate = float(reference["failure_rate"])
            reference_window_id = reference["window_id"]
            projected_additional_frames = remaining / projection_rate
            exhaustion_time = round(
                float(row["end_time"]) + projected_additional_frames, 2
            )
            if remaining == 0:
                projection_status = "BUDGET_EXACTLY_EXHAUSTED"
                exhaustion_time = float(row["end_time"])
            else:
                projection_status = "PROJECTED_FROM_RECENT_FAILURE_RATE"

        ledger.append(
            {
                "run_id": None,
                "seq": row["window_index"],
                "window_id": row["window_id"],
                "window_start": row["start_time"],
                "window_end": row["end_time"],
                "logical_time": row["end_time"],
                "deduction_frames": deduction,
                "cumulative_consumed": cumulative,
                "remaining_budget": remaining,
                "quota_failed_frames": config.quota_failed_frames,
                "window_failure_rate": row["failure_rate"],
                "reference_window_id": reference_window_id,
                "projection_rate": projection_rate,
                "projected_additional_frames": (
                    None if projected_additional_frames is None
                    else round(projected_additional_frames, 2)
                ),
                "projected_exhaustion_time": exhaustion_time,
                "projection_status": projection_status,
                "is_empty_window": row["is_empty"],
            }
        )

    final_row = ledger[-1] if ledger else None
    summary = {
        "quota_failed_frames": config.quota_failed_frames,
        "total_consumed": cumulative,
        "remaining_budget": config.quota_failed_frames - cumulative,
        "final_window_id": final_row["window_id"] if final_row else None,
        "current_failure_rate": (
            final_row["window_failure_rate"] if final_row else None
        ),
        "latest_observed_window_id": latest_observed["window_id"]
        if latest_observed
        else None,
        "latest_observed_failure_rate": (
            latest_observed["failure_rate"] if latest_observed else None
        ),
        "exhaustion_time": final_row["projected_exhaustion_time"] if final_row else None,
        "projection_status": final_row["projection_status"] if final_row else "NO_WINDOWS",
        "invariant_ok": all(
            entry["cumulative_consumed"] <= config.quota_failed_frames for entry in ledger
        )
        and cumulative <= config.quota_failed_frames,
    }
    return ledger, summary


def budget_snapshot_at(ledger: list[dict[str, Any]], time: int) -> dict[str, Any]:
    eligible = [entry for entry in ledger if entry["window_end"] <= time]
    if not eligible:
        return {
            "time": time,
            "cumulative_consumed": 0,
            "remaining_budget": None,
            "latest_window_id": None,
            "latest_failure_rate": None,
        }
    last = eligible[-1]
    observed = [entry for entry in eligible if not entry["is_empty_window"]]
    reference = observed[-1] if observed else last
    return {
        "time": time,
        "cumulative_consumed": last["cumulative_consumed"],
        "remaining_budget": last["remaining_budget"],
        "latest_window_id": reference["window_id"],
        "latest_failure_rate": reference["window_failure_rate"],
    }
