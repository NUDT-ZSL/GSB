"""Blocked mixed-precision triangular solve and per-task adaptive scaling."""

from __future__ import annotations

from typing import Any

import numpy as np

from .scaler import AdaptiveLossScaler


FLOAT16_MAX = float(np.finfo(np.float16).max)


def _json_float(value: float) -> float | None:
    numeric = float(value)
    return numeric if np.isfinite(numeric) else None


def build_triangular_system(task: dict[str, Any]) -> dict[str, Any]:
    """Build a deterministic triangular matrix and per-step RHS vectors."""

    system = task["system"]
    size = int(system["matrix_size"])
    lower = system["triangular"] == "lower"
    matrix_rng = np.random.default_rng(int(system["matrix_seed"]))
    rhs_rng = np.random.default_rng(int(system["rhs_seed"]))

    raw = matrix_rng.normal(
        0.0, float(system["offdiag_scale"]), size=(size, size)
    )
    mask = (
        np.tril(np.ones((size, size), dtype=bool), k=-1)
        if lower
        else np.triu(np.ones((size, size), dtype=bool), k=1)
    )
    matrix = raw * mask
    diagonal = 10.0 ** matrix_rng.uniform(
        np.log10(float(system["diagonal_min"])),
        np.log10(float(system["diagonal_max"])),
        size=size,
    )
    diagonal *= np.where(matrix_rng.random(size) < 0.5, -1.0, 1.0)
    matrix[np.diag_indices(size)] = diagonal

    matrix_low = np.asarray(matrix, dtype=np.float16)
    if np.any(matrix_low.diagonal() == 0):
        raise ValueError("a low-precision diagonal element underflowed to zero")
    if not np.all(np.isfinite(matrix_low)):
        raise ValueError("generated matrix is not finite in float16")

    scales = np.asarray(system["rhs_scales"], dtype=np.float64)
    if scales.ndim != 1 or scales.size < 1:
        raise ValueError("rhs_scales must be a non-empty vector")
    base_vectors = rhs_rng.standard_normal((scales.size, size))
    rhs = base_vectors * scales[:, None]
    return {
        "matrix_low": matrix_low,
        "rhs": rhs,
        "lower": lower,
        "matrix_dtype": "float16",
        "size": size,
    }


def _count_low_precision_issues(
    values: np.ndarray,
) -> tuple[int, int, np.ndarray, np.ndarray]:
    with np.errstate(over="ignore", under="ignore", invalid="ignore"):
        low = np.asarray(values, dtype=np.float16)
    nonfinite = ~np.isfinite(values)
    overflow = nonfinite | (np.abs(values) > FLOAT16_MAX)
    underflow = (values != 0.0) & (low == 0)
    return (
        int(np.count_nonzero(overflow)),
        int(np.count_nonzero(underflow)),
        overflow,
        low,
    )


