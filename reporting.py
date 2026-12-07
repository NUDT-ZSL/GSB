"""Deterministic reports, stability checks, accounting, and volatile timing helpers."""

from __future__ import annotations

import statistics
from typing import Any

import numpy as np

from fp32_reference import ReferenceResult, full_error_report, reference_rope_reorder
from fused_rope_reorder import (
    BlockPlan,
    KernelResult,
    RotaryTable,
    TwoStageResult,
    build_block_plan,
    fused_output_layout,
    fused_rope_reorder,
    two_stage_rope_then_reorder,
)
from rope_spec import RopeConfig, array_fingerprint, layout_description
from sample_generator import generate_defect_tensors, sample_report


FP32_TOLERANCE = 2.0e-6
# Norm-squared values reach tens of units in this sample. Five FP32 operations
# can therefore spend several ulps without indicating a phase or layout fault.
ORTHOGONALITY_TOLERANCE = 2.0e-5


def _case_data(config: RopeConfig) -> tuple[np.ndarray, np.ndarray, BlockPlan, RotaryTable]:
    q, k = generate_defect_tensors(config)
    plan = build_block_plan(config)
    table = RotaryTable(config)
    return q, k, plan, table


def _sample_determinism(
    config: RopeConfig,
    q: np.ndarray,
    k: np.ndarray,
) -> dict[str, Any]:
    q_again, k_again = generate_defect_tensors(config)
    same_values_q = bool(np.array_equal(q, q_again))
    same_values_k = bool(np.array_equal(k, k_again))
    return {
        "repeat_generation_values_equal_query": same_values_q,
        "repeat_generation_values_equal_key": same_values_k,
        "repeat_generation_shape_equal": q.shape == q_again.shape and k.shape == k_again.shape,
        "repeat_generation_strides_equal": q.strides == q_again.strides
        and k.strides == k_again.strides,
        "query_fingerprint_sha256": array_fingerprint(q),
        "query_repeat_fingerprint_sha256": array_fingerprint(q_again),
        "key_fingerprint_sha256": array_fingerprint(k),
        "key_repeat_fingerprint_sha256": array_fingerprint(k_again),
        "identical": bool(
            same_values_q
            and same_values_k
            and q.shape == q_again.shape
            and k.shape == k_again.shape
            and q.strides == q_again.strides
            and k.strides == k_again.strides
        ),
    }


def _rotation_invariants(
    q: np.ndarray,
    k: np.ndarray,
    fused_q: np.ndarray,
    fused_k: np.ndarray,
    table: RotaryTable,
) -> dict[str, Any]:
    cos = table.cos.astype(np.float64)[None, None, :, :]
    sin = table.sin.astype(np.float64)[None, None, :, :]
    reports: dict[str, Any] = {}
    for name, source, output in (("query", q, fused_q), ("key", k, fused_k)):
        in_even = source[..., 0::2].astype(np.float64)
        in_odd = source[..., 1::2].astype(np.float64)
        out_even = output[..., 0::2].astype(np.float64)
        out_odd = output[..., 1::2].astype(np.float64)
        in_norm_sq = in_even * in_even + in_odd * in_odd
        out_norm_sq = out_even * out_even + out_odd * out_odd
        dot = in_even * out_even + in_odd * out_odd
        norm_error = np.abs(out_norm_sq - in_norm_sq)
        dot_error = np.abs(dot - cos * in_norm_sq)
        reports[name] = {
            "max_abs_norm_squared_error": float(np.max(norm_error)),
            "max_abs_dot_minus_cos_norm_error": float(np.max(dot_error)),
            "norm_invariant": bool(
                float(np.max(norm_error)) <= ORTHOGONALITY_TOLERANCE
            ),
            "rotation_dot_consistent": bool(
                float(np.max(dot_error)) <= ORTHOGONALITY_TOLERANCE
            ),
        }
    return {
        "query": reports["query"],
        "key": reports["key"],
        "cos_sin_unit_circle_max_error": table.max_orthogonality_error,
        "cos_sin_unit_circle_within_tolerance": bool(
            table.max_orthogonality_error <= ORTHOGONALITY_TOLERANCE
        ),
        "tolerance": ORTHOGONALITY_TOLERANCE,
        "checks": "R^T R = I and ||R(x, y)|| = ||(x, y)||",
    }


