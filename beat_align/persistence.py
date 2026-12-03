"""JSON 持久化、续跑与一次性流水线编排。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from .config import AlignConfig
from .gradcheck import GradCheckReport, gradient_check
from .initialization import robust_initial_parameters
from .objective import evaluate
from .optimizer import OptimizeResult, run_optimization
from .report import aligned_timeline, tolerance_report, truth_comparison
from .sample import Sample, embedded_truth_table, generate_sample


def to_jsonable(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {str(k): to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [to_jsonable(v) for v in obj]
    if isinstance(obj, np.ndarray):
        return obj.tolist()
    if isinstance(obj, (np.floating, np.integer)):
        return obj.item()
    if isinstance(obj, (float, int, str, bool)) or obj is None:
        return obj
    raise TypeError(f"不可 JSON 序列化的类型: {type(obj)}")


def write_json(path: str | Path, payload: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(to_jsonable(payload), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def read_json(path: str | Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def sample_payload(sample: Sample) -> dict:
    return {
        "segments": [spec.__dict__.copy() for spec in sample.segments],
        "beats": [
            {"time": float(t), "intensity": float(i)}
            for t, i in sample.beats
        ],
        "keyframes": sample.keyframes,
        "frames": [
            {
                "segment_id": int(row[0]),
                "frame_idx": int(row[1]),
                "template_time": float(row[2]),
                "observed_time": float(row[3]),
            }
            for row in sample.frames
        ],
        "embedded_truth": embedded_truth_table(sample),
        "beat_generation": sample.beat_generation,
    }


def _result_payload(
    result: OptimizeResult,
    sample: Sample,
    config: AlignConfig,
    grad_report: GradCheckReport,
    init_diag: dict | None = None,
) -> dict:
    quality = tolerance_report(sample, result, config)
    curve = result.convergence_curve()
    final_eval = result.final_eval
    graph_summary = (
        final_eval.tape.graph_summary()
        if final_eval is not None and final_eval.tape is not None
        else []
    )
    head = 20
    tail = 20
    curve_head = {
        key: values[:head] for key, values in curve.items()
    }
    curve_tail = {
        key: values[-tail:] for key, values in curve.items()
    }
    return {
        "config": config.to_dict(),
        "initialization": init_diag or {},
        "sample_summary": {
            "n_segments": len(sample.segments),
            "n_beats": int(sample.beats.shape[0]),
            "n_keyframes": len(sample.keyframes),
            "n_unique_frames": sample.n_frames_total,
            "beat_generation": sample.beat_generation,
        },
        "gradient_check": grad_report.to_dict(),
        "autodiff": {
            "subgradient_rule": config.subgradient_rule,
            "tie_break": config.tie_break,
            "nearest_metric": config.nearest_metric,
            "zero_intensity_excluded": config.zero_intensity_excluded,
            "graph_nodes": graph_summary,
            "final_tied_at_boundary": bool(
                final_eval.tied_at_boundary
            ),
        },
        "optimization": {
            "iterations": result.iterations,
            "stop_reason": result.stop_reason,
            "converged": result.converged,
            "final_total_loss": result.final_eval.loss,
            "final_grad_norm_shift": float(
                np.linalg.norm(result.final_eval.grad_shift)
            ),
            "final_grad_norm_scale": float(
                np.linalg.norm(result.final_eval.grad_scale)
            ),
            "convergence_curve_head": curve_head,
            "convergence_curve_tail": curve_tail,
            "convergence_curve_length": result.iterations,
            "final_parameters": {
                "shift": result.shift.tolist(),
                "scale": result.scale.tolist(),
            },
        },
        "truth_comparison": truth_comparison(sample, result),
        "quality_report": quality,
        "aligned_timeline": aligned_timeline(sample, result),
    }


def run_full_pipeline(
    config: AlignConfig,
    output_path: str | Path,
    sample_path: str | Path | None = None,
    curve_path: str | Path | None = None,
) -> dict:
    """一次性完整运行：样本 -> 梯度核对 -> 优化 -> 报告 -> 持久化。"""
    sample = generate_sample(config)
    if sample_path is not None:
        write_json(sample_path, sample_payload(sample))

    shift0, scale0, init_diag = robust_initial_parameters(sample, config)
    grad_report = gradient_check(sample, shift0, scale0, config)

    if grad_report.status == "E_GRAD":
        result = run_optimization(sample, config, shift0, scale0)
        payload = _result_payload(
            result, sample, config, grad_report, init_diag
        )
        payload["status"] = "E_GRAD"
        write_json(output_path, payload)
        return payload

    result = run_optimization(sample, config, shift0, scale0)
    payload = _result_payload(
        result, sample, config, grad_report, init_diag
    )
    payload["status"] = (
        "OK"
        if payload["quality_report"]["all_segments_within_tolerance"]
        else "OK_WITH_TOLERANCE_FLAGS"
    )
    write_json(output_path, payload)
    if curve_path is not None:
        write_json(curve_path, result.convergence_curve())
    return payload


def resume_pipeline(
    checkpoint_path: str | Path,
    output_path: str | Path | None = None,
    extra_iterations: int | None = None,
) -> dict:
    """读取上次保存的配置与最终参数继续迭代。"""
    saved = read_json(checkpoint_path)
    config = AlignConfig.from_dict(saved["config"])
    sample = generate_sample(config)

    params = saved["optimization"]["final_parameters"]
    shift = np.asarray(params["shift"], dtype=np.float64)
    scale = np.asarray(params["scale"], dtype=np.float64)
    start_iteration = int(saved["optimization"]["iterations"])

    # 续跑前仍独立重做一次梯度核对，保证结论可重复
    grad_report = gradient_check(sample, shift, scale, config)

    result = run_optimization(
        sample,
        config,
        shift,
        scale,
        start_iteration=start_iteration,
        max_iter=extra_iterations,
    )
    payload = _result_payload(result, sample, config, grad_report)
    payload["status"] = (
        "OK"
        if payload["quality_report"]["all_segments_within_tolerance"]
        else "OK_WITH_TOLERANCE_FLAGS"
    )
    payload["resume"] = {
        "source_checkpoint": str(checkpoint_path),
        "start_iteration": start_iteration,
        "extra_iterations": result.iterations,
        "resume_tol": config.resume_tol,
    }
    write_json(output_path or checkpoint_path, payload)
    return payload


def compare_runs(
    full_payload: dict, resumed_payload: dict, config: AlignConfig
) -> dict:
    """核对续跑结果与一次性完整运行在声明容差内一致。"""
    full_params = full_payload["optimization"]["final_parameters"]
    resume_params = resumed_payload["optimization"]["final_parameters"]
    shift_diff = float(
        np.max(
            np.abs(
                np.asarray(full_params["shift"])
                - np.asarray(resume_params["shift"])
            )
        )
    )
    scale_diff = float(
        np.max(
            np.abs(
                np.asarray(full_params["scale"])
                - np.asarray(resume_params["scale"])
            )
        )
    )
    loss_diff = abs(
        full_payload["optimization"]["final_total_loss"]
        - resumed_payload["optimization"]["final_total_loss"]
    )
    consistent = bool(
        max(shift_diff, scale_diff, loss_diff) <= config.resume_tol
    )
    return {
        "resume_tol": config.resume_tol,
        "max_shift_diff": shift_diff,
        "max_scale_diff": scale_diff,
        "max_loss_diff": loss_diff,
        "consistent": consistent,
    }