def solve_low_precision_triangular(
    matrix_low: np.ndarray,
    rhs: np.ndarray,
    *,
    lower: bool = True,
    scale: float = 1.0,
    block_size: int = 8,
) -> dict[str, Any]:
    """Solve one triangular system with low-precision storage.

    The coefficient matrix is retained as float16. Only one row block of
    coefficients is upcast at a time, and all inner products/accumulations are
    performed in float64. No inverse or dense intermediate matrix is formed.
    """

    if scale <= 0.0 or not np.isfinite(scale):
        raise ValueError("scale must be finite and positive")
    if block_size < 1:
        raise ValueError("block_size must be positive")

    low_matrix = np.asarray(matrix_low, dtype=np.float16)
    rhs_high = np.asarray(rhs, dtype=np.float64)
    if low_matrix.ndim != 2 or low_matrix.shape[0] != low_matrix.shape[1]:
        raise ValueError("matrix_low must be square")
    if rhs_high.ndim != 1 or rhs_high.shape[0] != low_matrix.shape[0]:
        raise ValueError("rhs shape must match the matrix")
    if not np.all(np.isfinite(low_matrix)):
        raise ValueError("matrix_low must be finite")

    size = low_matrix.shape[0]
    scaled_rhs_high = rhs_high * scale
    (
        rhs_overflow_count,
        rhs_underflow_count,
        rhs_overflow_mask,
        rhs_low,
    ) = _count_low_precision_issues(scaled_rhs_high)

    if np.any(rhs_overflow_mask):
        return {
            "solution": np.full(size, np.nan, dtype=np.float64),
            "scaled_solution": np.full(size, np.nan, dtype=np.float64),
            "overflow": True,
            "underflow": bool(rhs_underflow_count),
            "overflow_count": int(rhs_overflow_count),
            "underflow_count": int(rhs_underflow_count),
            "rhs_overflow_count": int(rhs_overflow_count),
            "rhs_underflow_count": int(rhs_underflow_count),
            "solution_overflow_count": 0,
            "solution_underflow_count": 0,
            "max_abs_scaled_rhs": float(np.nanmax(np.abs(scaled_rhs_high))),
            "max_abs_scaled_solution": float("inf"),
            "solution_finite": False,
        }

    rhs_work = rhs_low.astype(np.float64)
    scaled_solution = np.empty(size, dtype=np.float64)
    block_size = min(block_size, size)

    if lower:
        for block_start in range(0, size, block_size):
            block_end = min(block_start + block_size, size)
            if block_start == 0:
                scaled_solution[block_start:block_end] = rhs_work[
                    block_start:block_end
                ]
            else:
                previous = low_matrix[
                    block_start:block_end, :block_start
                ].astype(np.float64)
                scaled_solution[block_start:block_end] = (
                    rhs_work[block_start:block_end]
                    - previous @ scaled_solution[:block_start]
                )
            for row in range(block_start, block_end):
                if row == block_start:
                    correction = 0.0
                else:
                    correction = float(
                        low_matrix[row, block_start:row].astype(np.float64)
                        @ scaled_solution[block_start:row]
                    )
                scaled_solution[row] = (
                    scaled_solution[row] - correction
                ) / float(low_matrix[row, row])
    else:
        for block_end in range(size, 0, -block_size):
            block_start = max(0, block_end - block_size)
            if block_end == size:
                scaled_solution[block_start:block_end] = rhs_work[
                    block_start:block_end
                ]
            else:
                following = low_matrix[
                    block_start:block_end, block_end:
                ].astype(np.float64)
                scaled_solution[block_start:block_end] = (
                    rhs_work[block_start:block_end]
                    - following @ scaled_solution[block_end:]
                )
            for row in range(block_end - 1, block_start - 1, -1):
                if row == block_end - 1:
                    correction = 0.0
                else:
                    correction = float(
                        low_matrix[row, row + 1 : block_end].astype(np.float64)
                        @ scaled_solution[row + 1 : block_end]
                    )
                scaled_solution[row] = (
                    scaled_solution[row] - correction
                ) / float(low_matrix[row, row])

    solution_overflow_count, solution_underflow_count, overflow_mask, _ = (
        _count_low_precision_issues(scaled_solution)
    )
    solution = scaled_solution / scale
    solution_finite = bool(np.all(np.isfinite(solution)))
    return {
        "solution": solution,
        "scaled_solution": scaled_solution,
        "overflow": bool(solution_overflow_count),
        "underflow": bool(solution_underflow_count or rhs_underflow_count),
        "overflow_count": int(
            rhs_overflow_count + solution_overflow_count
        ),
        "underflow_count": int(
            rhs_underflow_count + solution_underflow_count
        ),
        "rhs_overflow_count": int(rhs_overflow_count),
        "rhs_underflow_count": int(rhs_underflow_count),
        "solution_overflow_count": int(solution_overflow_count),
        "solution_underflow_count": int(solution_underflow_count),
        "max_abs_scaled_rhs": float(np.max(np.abs(scaled_rhs_high))),
        "max_abs_scaled_solution": float(
            np.max(np.abs(scaled_solution))
            if solution_finite
            else np.inf
        ),
        "solution_finite": solution_finite,
    }