def _phase_focus(
    name: str,
    config: RopeConfig,
    table: RotaryTable,
) -> dict[str, Any]:
    if name != "quarter_cycle_phase":
        return {
            "applicable": False,
            "position_offset": float(config.position_offset),
        }
    position = 2
    pair = 0
    angle = float(table.angles_float64[position, pair])
    cos_value = float(table.cos[position, pair])
    sin_value = float(table.sin[position, pair])
    return {
        "applicable": True,
        "position": position,
        "dimension_pair": pair,
        "dimensions": [0, 1],
        "position_offset": float(config.position_offset),
        "angle_radians": angle,
        "quarter_period_radians": float(np.pi / 2.0),
        "abs_angle_minus_quarter_period": abs(abs(angle) - float(np.pi / 2.0)),
        "cos": cos_value,
        "sin": sin_value,
        "cos_abs": abs(cos_value),
        "unit_circle_error": abs(cos_value * cos_value + sin_value * sin_value - 1.0),
        "near_quarter_period": bool(
            abs(abs(angle) - float(np.pi / 2.0)) <= 1.0e-12
        ),
    }


def _case_result(
    name: str,
    config: RopeConfig,
    *,
    include_plan: bool,
) -> tuple[dict[str, Any], KernelResult, ReferenceResult, BlockPlan, RotaryTable]:
    q, k, plan, table = _case_data(config)
    fused = fused_rope_reorder(q, k, config, plan=plan, table=table)
    reference = reference_rope_reorder(q, k, config)
    errors = full_error_report(
        fused.query,
        fused.key,
        reference.query,
        reference.key,
        FP32_TOLERANCE,
    )
    invariants = _rotation_invariants(q, k, fused.query, fused.key, table)
    phase_focus = _phase_focus(name, config, table)
    boundary_entries = [block.to_dict() for block in plan.boundary_blocks]
    coverage = plan.to_dict()["coverage"]
    heads_seen = sorted({block.head for block in plan.blocks})
    head_count_is_odd = bool(config.num_heads % 2 == 1)
    expected_remainder = config.sequence_length % config.block_positions
    expected_boundary_count = (
        config.batch_size * config.num_heads if expected_remainder else 0
    )
    boundary_ok = len(boundary_entries) == expected_boundary_count
    if expected_remainder:
        boundary_start = (
            config.sequence_length // config.block_positions
        ) * config.block_positions
        boundary_ok = boundary_ok and all(
            entry["start_position"] == boundary_start
            and entry["valid_positions"] == expected_remainder
            and entry["valid_elements"] == expected_remainder * config.head_dim
            for entry in boundary_entries
        )
    check_values = {
        "plan_covers_all_positions": bool(coverage["complete"]),
        "plan_has_no_overlap": bool(coverage["non_overlapping"]),
        "row_mapping_is_unique": bool(plan.to_dict()["row_mapping_unique"]),
        "element_mapping_unique": bool(
            plan.to_dict()["element_mapping"]["all_destination_elements_assigned_once"]
        ),
        "boundary_remainder_matches": bool(boundary_ok),
        "all_heads_scheduled": len(heads_seen) == config.num_heads,
        "odd_head_count_exercised": bool(head_count_is_odd),
        "fused_output_c_contiguous": bool(
            fused.query.flags.c_contiguous and fused.key.flags.c_contiguous
        ),
        "fp32_reference_within_tolerance": bool(errors["all_elements_within_tolerance"]),
        "norm_invariance_within_tolerance": bool(
            invariants["query"]["norm_invariant"] and invariants["key"]["norm_invariant"]
        ),
        "rotation_dot_consistent": bool(
            invariants["query"]["rotation_dot_consistent"]
            and invariants["key"]["rotation_dot_consistent"]
        ),
        "cos_sin_unit_circle": bool(invariants["cos_sin_unit_circle_within_tolerance"]),
    }
    if phase_focus["applicable"]:
        check_values["quarter_cycle_phase_constructed"] = bool(
            phase_focus["near_quarter_period"]
        )
    passed = all(check_values.values())
    report: dict[str, Any] = {
        "name": name,
        "config": config.to_dict(),
        "passed": passed,
        "checks": check_values,
        "conclusion": (
            "PASS: coverage, boundary accounting, C-contiguous fusion, FP32 elementwise "
            "agreement, and rotary invariants all hold."
            if passed
            else "FAIL: at least one stability check failed; inspect checks and error locations."
        ),
        "sample": sample_report(config, q, k),
        "sample_determinism": _sample_determinism(config, q, k),
        "block_plan_summary": {
            "total_blocks": len(plan.blocks),
            "total_position_rows": plan.total_rows,
            "total_values": plan.total_elements,
            "boundary_block_count": len(boundary_entries),
            "boundary_blocks": boundary_entries,
            "coverage": coverage,
            "row_mapping_sha256": plan.to_dict()["row_mapping_sha256"],
            "head_count": config.num_heads,
            "heads_seen": heads_seen,
            "head_count_is_odd": head_count_is_odd,
        },
        "reordered_output": {
            "query": layout_description(fused.query),
            "key": layout_description(fused.key),
            "canonical_layout": "C",
        },
        "error_report": errors,
        "rotation_invariants": invariants,
        "phase_focus": phase_focus,
    }
    if include_plan:
        report["full_block_plan"] = plan.to_dict()
    return report, fused, reference, plan, table


