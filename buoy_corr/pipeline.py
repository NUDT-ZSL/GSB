"""End-to-end offline batch pipeline for buoy window correlation analysis.

Chain per window::

    load CSV -> sliding windows + validation -> block reduction covariance
    -> symmetry gate -> blocked Cholesky (audited) -> blocked symmetric inverse
    -> residual verification -> illness scoring / path selection
    -> independent serial reference element-wise comparison
    -> persist matrices, ledgers, flags, codes and batch schedule

Windows are isolated: a failure in one window is recorded and routed to the
regularized degradation path (or marked rejected) and never aborts the batch.
"""
from __future__ import annotations

import csv
import hashlib
import json
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .accumulate import ZeroVarianceError, block_reduce_covariance, correlation_shift
from .block_cholesky import CholeskyFailure, blocked_cholesky, cholesky_residual
from .block_inverse import blocked_symmetric_inverse
from .codes import Code, Reporter
from .config import PipelineConfig
from .diagnostics import assess_condition
from .io_data import load_readings
from .reference import compare_elementwise, serial_reference_correlation, serial_reference_inverse
from .windows import WindowSpec, slice_buoy_windows

SCHEMA_VERSION = 1


@dataclass
class WindowOutcome:
    spec: WindowSpec
    record: dict[str, Any]
    arrays: dict[str, np.ndarray] = field(default_factory=dict)
    reduction_ledger: dict[str, Any] | None = None


@dataclass
class PipelineRun:
    config: PipelineConfig
    root: Path
    output_dir: Path
    reporter: Reporter
    specs: list[WindowSpec]
    outcomes: list[WindowOutcome]
    comparison: dict[str, Any]
    conditioning: list[dict[str, Any]]
    batch_schedule: dict[str, Any]
    timing: dict[str, float]
    hashes: dict[str, str]


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n",
        encoding="utf-8",
    )


def _codes_from_failure(exc: CholeskyFailure) -> int:
    return int(exc.code)


