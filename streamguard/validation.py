"""Acceptance checks for kernel output consistency."""

from __future__ import annotations

from typing import Any

from .config import MeetingConfig
from .kernel import UNDERRUN_CAUSES
from .scenario import generate_scenario


def _close(left: float, right: float, tolerance: float = 0.02) -> bool:
    return abs(left - right) <= tolerance


def validate_kernel(
    scenario: dict[str, Any],
    config: MeetingConfig,
    result: dict[str, Any],
) -> dict[str, Any]:
    decisions = result["slot_decisions"]
    rates = result["rate_curve"]
    ledger = result["latency_ledger"]
    underruns = result["underruns"]
    sync_checks = result["sync_checks"]
    sync_warnings = result["sync_warnings"]
    checks: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    regenerated = generate_scenario(config)
    add(
        "scenario_reproducible",
        regenerated["fingerprint"] == scenario["fingerprint"],
        "same seed and configuration reproduce the same scenario fingerprint",
    )

    aligned = (
        len(decisions) == len(rates) == len(ledger) == len(result["network_stats"])
    )
    add(
        "slot_tables_aligned",
        aligned,
        f"decisions={len(decisions)}, rates={len(rates)}, ledger={len(ledger)}",
    )

    target_above_minimum = all(
        float(row["target_buffer_ms"]) + 1e-9
        >= float(row["minimum_buffer_ms"])
        for row in decisions
    )
    add(
        "target_not_below_continuous_minimum",
        target_above_minimum,
        "every target watermark is at least the per-slot continuous-play minimum",
    )

    bounds_ok = True
    bounds_detail = "feasible slots satisfy lower<=target<=upper; infeasible slots keep target=lower"
    for row in decisions:
        lower = float(row["lower_buffer_ms"])
        upper = float(row["upper_buffer_ms"])
        target = float(row["target_buffer_ms"])
        if row["status"] == "feasible":
            if not (lower - 1e-9 <= target + 1e-9 and target - 1e-9 <= upper + 1e-9):
                bounds_ok = False
                bounds_detail = f"slot {row['slot_index']} violates bounds"
                break
        else:
            if (
                lower <= upper + 1e-9
                or not _close(target, lower)
                or not row["conflict_reason"]
            ):
                bounds_ok = False
                bounds_detail = f"slot {row['slot_index']} malformed infeasible status"
                break
    add("watermark_bounds_preserved", bounds_ok, bounds_detail)

    aec_ok = all(
        not row["double_talk"]
        or float(row["lower_buffer_ms"]) + 1e-9
        >= float(row["aec_required_buffer_ms"])
        for row in decisions
    )
    add(
        "double_talk_aec_lower_bound",
        aec_ok,
        "double-talk lower watermark is never below the AEC-required buffer",
    )

    rate_ok = True
    rate_detail = "rates are rational, capped, and within pitch tolerance"
    for row in rates:
        numerator = int(row["rate_num"])
        denominator = int(row["rate_den"])
        rate = float(row["rate"])
        pitch = abs(float(row["pitch_shift_cents"]))
        if (
            denominator <= 0
            or numerator < denominator
            or not _close(rate, numerator / denominator, 1e-9)
            or rate > config.effective_max_rate + 1e-9
            or pitch > config.pitch_tolerance_cents + 1e-9
        ):
            rate_ok = False
            rate_detail = f"slot {row['slot_index']} rate/pitch outside limits"
            break
    add("rational_rate_and_pitch_limits", rate_ok, rate_detail)

    planned_total = (
        float(rates[-1]["cumulative_planned_speedup_s"]) if rates else 0.0
    )
    actual_total = (
        float(rates[-1]["cumulative_actual_speedup_s"]) if rates else 0.0
    )
    add(
        "cumulative_speedup_bounded",
        planned_total <= config.max_total_speedup_s + 1e-6
        and actual_total <= config.max_total_speedup_s + 1e-6,
        f"planned={planned_total:.6f}s, actual={actual_total:.6f}s, "
        f"limit={config.max_total_speedup_s:.6f}s",
    )

    cause_ok = all(row["cause"] in UNDERRUN_CAUSES for row in underruns)
    cause_counts = {cause: 0 for cause in UNDERRUN_CAUSES}
    for row in underruns:
        cause_counts[row["cause"]] += 1
    add(
        "underrun_single_cause",
        cause_ok,
        f"causes={cause_counts}",
    )

    counted_by_slot = {index: 0 for index in range(len(decisions))}
    for underrun in underruns:
        counted_by_slot[int(underrun["slot_index"])] += 1
    underrun_alignment = all(
        int(row["underrun_count"]) == counted_by_slot[int(row["slot_index"])]
        for row in ledger
    )
    add(
        "underrun_ledger_alignment",
        underrun_alignment,
        f"underruns={len(underruns)}, ledger_sum={sum(counted_by_slot.values())}",
    )

    delay_ok = True
    delay_detail = "each slot satisfies end_delay=start_delay+stall-catchup and rows are continuous"
    previous_end: float | None = None
    for row in ledger:
        start = float(row["start_delay_ms"])
        end = float(row["end_delay_ms"])
        expected = max(0.0, start + float(row["stall_ms"]) - float(row["catchup_ms"]))
        if not _close(end, expected, 0.01):
            delay_ok = False
            delay_detail = f"slot {row['slot_index']} delay integration mismatch"
            break
        if previous_end is not None and not _close(start, previous_end, 0.01):
            delay_ok = False
            delay_detail = f"slot {row['slot_index']} delay continuity mismatch"
            break
        previous_end = end
    add("delay_ledger_integrates", delay_ok, delay_detail)

    water_nonnegative = all(
        float(row["min_water_ms"]) >= -1e-6
        and float(row["end_water_ms"]) >= -1e-6
        for row in ledger
    )
    add(
        "watermark_ledger_nonnegative",
        water_nonnegative,
        "replayed buffer water never becomes negative",
    )

    sync_ok = True
    sync_detail = "warning list exactly matches double-talk checks with offset or AEC failure"
    expected_warning_keys = {
        (row["double_talk_id"], row["slot_index"])
        for row in sync_checks
        if row["warning"]
    }
    actual_warning_keys = {
        (row["double_talk_id"], row["slot_index"]) for row in sync_warnings
    }
    if expected_warning_keys != actual_warning_keys:
        sync_ok = False
        sync_detail = "sync warning list differs from failed sync checks"
    for row in sync_checks:
        should_warn = (
            float(row["recomputed_av_offset_ms"])
            > float(row["av_sync_tolerance_ms"]) + 1e-9
            or not row["aec_buffer_ok"]
        )
        if should_warn != bool(row["warning"]):
            sync_ok = False
            sync_detail = f"{row['double_talk_id']} slot {row['slot_index']} warning mismatch"
            break
    add("double_talk_sync_consistent", sync_ok, sync_detail)

    actual_le_planned = all(
        float(row["cumulative_actual_speedup_s"])
        <= float(row["cumulative_planned_speedup_s"]) + 1e-6
        for row in rates
    )
    add(
        "actual_speedup_within_plan",
        actual_le_planned,
        "integer-sample replay never consumes more catch-up time than the rational plan",
    )

    return {
        "ok": all(item["ok"] for item in checks),
        "checks": checks,
    }
