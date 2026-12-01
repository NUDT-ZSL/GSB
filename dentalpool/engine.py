"""End-to-end pipeline orchestration for one workbench run."""

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, Optional

import numpy as np

from .attribution import build_attribution_report
from .config import PoolConfig, load_config, config_from_overrides
from .conservation import check_conservation
from .errors import GradientConservationError, MeshValidationError
from .gradients import allocate_pool_gradients
from .meshio import MeshData, default_config_path, load_dataset
from .pooling import avg_pool, max_pool
from .upsample import bilinear_upsample, bilinear_upsample_backward
from .windows import build_weight_plan, build_windows


def make_upstream_gradient(n_vertices: int, d_dim: int, seed: int) -> np.ndarray:
    """Deterministic synthetic upstream gradient for the conservation drill."""
    rng = np.random.default_rng(seed)
    return rng.standard_normal((n_vertices, d_dim)).astype(np.float64)


def new_run_id(config: PoolConfig) -> str:
    stamp = datetime.now().astimezone().strftime("%Y%m%d_%H%M%S")
    digest = hashlib.sha1(
        json.dumps(config.summary(), sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()[:6]
    return f"run_{stamp}_{digest}"


@dataclass
class RunResult:
    record: Dict[str, Any]
    arrays: Dict[str, Any] = field(default_factory=dict)
    config: Optional[PoolConfig] = None
    mesh: Optional[MeshData] = None


def run_pipeline(
    mesh: MeshData,
    config: PoolConfig,
    upstream_grad: Optional[np.ndarray] = None,
) -> RunResult:
    """Execute all eight business steps and assemble the JSON-safe record."""
    config = config.normalized()
    n_vertices = mesh.n_vertices
    d_dim = mesh.feature_dim

    if config.feature_dim is not None and config.feature_dim != d_dim:
        raise MeshValidationError(
            f"配置要求特征维度 {config.feature_dim}，但网格特征实际为 {d_dim} 列"
            f"（首个不符列位置：第 {max(config.feature_dim, d_dim) + 1} 列附近）",
            {
                "kind": "feature_dim_mismatch",
                "actual_dim": d_dim,
                "expected_dim": config.feature_dim,
            },
        )

    blocks = build_windows(n_vertices, config.window_size, config.stride)
    plan = build_weight_plan(blocks, n_vertices, config)

    max_result = max_pool(mesh.features, blocks) if "max" in config.pool_types else None
    avg_result = avg_pool(mesh.features, blocks) if "avg" in config.pool_types else None

    attribution = build_attribution_report(
        mesh.vertices, blocks, max_result, avg_result, config
    )

    if upstream_grad is None:
        upstream_grad = make_upstream_gradient(
            n_vertices, d_dim, config.upstream_seed
        )
    upstream_grad = np.asarray(upstream_grad, dtype=np.float64)
    if upstream_grad.shape != (n_vertices, d_dim):
        raise ValueError(
            f"上游梯度形状 {upstream_grad.shape} 与顶点特征 {(n_vertices, d_dim)} 不符"
        )

    upsampled: Dict[str, np.ndarray] = {}
    grad_pooled: Dict[str, np.ndarray] = {}
    gradient_results: Dict[str, Any] = {}
    conservation_reports: Dict[str, Dict[str, Any]] = {}
    violations_all = []

    for pt in config.pool_types:
        pooled = max_result.values if pt == "max" else avg_result.values
        pooled_out = bilinear_upsample(pooled, plan)
        g_p = bilinear_upsample_backward(
            upstream_grad, plan, n_windows=len(blocks)
        )
        grad_result = allocate_pool_gradients(
            g_p,
            pt,
            max_result if pt == "max" else avg_result,
            blocks,
            n_vertices,
            fault_mode=config.fault_mode,
        )
        report = check_conservation(
            g_p, grad_result, config.tolerance, upstream_grad=upstream_grad
        )
        upsampled[pt] = pooled_out
        grad_pooled[pt] = g_p
        gradient_results[pt] = grad_result
        conservation_reports[pt] = report
        violations_all.extend(report["violations"])

    if violations_all:
        combined = {
            "status": "E_GRAD",
            "code": "E_GRAD",
            "tolerance": config.tolerance,
            "pool_checks": conservation_reports,
            "violations": violations_all,
            "max_abs_residual": max(
                (v.get("abs_residual", 0.0) for v in violations_all), default=0.0
            ),
        }
        raise GradientConservationError(combined)

    weight_plan_dict = plan.to_dict()
    weight_plan_dict["coordinate_mode"] = config.coordinate_mode

    record: Dict[str, Any] = {
        "schema": "dental-pool-run/v1",
        "run_id": new_run_id(config),
        "timestamp": datetime.now().astimezone().isoformat(timespec="seconds"),
        "status": "E_OK",
        "code": "E_OK",
        "input": mesh.summary(),
        "config_summary": config.summary(),
        "windows": [block.to_dict() for block in blocks],
        "window_count": len(blocks),
        "pooling": {
            "max": max_result.to_dict() if max_result is not None else None,
            "avg": avg_result.to_dict() if avg_result is not None else None,
        },
        "upsample": {
            "method": "bilinear_window_kernel",
            "output_shape": [n_vertices, d_dim],
            "weight_plan": weight_plan_dict,
            "features_by_pool": {
                pt: np.round(upsampled[pt], 12).tolist() for pt in upsampled
            },
        },
        "attribution": attribution,
        "gradients": {pt: gradient_results[pt].to_dict() for pt in gradient_results},
        "conservation": conservation_reports,
        "checks_summary": {
            "mesh": "E_OK",
            "pooling": "E_OK",
            "attribution": "E_OK",
            "upsample": "E_OK",
            "gradient_conservation": "E_OK",
            "pool_types": list(config.pool_types),
            "overlap_vertices": attribution["overlap_vertex_count"],
            "diff_entries": len(attribution["diff_list"]),
            "tolerance": config.tolerance,
        },
    }

    arrays = {
        "blocks": blocks,
        "plan": plan,
        "upstream_grad": upstream_grad,
        "max_result": max_result,
        "avg_result": avg_result,
        "upsampled": upsampled,
        "grad_pooled": grad_pooled,
        "gradient_results": gradient_results,
        "conservation": conservation_reports,
    }
    return RunResult(record=record, arrays=arrays, config=config, mesh=mesh)


def run_from_manifest(
    manifest_path: str,
    config_overrides: Optional[Dict[str, Any]] = None,
    config_path: Optional[str] = None,
) -> RunResult:
    """Load manifest + mesh + config and run the pipeline."""
    mesh, manifest, manifest_dir = load_dataset(manifest_path)
    if config_path is None:
        config_path = default_config_path(manifest, manifest_dir)
    if config_path and not os_path_is_abs(config_path):
        config_path = _join(manifest_dir, config_path)
    if config_path:
        config = load_config(config_path)
    else:
        config = PoolConfig()
    if config_overrides:
        config = config_from_overrides(config, config_overrides)
    return run_pipeline(mesh, config)


def os_path_is_abs(path: str) -> bool:
    import os

    return os.path.isabs(path)


def _join(base: str, rel: str) -> str:
    import os

    return os.path.normpath(os.path.join(base, rel))


def run_record_to_json(record: Dict[str, Any]) -> str:
    return json.dumps(record, ensure_ascii=False, indent=2, sort_keys=False)