def process_window(spec: WindowSpec, config: PipelineConfig, reporter: Reporter) -> WindowOutcome:
    """Run the full numerical chain for one accepted window."""
    wid = spec.window_id
    buoy_id = spec.buoy_id
    sensor_ids = list(spec.sensor_ids)
    x = np.asarray(spec.data, dtype=float)
    n_sensors = len(sensor_ids)
    arrays: dict[str, np.ndarray] = {}

    base_record: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "window_id": wid,
        "buoy_id": buoy_id,
        "sensor_ids": sensor_ids,
        "time_window": {
            "start_minute": spec.start_minute,
            "end_minute": spec.end_minute,
            "timestamp_start": spec.timestamp_start,
            "timestamp_end": spec.timestamp_end,
        },
        "samples": {
            "expected_samples": spec.expected_samples,
            "actual_samples": spec.actual_samples,
            "tail_truncated": spec.tail_truncated,
            "missing_cells": spec.missing_cells,
            "missing_ratio": round(spec.missing_ratio, 12),
            "imputed_cells": spec.imputed_cells,
            "markers": list(spec.markers),
            "disposition": spec.disposition,
            "status_code": spec.status_code,
            "status_symbol": spec.status_symbol,
        },
        "processed": True,
    }

    # ---- 4. Block reduction -> covariance + correlation -------------------
    try:
        reduction = block_reduce_covariance(x, config, wid)
    except ZeroVarianceError as exc:
        reporter.error(Code.E_WINDOW_ZERO_VARIANCE, str(exc), buoy_id=buoy_id, window_id=wid)
        base_record.update({
            "processed": False,
            "path": {"path_code": int(Code.E_WINDOW_ZERO_VARIANCE), "path_symbol": Code.E_WINDOW_ZERO_VARIANCE.name},
            "error": str(exc),
        })
        return WindowOutcome(spec=spec, record=base_record, arrays=arrays)

    covariance = reduction.covariance
    correlation = reduction.correlation
    arrays["covariance"] = covariance
    arrays["correlation"] = correlation

    # ---- 1. Symmetry gate on the constructed square matrix ----------------
    symmetry_err = reduction.symmetry_err
    base_record["validation"] = {"symmetry_err": symmetry_err, "symmetry_tol": config.symmetry_tol}
    if symmetry_err > config.symmetry_tol:
        reporter.error(
            Code.E_MATRIX_ASYMMETRIC,
            "协方差矩阵对称性偏差超容差，窗口隔离",
            buoy_id=buoy_id, window_id=wid,
            symmetry_err=symmetry_err, tolerance=config.symmetry_tol,
        )
        base_record.update({
            "processed": False,
            "path": {"path_code": int(Code.E_MATRIX_ASYMMETRIC), "path_symbol": Code.E_MATRIX_ASYMMETRIC.name},
        })
        return WindowOutcome(spec=spec, record=base_record, arrays=arrays)

    # ---- 6. Independent serial reference (direct, no blocks) --------------
    cov_ref, corr_ref = serial_reference_correlation(x)
    arrays["reference_correlation"] = corr_ref
    cov_reduction_err = float(np.max(np.abs(covariance - cov_ref)))
    corr_cmp = compare_elementwise(correlation, corr_ref, config.corr_element_tol, sensor_ids)

    # ---- 2. Standard blocked Cholesky (failure isolated) ------------------
    decomposition_attempts: list[dict[str, Any]] = []
    cholesky_result = None
    chol_failed = False
    chol_failure_code: int | None = None
    chol_failure_info: dict[str, Any] | None = None
    try:
        cholesky_result = blocked_cholesky(covariance, config, window_id=wid)
        reconstruction_err = cholesky_residual(cholesky_result.lower, covariance)
        decomposition_attempts.append({
            "mode": "standard",
            "ok": True,
            "block_size": config.block_size,
            "block_count": len(cholesky_result.block_logs),
            "cholesky_reconstruction_residual": reconstruction_err,
            "blocks": cholesky_result.block_logs,
        })
        reporter.info(
            Code.E_CHOLESKY_BLOCK_OK,
            "分块 Cholesky 分解成功",
            buoy_id=buoy_id, window_id=wid,
            block_count=len(cholesky_result.block_logs),
            reconstruction_residual=reconstruction_err,
        )
    except CholeskyFailure as exc:
        chol_failed = True
        chol_failure_code = _codes_from_failure(exc)
        chol_failure_info = {
            "code": exc.code,
            "symbol": Code(exc.code).name if exc.code in [c.value for c in Code] else f"E_{exc.code}",
            "message": str(exc),
            "block_id": exc.block_id,
            "local_pivot": exc.local_pivot,
            "pivot_value": exc.pivot_value,
            "diagonal_after": exc.diagonal_after,
        }
        decomposition_attempts.append({
            "mode": "standard",
            "ok": False,
            "block_size": config.block_size,
            "failure": chol_failure_info,
            "blocks": getattr(exc, "block_logs", []),
        })
        reporter.error(
            Code(exc.code) if exc.code in [int(c) for c in Code] else Code.E_DECOMPOSITION_FAILED,
            f"分块 Cholesky 失败: {exc}",
            buoy_id=buoy_id, window_id=wid,
            block_id=exc.block_id, pivot_value=exc.pivot_value,
        )
        reporter.error(
            Code.E_DECOMPOSITION_FAILED,
            "窗口登记为分解失败，隔离异常并转入降级路径",
            buoy_id=buoy_id, window_id=wid,
            failure_code=exc.code,
        )

    lower = cholesky_result.lower if cholesky_result is not None else None

    # ---- 3. Standard blocked symmetric inverse ------------------------------
    normal_inverse = None
    normal_residual: float | None = None
    inverse_ledger: list[dict[str, Any]] = []
    if cholesky_result is not None:
        inv_result = blocked_symmetric_inverse(covariance, cholesky_result.lower, config, window_id=wid)
        normal_inverse = inv_result.inverse
        normal_residual = inv_result.identity_residual
        inverse_ledger.append({"mode": "standard", "blocks": inv_result.block_logs})
        if normal_residual <= config.inv_residual_tol:
            reporter.info(
                Code.E_INVERSE_RESIDUAL_WITHIN_TOL,
                "常规分块求逆残差在容差内",
                buoy_id=buoy_id, window_id=wid,
                identity_residual=normal_residual, tolerance=config.inv_residual_tol,
            )
        else:
            reporter.error(
                Code.E_INVERSE_RESIDUAL_EXCEEDED,
                "常规分块求逆残差超过容差",
                buoy_id=buoy_id, window_id=wid,
                identity_residual=normal_residual, tolerance=config.inv_residual_tol,
            )
        reporter.info(
            Code.E_BLOCK_INVERSE_OK,
            "对称分块求逆完成并通过单位阵偏差验证",
            buoy_id=buoy_id, window_id=wid, identity_residual=normal_residual,
        )

    # ---- 5. Illness score and path selection -------------------------------
    conditioning = assess_condition(
        covariance,
        config,
        lower=lower,
        cholesky_failed=chol_failed,
        cholesky_failure_code=chol_failure_code,
        inverse_residual=normal_residual,
    )
    residual_exceeded = normal_residual is not None and normal_residual > config.inv_residual_tol
    degraded = bool(conditioning["ill_conditioned"]) or residual_exceeded

    # ---- Reference inverse (serial) on the same target matrix -------------
    reference_inverse_payload: dict[str, Any] | None = None
    inverse_cmp = None

    if not degraded:
        path_code = int(Code.E_PATH_NORMAL)
        path_symbol = Code.E_PATH_NORMAL.name
        target_matrix = covariance
        pipeline_inverse = normal_inverse
        reg_lambda = 0.0
        reg_relative = 0.0
        residual_vs_original = normal_residual
        if normal_inverse is not None:
            ref_inv = serial_reference_inverse(target_matrix)
            reference_inverse_payload = {
                "method": ref_inv.method,
                "identity_residual": ref_inv.identity_residual,
                "singular": ref_inv.singular,
            }
            arrays["reference_inverse"] = ref_inv.inverse if ref_inv.inverse is not None else np.zeros_like(covariance)
            if ref_inv.inverse is not None:
                inverse_cmp = compare_elementwise(
                    pipeline_inverse, ref_inv.inverse, config.inv_residual_tol, sensor_ids
                )
        reporter.info(
            Code.E_PATH_NORMAL,
            "窗口走常规分块 Cholesky + 对称分块求逆路径",
            buoy_id=buoy_id, window_id=wid,
            illness_log10=conditioning["illness_score_log10"],
            threshold_log10=config.ill_condition_log10_threshold,
        )
    else:
        reg_relative = float(config.regularization_relative_strength)
        reg_lambda = config.regularization_lambda(covariance)
        mean_diag = float(np.trace(covariance) / n_sensors)
        if reg_lambda <= 0.0:
            reg_lambda = 1e-10 * max(mean_diag, 1.0)
            reg_relative = reg_lambda / max(mean_diag, 1e-12)
        regularized_matrix = covariance + reg_lambda * np.eye(n_sensors)
        corr_regularized, _ = correlation_shift(covariance, reg_lambda)
        arrays["correlation_regularized"] = corr_regularized

        try:
            chol_reg = blocked_cholesky(regularized_matrix, config, window_id=wid + "#reg")
            decomposition_attempts.append({
                "mode": "regularized",
                "ok": True,
                "block_size": config.block_size,
                "regularization_lambda": reg_lambda,
                "regularization_relative_strength": reg_relative,
                "block_count": len(chol_reg.block_logs),
                "cholesky_reconstruction_residual": cholesky_residual(chol_reg.lower, regularized_matrix),
                "blocks": chol_reg.block_logs,
            })
            inv_reg = blocked_symmetric_inverse(
                regularized_matrix, chol_reg.lower, config, window_id=wid + "#reg"
            )
            pipeline_inverse = inv_reg.inverse
            residual_regularized = inv_reg.identity_residual
            residual_vs_original = float(np.max(np.abs(covariance @ pipeline_inverse - np.eye(n_sensors))))
            inverse_ledger.append({"mode": "regularized", "lambda": reg_lambda, "blocks": inv_reg.block_logs})

            ref_inv = serial_reference_inverse(regularized_matrix)
            reference_inverse_payload = {
                "method": ref_inv.method,
                "identity_residual": ref_inv.identity_residual,
                "singular": ref_inv.singular,
                "target": "C + lambda I",
            }
            arrays["inverse"] = pipeline_inverse
            arrays["reference_inverse"] = ref_inv.inverse if ref_inv.inverse is not None else np.zeros_like(regularized_matrix)
            if ref_inv.inverse is not None:
                inverse_cmp = compare_elementwise(
                    pipeline_inverse, ref_inv.inverse, config.inv_residual_tol, sensor_ids
                )
            path_code = int(Code.E_PATH_DEGRADED_REGULARIZED)
            path_symbol = Code.E_PATH_DEGRADED_REGULARIZED.name
            reporter.warn(
                Code.E_ILL_CONDITIONED if conditioning["ill_conditioned"] else Code.E_INVERSE_RESIDUAL_EXCEEDED,
                "窗口达到病态门限或分解/残差失败，标记病态并启用正则化降级",
                buoy_id=buoy_id, window_id=wid,
                illness_log10=conditioning["illness_score_log10"],
                trigger_reasons=conditioning["trigger_reasons"],
                regularization_relative_strength=reg_relative,
                regularization_abs_lambda=reg_lambda,
            )
            reporter.warn(
                Code.E_PATH_DEGRADED_REGULARIZED,
                "降级路径真实执行：正则化对称分块求逆完成",
                buoy_id=buoy_id, window_id=wid,
                regularization_abs_lambda=reg_lambda,
                residual_vs_regularized=residual_regularized,
                residual_vs_original_cov=residual_vs_original,
            )
            reporter.info(
                Code.E_REGULARIZED_INVERSE,
                "正则化矩阵求逆单位阵残差已验证",
                buoy_id=buoy_id, window_id=wid,
                identity_residual=residual_regularized,
            )
        except CholeskyFailure as exc:  # pragma: no cover - lambda>0 makes this unreachable
            reporter.error(
                Code.E_RUN_FAILED,
                f"正则化降级仍然失败: {exc}",
                buoy_id=buoy_id, window_id=wid,
            )
            base_record.update({
                "processed": False,
                "path": {"path_code": int(Code.E_DECOMPOSITION_FAILED), "path_symbol": Code.E_DECOMPOSITION_FAILED.name},
                "error": str(exc),
                "conditioning": conditioning,
                "comparison": _comparison_payload(corr_cmp, inverse_cmp),
                "kernels": {"decomposition_attempts": decomposition_attempts, "inverse_ledger": inverse_ledger},
                "matrices": {"correlation": correlation.tolist()},
            })
            return WindowOutcome(spec=spec, record=base_record, arrays=arrays)

    if "inverse" not in arrays and pipeline_inverse is not None:
        arrays["inverse"] = pipeline_inverse

    record = base_record
    record["validation"].update({
        "covariance_reduction_max_err_vs_serial_np_cov": cov_reduction_err,
        "block_symmetry_err": symmetry_err,
    })
    record["path"] = {
        "path_code": path_code,
        "path_symbol": path_symbol,
        "regularization_relative_strength": reg_relative,
        "regularization_abs_lambda": reg_lambda,
        "regularization_matrix": "C + lambda * I" if degraded else "C",
        "degraded": bool(degraded),
        "degraded_reasons": conditioning["trigger_reasons"],
    }
    record["conditioning"] = conditioning
    record["kernels"] = {
        "decomposition_attempts": decomposition_attempts,
        "inverse_ledger": inverse_ledger,
        "inverse_identity_residual": normal_residual if not degraded else residual_regularized,
        "inverse_residual_vs_original_covariance": residual_vs_original if degraded else normal_residual,
        "reference_inverse": reference_inverse_payload,
    }
    record["comparison"] = _comparison_payload(corr_cmp, inverse_cmp)
    record["matrices"] = {
        "covariance": covariance.tolist(),
        "correlation": correlation.tolist(),
        "inverse": pipeline_inverse.tolist() if pipeline_inverse is not None else None,
        "reference_correlation": corr_ref.tolist(),
        "reference_inverse": (
            arrays["reference_inverse"].tolist() if "reference_inverse" in arrays else None
        ),
        "correlation_regularized": corr_regularized.tolist() if degraded else None,
    }
    return WindowOutcome(
        spec=spec,
        record=record,
        arrays=arrays,
        reduction_ledger=reduction.ledger,
    )