def _memory_entry(block: Any, itemsize: int) -> dict[str, Any]:
    pair_count = block.dim_length // 2
    tensor_read_values = 2 * block.valid_elements
    table_read_values = 2 * block.valid_positions * pair_count * 2
    tensor_write_values = 2 * block.valid_elements
    fused_total_values = tensor_read_values + table_read_values + tensor_write_values
    two_stage_total_values = (
        tensor_read_values
        + table_read_values
        + tensor_write_values
        + tensor_read_values
        + tensor_write_values
    )
    return {
        "block_id": block.block_id,
        "batch": block.batch,
        "head": block.head,
        "start_position": block.start_position,
        "length": block.length,
        "valid_positions": block.valid_positions,
        "is_boundary": block.is_boundary,
        "fused": {
            "query_key_read_values": tensor_read_values,
            "cos_sin_table_read_values": table_read_values,
            "query_key_write_values": tensor_write_values,
            "total_values": fused_total_values,
            "total_bytes": fused_total_values * itemsize,
        },
        "two_stage": {
            "rotation_query_key_read_values": tensor_read_values,
            "rotation_cos_sin_table_read_values": table_read_values,
            "rotation_scratch_write_values": tensor_write_values,
            "reorder_scratch_read_values": tensor_read_values,
            "reorder_output_write_values": tensor_write_values,
            "total_values": two_stage_total_values,
            "total_bytes": two_stage_total_values * itemsize,
        },
        "delta": {
            "values_saved": two_stage_total_values - fused_total_values,
            "bytes_saved": (two_stage_total_values - fused_total_values) * itemsize,
        },
    }


def memory_accounting(plan: BlockPlan, itemsize: int = 4) -> dict[str, Any]:
    entries = [_memory_entry(block, itemsize) for block in plan.blocks]
    fused_values = sum(entry["fused"]["total_values"] for entry in entries)
    two_stage_values = sum(entry["two_stage"]["total_values"] for entry in entries)
    fused_bytes = sum(entry["fused"]["total_bytes"] for entry in entries)
    two_stage_bytes = sum(entry["two_stage"]["total_bytes"] for entry in entries)
    saved_values = two_stage_values - fused_values
    saved_bytes = two_stage_bytes - fused_bytes
    return {
        "schema_version": "1.0.0",
        "itemsize_bytes": itemsize,
        "accounting_scope": (
            "logical q/k source reads, shared cos/sin table reads per tensor, and destination "
            "writes; allocator metadata is excluded"
        ),
        "per_block": entries,
        "totals": {
            "fused": {
                "total_values": fused_values,
                "total_bytes": fused_bytes,
            },
            "two_stage": {
                "total_values": two_stage_values,
                "total_bytes": two_stage_bytes,
            },
            "difference": {
                "values_saved": saved_values,
                "bytes_saved": saved_bytes,
                "byte_reduction_ratio": (
                    float(saved_bytes) / float(two_stage_bytes)
                    if two_stage_bytes
                    else 0.0
                ),
                "fused_to_two_stage_byte_ratio": (
                    float(fused_bytes) / float(two_stage_bytes)
                    if two_stage_bytes
                    else 0.0
                ),
            },
        },
        "comparison": {
            "fused_pipeline": "one source read + rotary table read + one output write",
            "two_stage_pipeline": (
                "full rotary read/write to scratch followed by scratch read/output write"
            ),
            "fused_eliminates_intermediate_full_tensor_round_trip": True,
        },
        "timing": {
            "deterministic_report_contains_wall_clock": False,
            "reason": (
                "Wall-clock measurements are intentionally excluded so repeated runs of the "
                "same input produce byte-identical deterministic JSON."
            ),
            "volatile_measurement_file": "artifacts/timings.json",
        },
    }