def _empty_exception_counts() -> dict[str, int]:
    return {
        "overflow_values": 0,
        "underflow_values": 0,
        "overflow_count": 0,
        "underflow_count": 0,
        "floating_exception_count": 0,
        "overflow_steps": 0,
        "underflow_steps": 0,
        "attempts": 0,
    }


def _accumulate_exceptions(
    totals: dict[str, int], result: dict[str, Any]
) -> None:
    totals["overflow_values"] += int(result["overflow_count"])
    totals["underflow_values"] += int(result["underflow_count"])
    totals["overflow_count"] = totals["overflow_values"]
    totals["underflow_count"] = totals["underflow_values"]
    totals["floating_exception_count"] = (
        totals["overflow_values"] + totals["underflow_values"]
    )
    totals["overflow_steps"] += int(bool(result["overflow"]))
    totals["underflow_steps"] += int(bool(result["underflow"]))
    totals["attempts"] += 1


def _step_record(
    *,
    step: int,
    phase: str,
    scale_before: float,
    scale_after: float,
    result: dict[str, Any],
    adjustment: dict[str, Any] | None,
) -> dict[str, Any]:
    return {
        "step": int(step),
        "phase": phase,
        "scale_before": float(scale_before),
        "scale_after": float(scale_after),
        "overflow": bool(result["overflow"]),
        "underflow": bool(result["underflow"]),
        "overflow_count": int(result["overflow_count"]),
        "underflow_count": int(result["underflow_count"]),
        "rhs_overflow_count": int(result["rhs_overflow_count"]),
        "rhs_underflow_count": int(result["rhs_underflow_count"]),
        "solution_overflow_count": int(result["solution_overflow_count"]),
        "solution_underflow_count": int(result["solution_underflow_count"]),
        "max_abs_scaled_rhs": _json_float(result["max_abs_scaled_rhs"]),
        "max_abs_scaled_solution": _json_float(
            result["max_abs_scaled_solution"]
        ),
        "solution_finite": bool(result["solution_finite"]),
        "adjustment": adjustment,
    }