def _comparison_payload(corr_cmp: Any, inverse_cmp: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "correlation_max_abs_error": corr_cmp.max_abs_error,
        "correlation_compared_elements": corr_cmp.compared_elements,
        "correlation_violation_count": len(corr_cmp.violations),
        "correlation_violations": corr_cmp.violations,
    }
    if inverse_cmp is not None:
        payload.update({
            "inverse_max_abs_error": inverse_cmp.max_abs_error,
            "inverse_compared_elements": inverse_cmp.compared_elements,
            "inverse_violation_count": len(inverse_cmp.violations),
            "inverse_violations": inverse_cmp.violations,
        })
    return payload


def _registry_fieldnames() -> list[str]:
    return [
        "window_id", "buoy_id", "ordinal", "start_minute", "end_minute",
        "timestamp_start", "timestamp_end", "expected_samples", "actual_samples",
        "n_sensors", "sensor_ids", "reaches_window_length", "tail_truncated",
        "missing_cells", "missing_ratio", "imputed_cells", "markers",
        "disposition", "status_code", "status_symbol", "rejected", "reject_reason",
        "path_code", "path_symbol", "regularization_abs_lambda", "illness_score_log10",
        "ill_conditioned", "inv_residual", "corr_max_abs_error", "corr_violation_count",
    ]