def build_main_report(config: RopeConfig) -> tuple[dict[str, Any], np.ndarray, np.ndarray]:
    q, k, plan, table = _case_data(config)
    fused = fused_rope_reorder(q, k, config, plan=plan, table=table)
    reference = reference_rope_reorder(q, k, config)
    errors = full_error_report(
        fused.query,
        fused.key,
        reference.query,
        reference.key,
        FP32_TOLERANCE,
    )
    invariants = _rotation_invariants(q, k, fused.query, fused.key, table)
    determinism = _sample_determinism(config, q, k)
    accounting = memory_accounting(plan)
    full_plan = plan.to_dict()
    stability_configs = stability_sample_configs()
    stability_reports = [
        _case_result(name, stability_config, include_plan=False)[0]
        for name, stability_config in stability_configs
    ]
    checks = {
        "block_plan_covers_all_positions": bool(full_plan["coverage"]["complete"]),
        "block_plan_has_no_overlap": bool(full_plan["coverage"]["non_overlapping"]),
        "row_mapping_unique": bool(full_plan["row_mapping_unique"]),
        "element_mapping_unique": bool(
            full_plan["element_mapping"]["all_destination_elements_assigned_once"]
        ),
        "fused_query_c_contiguous": bool(fused.query.flags.c_contiguous),
        "fused_key_c_contiguous": bool(fused.key.flags.c_contiguous),
        "fixed_seed_generation_reproducible": bool(determinism["identical"]),
        "fp32_elementwise_within_tolerance": bool(
            errors["all_elements_within_tolerance"]
        ),
        "rotation_amplitude_invariant": bool(
            invariants["query"]["norm_invariant"] and invariants["key"]["norm_invariant"]
        ),
        "table_unit_circle": bool(invariants["cos_sin_unit_circle_within_tolerance"]),
        "all_stability_cases_passed": all(case["passed"] for case in stability_reports),
    }
    report: dict[str, Any] = {
        "schema_version": "1.0.0",
        "report_kind": "fused_rope_reorder_deterministic",
        "passed": all(checks.values()),
        "checks": checks,
        "config": config.to_dict(),
        "sample": sample_report(config, q, k),
        "sample_determinism": determinism,
        "block_plan": full_plan,
        "reordered_output_layout": fused_output_layout(fused),
        "source_layout": {
            "query": layout_description(q),
            "key": layout_description(k),
        },
        "reference_output_layout": {
            "query": layout_description(reference.query),
            "key": layout_description(reference.key),
            "canonical_layout": "C",
        },
        "result_fingerprints": {
            "fused_query_sha256": array_fingerprint(fused.query),
            "fused_key_sha256": array_fingerprint(fused.key),
            "reference_query_sha256": array_fingerprint(reference.query),
            "reference_key_sha256": array_fingerprint(reference.key),
        },
        "error_report": errors,
        "rotation_table": table.table_report(),
        "rotation_invariants": invariants,
        "memory_accounting": accounting,
        "stability_cases": stability_reports,
        "timing_contract": {
            "deterministic_fields_only": True,
            "wall_clock_sidecar": "artifacts/timings.json",
            "wall_clock_sidecar_is_volatile": True,
            "reason": (
                "Repeated deterministic JSON comparisons must match field-for-field; measured "
                "nanoseconds cannot satisfy that contract and are reported separately."
            ),
        },
        "reproduction": {
            "command": "python3 generate_report.py",
            "deterministic_output": "artifacts/main_report.json",
            "sample_files": [
                "artifacts/main_query.npy",
                "artifacts/main_key.npy",
            ],
        },
    }
    return report, q, k


def _median_int(values: list[int]) -> float:
    return float(statistics.median(values)) if values else 0.0