def solve_task_adaptive(
    task: dict[str, Any],
    *,
    initial_scale: float = 128.0,
    min_scale: float = 1.0e-4,
    max_scale: float = 2.0**24,
    backoff_factor: float = 0.5,
    growth_factor: float = 2.0,
    growth_interval: int = 3,
    block_size: int = 8,
    max_final_probes: int = 64,
) -> dict[str, Any]:
    """Run all RHS steps for one task, then probe until output is overflow-free."""

    system = build_triangular_system(task)
    scaler = AdaptiveLossScaler(
        initial_scale,
        min_scale=min_scale,
        max_scale=max_scale,
        backoff_factor=backoff_factor,
        growth_factor=growth_factor,
        growth_interval=growth_interval,
    )
    totals = _empty_exception_counts()
    step_records: list[dict[str, Any]] = []
    best_solution: np.ndarray | None = None
    best_step: int | None = None
    best_scale: float | None = None
    best_underflow = False
    best_overflow_free = False

    for step_index, rhs in enumerate(system["rhs"]):
        before = scaler.scale
        result = solve_low_precision_triangular(
            system["matrix_low"],
            rhs,
            lower=system["lower"],
            scale=before,
            block_size=block_size,
        )
        _accumulate_exceptions(totals, result)
        adjustment = scaler.observe(
            step_index,
            overflow=bool(result["overflow"]),
            underflow=bool(result["underflow"]),
            details={
                "overflow_count": int(result["overflow_count"]),
                "underflow_count": int(result["underflow_count"]),
                "max_abs_scaled_rhs": _json_float(
                    result["max_abs_scaled_rhs"]
                ),
                "max_abs_scaled_solution": _json_float(
                    result["max_abs_scaled_solution"]
                ),
            },
        )
        step_records.append(
            _step_record(
                step=step_index,
                phase="step",
                scale_before=before,
                scale_after=scaler.scale,
                result=result,
                adjustment=adjustment,
            )
        )
        if not result["overflow"] and result["solution_finite"]:
            best_solution = np.asarray(result["solution"], dtype=np.float64)
            best_step = step_index
            best_scale = before
            best_underflow = bool(result["underflow"])
            best_overflow_free = True

    probe_index = len(system["rhs"])
    probe_rhs = system["rhs"][-1]
    seen_probe_scales: set[float] = set()
    last_result: dict[str, Any] | None = None
    while probe_index < len(system["rhs"]) + max_final_probes:
        before = scaler.scale
        seen_probe_scales.add(before)
        result = solve_low_precision_triangular(
            system["matrix_low"],
            probe_rhs,
            lower=system["lower"],
            scale=before,
            block_size=block_size,
        )
        last_result = result
        _accumulate_exceptions(totals, result)
        adjustment = scaler.observe(
            probe_index,
            overflow=bool(result["overflow"]),
            underflow=bool(result["underflow"]),
            details={
                "overflow_count": int(result["overflow_count"]),
                "underflow_count": int(result["underflow_count"]),
                "max_abs_scaled_rhs": _json_float(
                    result["max_abs_scaled_rhs"]
                ),
                "max_abs_scaled_solution": _json_float(
                    result["max_abs_scaled_solution"]
                ),
            },
            phase="final_probe",
        )
        step_records.append(
            _step_record(
                step=probe_index,
                phase="final_probe",
                scale_before=before,
                scale_after=scaler.scale,
                result=result,
                adjustment=adjustment,
            )
        )
        probe_index += 1

        if not result["overflow"] and result["solution_finite"]:
            best_solution = np.asarray(result["solution"], dtype=np.float64)
            best_step = probe_index - 1
            best_scale = before
            best_underflow = bool(result["underflow"])
            best_overflow_free = True
            if not result["underflow"]:
                break

        if adjustment is None:
            break
        if scaler.scale in seen_probe_scales:
            break
        if (
            not result["overflow"]
            and result["underflow"]
            and adjustment["trigger"] != "underflow"
        ):
            break

    overflow_free_solution = best_overflow_free
    if best_solution is None:
        if last_result is not None and last_result["solution_finite"]:
            best_solution = np.asarray(
                last_result["solution"], dtype=np.float64
            )
        else:
            best_solution = np.full(
                system["size"], np.nan, dtype=np.float64
            )
        best_step = probe_index - 1 if probe_index else 0
        best_scale = scaler.scale
        overflow_free_solution = False

    solution_array = np.asarray(best_solution, dtype=np.float64)
    solved = bool(np.all(np.isfinite(solution_array)))
    trajectory = {
        **scaler.snapshot(),
        "events": list(scaler.events),
        "steps": step_records,
        "exception_counts": dict(totals),
        "selected_step": best_step,
        "selected_scale": float(best_scale) if best_scale is not None else None,
        "selected_solution_underflow": bool(best_underflow),
        "solved": bool(solved),
        "overflow_free_solution": bool(overflow_free_solution),
    }
    solution_json = [
        float(value) if np.isfinite(value) else None
        for value in solution_array
    ]
    return {
        "task_id": task["task_id"],
        "solution": solution_json,
        "solution_contains_nonfinite": bool(
            not np.all(np.isfinite(solution_array))
        ),
        "matrix_dtype": system["matrix_dtype"],
        "accumulator_dtype": "float64",
        "triangular": "lower" if system["lower"] else "upper",
        "matrix_size": int(system["size"]),
        "block_size": int(min(block_size, system["size"])),
        "exception_counts": dict(totals),
        "scaling": trajectory,
    }