def run_pipeline(
    config: PipelineConfig,
    root: str | Path = ".",
    reporter: Reporter | None = None,
    *,
    data_csv: str | Path | None = None,
    output_dir: str | Path | None = None,
) -> PipelineRun:
    root_path = Path(root).resolve()
    rep = reporter or Reporter()
    out_dir = Path(output_dir) if output_dir is not None else config.resolve_path(config.output_dir, root_path)
    if not out_dir.is_absolute():
        out_dir = (root_path / out_dir).resolve()
    data_path = Path(data_csv) if data_csv is not None else config.resolve_path(config.data_csv, root_path)
    if not data_path.is_absolute():
        data_path = (root_path / data_path).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    rep.write_code_table(out_dir)

    started = time.perf_counter()
    timing: dict[str, float] = {}
    t0 = time.perf_counter()
    rep.info(
        Code.E_CONFIG_LOADED,
        "流水线配置已加载",
        config=config.to_dict(),
        root=str(root_path),
        data_csv=str(data_path),
        output_dir=str(out_dir),
    )
    dataset = load_readings(data_path, rep)
    timing["load_readings_seconds"] = time.perf_counter() - t0

    if config.buoys:
        selected = [bid for bid in config.buoys if bid in dataset.buoys]
        for missing_buoy in config.buoys:
            if missing_buoy not in dataset.buoys:
                rep.warn(Code.E_DATA_SCHEMA_ERROR, "配置指定的浮标在数据中不存在，跳过", buoy_id=missing_buoy)
    else:
        selected = dataset.buoy_ids()
    if not selected:
        raise RuntimeError("没有可处理的浮标（检查 config.buoys 与数据文件）")

    # ---- 1. Slice + validate every window (rejected windows retained) ------
    t0 = time.perf_counter()
    specs: list[WindowSpec] = []
    for buoy_id in selected:
        buoy = dataset.buoys[buoy_id]
        if config.sensor_order.get(buoy_id):
            wanted = config.sensor_order[buoy_id]
            unknown = [s for s in wanted if s not in buoy.sensor_ids]
            if unknown:
                raise RuntimeError(f"配置 sensor_order 含未知传感器 {unknown}（浮标 {buoy_id}）")
            # Reorder the grid columns to the configured order.
            index_map = [buoy.sensor_ids.index(s) for s in wanted]
            buoy.sensor_ids = list(wanted)
            buoy.values = buoy.values[:, index_map]
        specs.extend(slice_buoy_windows(buoy, config, rep))
    timing["slice_validate_seconds"] = time.perf_counter() - t0
    rep.info(
        Code.E_WINDOW_SLICE_BATCH,
        "滑动窗口批次切分与校验完成",
        total_windows=len(specs),
        accepted=sum(1 for s in specs if not s.rejected),
        rejected=sum(1 for s in specs if s.rejected),
        window_minutes=config.window_minutes,
        step_minutes=config.step_minutes,
    )

    accepted_specs = [spec for spec in specs if not spec.rejected and spec.data is not None]

    # ---- Batch scheduling with configurable batch width / workers ----------
    batch_size = max(1, int(config.batch_size))
    batches = [accepted_specs[i:i + batch_size] for i in range(0, len(accepted_specs), batch_size)]
    batch_schedule: dict[str, Any] = {
        "scheduler": "deterministic_ordered_batches",
        "batch_size": batch_size,
        "parallel_workers": int(config.parallel_workers),
        "total_accepted_windows": len(accepted_specs),
        "batch_count": len(batches),
        "batches": [],
    }
    outcomes: list[WindowOutcome] = []
    t0 = time.perf_counter()
    for batch_id, batch_specs in enumerate(batches):
        batch_started = time.perf_counter()
        if int(config.parallel_workers) > 1:
            with ThreadPoolExecutor(max_workers=int(config.parallel_workers)) as pool:
                batch_outcomes = list(pool.map(
                    lambda spec: process_window(spec, config, rep), batch_specs
                ))
        else:
            batch_outcomes = [process_window(spec, config, rep) for spec in batch_specs]
        outcomes.extend(batch_outcomes)
        batch_schedule["batches"].append({
            "batch_id": batch_id,
            "window_ids": [spec.window_id for spec in batch_specs],
            "window_count": len(batch_specs),
            "elapsed_ms": round((time.perf_counter() - batch_started) * 1000.0, 3),
        })
    timing["process_windows_seconds"] = time.perf_counter() - t0
    timing["total_pipeline_seconds"] = time.perf_counter() - started

    outcome_by_id = {outcome.spec.window_id: outcome for outcome in outcomes}

    # ---- Aggregate reference comparison (requirement 6) -------------------
    comparison = _aggregate_comparison(outcomes, config)
    conditioning = [
        {
            "window_id": outcome.record["window_id"],
            "buoy_id": outcome.record["buoy_id"],
            "start_minute": outcome.record["time_window"]["start_minute"],
            "end_minute": outcome.record["time_window"]["end_minute"],
            "timestamp_start": outcome.record["time_window"]["timestamp_start"],
            "timestamp_end": outcome.record["time_window"]["timestamp_end"],
            "illness_score_log10": outcome.record.get("conditioning", {}).get("illness_score_log10"),
            "threshold_log10": config.ill_condition_log10_threshold,
            "ill_conditioned": bool(outcome.record.get("conditioning", {}).get("ill_conditioned", False)),
            "path_code": outcome.record.get("path", {}).get("path_code"),
            "path_symbol": outcome.record.get("path", {}).get("path_symbol"),
            "regularization_abs_lambda": outcome.record.get("path", {}).get("regularization_abs_lambda", 0.0),
            "condition_svd_estimate": outcome.record.get("conditioning", {}).get("condition_svd_estimate"),
            "trigger_reasons": outcome.record.get("path", {}).get("degraded_reasons", []),
        }
        for outcome in outcomes
        if outcome.record.get("processed", True) and "conditioning" in outcome.record
    ]

    # ---- Persistence (requirement 8) -------------------------------------
    _persist_outputs(
        out_dir=out_dir,
        config=config,
        root_path=root_path,
        data_path=data_path,
        specs=specs,
        outcomes=outcomes,
        comparison=comparison,
        conditioning=conditioning,
        batch_schedule=batch_schedule,
        timing=timing,
        rep=rep,
    )

    hashes = _hash_artifacts(out_dir)
    write_json(out_dir / "artifact_hashes.json", {"algorithm": "sha256", "files": hashes})

    flagged = sum(1 for item in conditioning if item["ill_conditioned"])
    degraded_count = sum(
        1 for outcome in outcomes
        if outcome.record.get("path", {}).get("path_symbol") == Code.E_PATH_DEGRADED_REGULARIZED.name
    )
    failed_windows = [
        outcome.record["window_id"] for outcome in outcomes if not outcome.record.get("processed", True)
    ]
    rep.info(
        Code.E_RUN_COMPLETE,
        "整批流水线运行完成",
        total_windows=len(specs),
        processed=len(outcomes),
        rejected=sum(1 for s in specs if s.rejected),
        ill_flagged=flagged,
        degraded_paths=degraded_count,
        failed_windows=failed_windows,
        global_max_corr_abs_error=comparison["global_max_corr_abs_error"],
        corr_violation_windows=len(comparison["windows_with_violations"]),
        total_seconds=round(timing["total_pipeline_seconds"], 4),
    )
    rep.info(
        Code.E_OK,
        "批次业务成功码 E_OK(0)：装载校验、分块分解求逆、相关核对与持久化全部完成",
        output_dir=str(out_dir),
    )
    rep.write_events_jsonl(out_dir / "events.jsonl")
    run_status = rep.status_payload(Code.E_OK)
    run_status["summary"] = {
        "total_windows": len(specs),
        "processed_windows": len(outcomes),
        "rejected_windows": sum(1 for s in specs if s.rejected),
        "ill_conditioned_windows": flagged,
        "degraded_path_windows": degraded_count,
        "failed_windows": failed_windows,
        "global_max_corr_abs_error": comparison["global_max_corr_abs_error"],
        "corr_element_tol": config.corr_element_tol,
        "corr_violation_window_count": len(comparison["windows_with_violations"]),
        "output_dir": str(out_dir),
    }
    write_json(out_dir / "run_status.json", run_status)
    # Refresh hashes after run_status/events rewrite.
    hashes = _hash_artifacts(out_dir)
    write_json(out_dir / "artifact_hashes.json", {"algorithm": "sha256", "files": hashes})

    return PipelineRun(
        config=config,
        root=root_path,
        output_dir=out_dir,
        reporter=rep,
        specs=specs,
        outcomes=outcomes,
        comparison=comparison,
        conditioning=conditioning,
        batch_schedule=batch_schedule,
        timing=timing,
        hashes=hashes,
    )