def benchmark_timings(
    q: np.ndarray,
    k: np.ndarray,
    config: RopeConfig,
    plan: BlockPlan,
    table: RotaryTable,
    accounting: dict[str, Any],
    repetitions: int = 5,
    warmups: int = 1,
) -> dict[str, Any]:
    """Measure both pipelines separately; this payload is explicitly non-canonical."""

    fused_block_history: list[list[int]] = []
    two_stage_block_history: list[list[int]] = []
    fused_totals: list[int] = []
    two_stage_totals: list[int] = []
    reference: ReferenceResult | None = None
    fused_check: KernelResult | None = None
    two_stage_check: TwoStageResult | None = None

    for _ in range(warmups):
        fused_rope_reorder(q, k, config, plan=plan, table=table, collect_timings=False)
        two_stage_rope_then_reorder(
            q, k, config, plan=plan, table=table, collect_timings=False
        )

    for repetition in range(repetitions):
        fused = fused_rope_reorder(q, k, config, plan=plan, table=table)
        two_stage = two_stage_rope_then_reorder(q, k, config, plan=plan, table=table)
        fused_blocks = list(fused.block_times_ns)
        two_stage_blocks = [
            rotation + reorder
            for rotation, reorder in zip(
                two_stage.rotation_block_times_ns,
                two_stage.reorder_block_times_ns,
                strict=True,
            )
        ]
        fused_block_history.append(fused_blocks)
        two_stage_block_history.append(two_stage_blocks)
        fused_totals.append(sum(fused_blocks))
        two_stage_totals.append(sum(two_stage_blocks))
        if repetition == 0:
            reference = reference_rope_reorder(q, k, config)
            fused_check = fused
            two_stage_check = two_stage

    assert reference is not None and fused_check is not None and two_stage_check is not None
    for label, query, key in (
        ("fused", fused_check.query, fused_check.key),
        ("two_stage", two_stage_check.query, two_stage_check.key),
    ):
        error = full_error_report(
            query, key, reference.query, reference.key, FP32_TOLERANCE
        )
        if not error["all_elements_within_tolerance"]:
            raise RuntimeError(f"{label} output failed FP32 reference tolerance")

    per_block = []
    for index, entry in enumerate(accounting["per_block"]):
        fused_samples = [history[index] for history in fused_block_history]
        two_stage_samples = [history[index] for history in two_stage_block_history]
        per_block.append(
            {
                "block_id": entry["block_id"],
                "batch": entry["batch"],
                "head": entry["head"],
                "start_position": entry["start_position"],
                "length": entry["length"],
                "valid_positions": entry["valid_positions"],
                "is_boundary": entry["is_boundary"],
                "fused_ns_median": _median_int(fused_samples),
                "two_stage_ns_median": _median_int(two_stage_samples),
                "time_difference_ns_median": _median_int(two_stage_samples)
                - _median_int(fused_samples),
                "fused_bytes": entry["fused"]["total_bytes"],
                "two_stage_bytes": entry["two_stage"]["total_bytes"],
                "bytes_saved": entry["delta"]["bytes_saved"],
            }
        )

    fused_median = _median_int(fused_totals)
    two_stage_median = _median_int(two_stage_totals)
    return {
        "schema_version": "1.0.0",
        "volatile": True,
        "report_kind": "measured_wall_clock_sidecar",
        "source_deterministic_report": "artifacts/main_report.json",
        "config": config.to_dict(),
        "measurement": {
            "clock": "time.perf_counter_ns",
            "repetitions": repetitions,
            "warmups": warmups,
            "aggregation": "median per block across repetitions",
            "cpu_only": True,
        },
        "per_block": per_block,
        "summary": {
            "fused_total_ns_median": fused_median,
            "two_stage_total_ns_median": two_stage_median,
            "time_difference_ns_median": two_stage_median - fused_median,
            "fused_faster": bool(fused_median < two_stage_median),
            "speedup_ratio_two_stage_over_fused": (
                float(two_stage_median) / float(fused_median) if fused_median > 0.0 else 0.0
            ),
            "fused_total_bytes": accounting["totals"]["fused"]["total_bytes"],
            "two_stage_total_bytes": accounting["totals"]["two_stage"]["total_bytes"],
            "bytes_saved": accounting["totals"]["difference"]["bytes_saved"],
            "byte_reduction_ratio": accounting["totals"]["difference"][
                "byte_reduction_ratio"
            ],
        },
        "contract": {
            "deterministic": False,
            "reason": (
                "Measured wall-clock values vary between runs. Structural fields, byte counts, "
                "and correctness checks remain comparable to artifacts/main_report.json."
            ),
        },
    }


def stability_sample_configs() -> list[tuple[str, RopeConfig]]:
    return [
        (
            "non_divisible_boundary",
            RopeConfig(
                seed=31,
                batch_size=1,
                num_heads=3,
                sequence_length=37,
                head_dim=8,
                block_positions=8,
                theta_base=10_000.0,
                position_offset=0.125,
                input_layout="F",
            ),
        ),
        (
            "quarter_cycle_phase",
            RopeConfig(
                seed=47,
                batch_size=1,
                num_heads=3,
                sequence_length=25,
                head_dim=8,
                block_positions=8,
                theta_base=10_000.0,
                position_offset=float(np.pi / 2.0 - 2.0),
                input_layout="F",
            ),
        ),
        (
            "odd_head_count",
            RopeConfig(
                seed=59,
                batch_size=1,
                num_heads=7,
                sequence_length=32,
                head_dim=16,
                block_positions=8,
                theta_base=10_000.0,
                position_offset=0.875,
                input_layout="C",
            ),
        ),
    ]