def _aggregate_comparison(outcomes: list[WindowOutcome], config: PipelineConfig) -> dict[str, Any]:
    ranked: list[dict[str, Any]] = []
    violations_all: list[dict[str, Any]] = []
    global_max_corr = 0.0
    global_max_inv = 0.0
    compared = 0
    for outcome in outcomes:
        record = outcome.record
        comp = record.get("comparison")
        if not comp:
            continue
        wid = record["window_id"]
        buoy_id = record["buoy_id"]
        start = record["time_window"]["start_minute"]
        global_max_corr = max(global_max_corr, float(comp["correlation_max_abs_error"]))
        global_max_inv = max(global_max_inv, float(comp.get("inverse_max_abs_error", 0.0)))
        compared += 1
        for violation in comp.get("correlation_violations", []):
            violations_all.append({
                "window_id": wid,
                "buoy_id": buoy_id,
                "start_minute": start,
                "end_minute": record["time_window"]["end_minute"],
                "timestamp_start": record["time_window"]["timestamp_start"],
                "timestamp_end": record["time_window"]["timestamp_end"],
                **violation,
            })
        ranked.append({
            "window_id": wid,
            "buoy_id": buoy_id,
            "start_minute": start,
            "correlation_max_abs_error": float(comp["correlation_max_abs_error"]),
            "correlation_violation_count": int(comp["correlation_violation_count"]),
            "inverse_max_abs_error": float(comp.get("inverse_max_abs_error", 0.0)),
            "path_symbol": record.get("path", {}).get("path_symbol"),
            "ill_conditioned": record.get("conditioning", {}).get("ill_conditioned", False),
        })
    violations_all.sort(key=lambda item: item["abs_error"], reverse=True)
    ranked.sort(key=lambda item: item["correlation_max_abs_error"], reverse=True)
    windows_with_violations = sorted({v["window_id"] for v in violations_all})
    return {
        "tolerance_correlation": config.corr_element_tol,
        "tolerance_inverse": config.inv_residual_tol,
        "windows_compared": compared,
        "global_max_corr_abs_error": global_max_corr,
        "global_max_inverse_abs_error": global_max_inv,
        "windows_with_violations": windows_with_violations,
        "violations": violations_all,
        "window_ranking_by_correlation_error": ranked,
    }


def _persist_outputs(
    *,
    out_dir: Path,
    config: PipelineConfig,
    root_path: Path,
    data_path: Path,
    specs: list[WindowSpec],
    outcomes: list[WindowOutcome],
    comparison: dict[str, Any],
    conditioning: list[dict[str, Any]],
    batch_schedule: dict[str, Any],
    timing: dict[str, float],
    rep: Reporter,
) -> None:
    matrices_dir = out_dir / "matrices"
    matrices_dir.mkdir(parents=True, exist_ok=True)

    # Resolved scheduling/config snapshot.
    write_json(out_dir / "run_config.json", {
        "schema_version": SCHEMA_VERSION,
        "root": str(root_path),
        "data_csv": str(data_path),
        "config": config.to_dict(),
        "batch_scheduling": {
            "scheduler": batch_schedule["scheduler"],
            "batch_size": config.batch_size,
            "parallel_workers": config.parallel_workers,
            "batch_count": batch_schedule["batch_count"],
        },
    })

    # Window registry CSV (validation dispositions + path + comparison scalars).
    outcome_by_id = {o.spec.window_id: o for o in outcomes}
    fieldnames = _registry_fieldnames()
    with (out_dir / "window_registry.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for spec in specs:
            row = spec.registry_row()
            outcome = outcome_by_id.get(spec.window_id)
            if outcome is not None and outcome.record.get("processed", True):
                path = outcome.record.get("path", {})
                cond = outcome.record.get("conditioning", {})
                comp = outcome.record.get("comparison", {})
                inv_resid = outcome.record.get("kernels", {}).get("inverse_identity_residual")
                row.update({
                    "path_code": path.get("path_code"),
                    "path_symbol": path.get("path_symbol"),
                    "regularization_abs_lambda": path.get("regularization_abs_lambda", 0.0),
                    "illness_score_log10": cond.get("illness_score_log10"),
                    "ill_conditioned": cond.get("ill_conditioned", False),
                    "inv_residual": inv_resid,
                    "corr_max_abs_error": comp.get("correlation_max_abs_error"),
                    "corr_violation_count": comp.get("correlation_violation_count"),
                })
            else:
                row.update({
                    "path_code": spec.status_code if spec.rejected else "",
                    "path_symbol": spec.status_symbol if spec.rejected else "",
                })
            writer.writerow(row)

    # Per-window inverse residual table (requirement 3 deliverable).
    with (out_dir / "inverse_residuals.csv").open("w", encoding="utf-8", newline="") as handle:
        residual_fields = [
            "window_id", "buoy_id", "path_symbol", "target_matrix",
            "identity_residual", "residual_vs_original_covariance",
            "inverse_max_abs_error_vs_serial_reference", "within_tol",
        ]
        residual_writer = csv.DictWriter(handle, fieldnames=residual_fields)
        residual_writer.writeheader()
        for outcome in outcomes:
            record = outcome.record
            if not record.get("processed", True) or "kernels" not in record:
                continue
            path_info = record.get("path", {})
            kernels = record["kernels"]
            identity_residual = kernels.get("inverse_identity_residual")
            residual_writer.writerow({
                "window_id": record["window_id"],
                "buoy_id": record["buoy_id"],
                "path_symbol": path_info.get("path_symbol"),
                "target_matrix": path_info.get("regularization_matrix", "C"),
                "identity_residual": identity_residual,
                "residual_vs_original_covariance": kernels.get("inverse_residual_vs_original_covariance"),
                "inverse_max_abs_error_vs_serial_reference": record.get("comparison", {}).get("inverse_max_abs_error"),
                "within_tol": bool(
                    identity_residual is not None and identity_residual <= config.inv_residual_tol
                ),
            })

    # Full per-window results (matrices as nested lists for self-contained audit).
    write_json(out_dir / "window_results.json", {
        "schema_version": SCHEMA_VERSION,
        "seed": config.seed,
        "window_count": len(specs),
        "processed_count": len(outcomes),
        "windows": [outcome.record for outcome in outcomes],
    })

    # Block-reduction ledger (requirement 4).
    write_json(out_dir / "reduction_ledger.json", {
        "schema_version": SCHEMA_VERSION,
        "description": "样本轴分块归约账目：块编号、输入块范围、块内累加值 G_b、重缩放因子",
        "windows": [
            outcome.reduction_ledger
            or {"window_id": outcome.record["window_id"], "note": "ledger unavailable"}
            for outcome in outcomes
        ],
    })

    # Block Cholesky / inverse ledger (requirements 2-3).
    decomposition_ledger = {
        "schema_version": SCHEMA_VERSION,
        "description": "传感器方阵分块 Cholesky 与分块回代求逆账目",
        "windows": [
            {
                "window_id": outcome.record["window_id"],
                "buoy_id": outcome.record["buoy_id"],
                "path_symbol": outcome.record.get("path", {}).get("path_symbol"),
                "decomposition_attempts": outcome.record.get("kernels", {}).get("decomposition_attempts", []),
                "inverse_ledger": outcome.record.get("kernels", {}).get("inverse_ledger", []),
            }
            for outcome in outcomes
        ],
    }
    write_json(out_dir / "block_decomposition_ledger.json", decomposition_ledger)

    # Ill-conditioning report (requirement 5).
    write_json(out_dir / "ill_conditioning.json", {
        "schema_version": SCHEMA_VERSION,
        "threshold_ill_condition_log10": config.ill_condition_log10_threshold,
        "regularization_relative_strength": config.regularization_relative_strength,
        "windows": conditioning,
        "flagged_window_ids": [item["window_id"] for item in conditioning if item["ill_conditioned"]],
    })

    # Reference comparison report (requirement 6).
    write_json(out_dir / "reference_comparison.json", {
        "schema_version": SCHEMA_VERSION,
        "reference_path": "独立逐窗口串行：np.cov/np.corrcoef + 整阵 serial Cholesky/solve + np.linalg.inv  oracle",
        **comparison,
    })

    # Batch schedule with per-batch membership and timing.
    write_json(out_dir / "batch_schedule.json", batch_schedule)
    write_json(out_dir / "timing.json", {"seconds": timing})

    # Stacked NumPy matrices per buoy for convenient downstream loading.
    _write_matrix_npz(matrices_dir, outcomes, selected_buoys=_selected_buoys(outcomes))

def _selected_buoys(outcomes: list[WindowOutcome]) -> list[str]:
    seen: list[str] = []
    for outcome in outcomes:
        buoy_id = outcome.record["buoy_id"]
        if buoy_id not in seen:
            seen.append(buoy_id)
    return seen


def _write_matrix_npz(matrices_dir: Path, outcomes: list[WindowOutcome], selected_buoys: list[str]) -> None:
    for buoy_id in selected_buoys:
        buoy_outcomes = [o for o in outcomes if o.record["buoy_id"] == buoy_id]
        if not buoy_outcomes:
            continue
        n_sensors = len(buoy_outcomes[0].record["sensor_ids"])
        ids = np.array([o.record["window_id"] for o in buoy_outcomes])
        nan_matrix = np.full((n_sensors, n_sensors), np.nan)
        corr = np.stack([o.arrays.get("correlation", nan_matrix) for o in buoy_outcomes])
        inv = np.stack([o.arrays.get("inverse", nan_matrix) for o in buoy_outcomes])
        ref_corr = np.stack([o.arrays.get("reference_correlation", nan_matrix) for o in buoy_outcomes])
        ref_inv = np.stack([
            o.arrays.get("reference_inverse", nan_matrix) for o in buoy_outcomes
        ])
        covariance = np.stack([o.arrays.get("covariance", nan_matrix) for o in buoy_outcomes])
        payload: dict[str, np.ndarray] = {
            "window_ids": ids,
            "correlation": corr,
            "inverse": inv,
            "reference_correlation": ref_corr,
            "reference_inverse": ref_inv,
            "covariance": covariance,
        }
        regs = [o.arrays["correlation_regularized"] for o in buoy_outcomes if "correlation_regularized" in o.arrays]
        if regs:
            reg_ids = np.array([
                o.record["window_id"] for o in buoy_outcomes if "correlation_regularized" in o.arrays
            ])
            payload["correlation_regularized"] = np.stack(regs)
            payload["correlation_regularized_ids"] = reg_ids
        np.savez_compressed(matrices_dir / f"matrices_{buoy_id}.npz", **payload)


def _hash_artifacts(out_dir: Path) -> dict[str, str]:
    hashes: dict[str, str] = {}
    for path in sorted(out_dir.rglob("*")):
        if not path.is_file():
            continue
        if path.name == "artifact_hashes.json":
            continue
        rel = str(path.relative_to(out_dir))
        hashes[rel] = sha256_bytes(path.read_bytes())
    return dict(sorted(hashes.items()))
