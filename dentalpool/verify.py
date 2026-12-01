"""Acceptance self-checks: independent reference cross-check + fault drills.

Run with ``python -m dentalpool.cli verify`` or the demo ``selftest`` command.
Every check is also exercised by the ``tests/`` unittest suite.
"""

import json
import os
from typing import Any, Dict, List

import numpy as np

from .config import (
    COORD_START_GRID,
    COORD_WINDOW_CENTER,
    PoolConfig,
)
from .engine import make_upstream_gradient, run_pipeline
from .errors import GradientConservationError, WorkbenchError
from .meshio import load_mesh
from .reference import reference_pipeline
from .windows import bilinear_window_weights

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(REPO_ROOT, "data")
MANIFEST = os.path.join(DATA_DIR, "inputs_manifest.json")
SYNTHETIC_NPZ = os.path.join(DATA_DIR, "synthetic", "overlap_windows.npz")
SYNTHETIC_CONFIG = os.path.join(DATA_DIR, "config", "overlap_config.json")


class CheckBook:
    def __init__(self):
        self.checks: List[Dict[str, Any]] = []

    def record(self, name: str, ok: bool, detail: str = "") -> bool:
        self.checks.append({"name": name, "ok": bool(ok), "detail": detail})
        return bool(ok)

    @property
    def ok(self) -> bool:
        return all(c["ok"] for c in self.checks)


def _crosscheck(mesh, config: PoolConfig, book: CheckBook, label: str) -> None:
    result = run_pipeline(mesh, config)
    arrays = result.arrays
    g_u = arrays["upstream_grad"]
    ref = reference_pipeline(
        mesh.features,
        config.window_size,
        config.stride,
        pool_types=config.pool_types,
        coordinate_mode=config.coordinate_mode,
        clamp_edges=config.clamp_edges,
        upstream_grad=g_u,
        priority=config.pool_type_priority,
    )

    if "max" in config.pool_types:
        max_res = arrays["max_result"]
        book.record(
            f"[{label}] max 池化值与独立参考一致",
            np.allclose(max_res.values, ref["max_values"], atol=1e-12),
            f"max|diff|={np.max(np.abs(max_res.values - ref['max_values'])):.2e}",
        )
        book.record(
            f"[{label}] max 响应顶点（含最小编号平局）一致",
            np.array_equal(max_res.response_index, ref["max_response"]),
            f"response shape={max_res.response_index.shape}",
        )
        book.record(
            f"[{label}] max 上采样特征一致",
            np.allclose(arrays["upsampled"]["max"], ref["upsample"]["max"], atol=1e-12),
        )
        g_f_core = arrays["gradient_results"]["max"].grad_vertices
        g_f_ref = ref["grad_vertices"]["max"]
        book.record(
            f"[{label}] max 梯度分配一致",
            np.allclose(g_f_core, g_f_ref, atol=1e-10),
            f"max|diff|={np.max(np.abs(g_f_core - g_f_ref)):.2e}",
        )

    if "avg" in config.pool_types:
        avg_res = arrays["avg_result"]
        book.record(
            f"[{label}] avg 池化值与独立参考一致",
            np.allclose(avg_res.values, ref["avg_values"], atol=1e-12),
        )
        weights_ok = all(
            np.allclose(w, np.asarray(ref["avg_weights"][k]), atol=1e-14)
            for k, w in enumerate(avg_res.weights)
        )
        book.record(f"[{label}] avg 贡献权重（尾块真实计数）一致", weights_ok)
        book.record(
            f"[{label}] avg 上采样特征一致",
            np.allclose(arrays["upsampled"]["avg"], ref["upsample"]["avg"], atol=1e-12),
        )
        g_f_core = arrays["gradient_results"]["avg"].grad_vertices
        g_f_ref = ref["grad_vertices"]["avg"]
        book.record(
            f"[{label}] avg 梯度分配一致",
            np.allclose(g_f_core, g_f_ref, atol=1e-10),
            f"max|diff|={np.max(np.abs(g_f_core - g_f_ref)):.2e}",
        )

    # Attribution cross-check (window ownership per vertex).
    attr = result.record["attribution"]
    core_owner = {vr["vertex"]: vr["attributed_window"] for vr in attr["vertex_reports"]}
    ref_owner = {v: (w if w >= 0 else None) for v, w in ref["attribution"]["attributed_window"].items()}
    owner_ok = all(core_owner[v] == ref_owner[v] for v in core_owner)
    book.record(f"[{label}] 边界归属窗口逐顶点一致", owner_ok,
                f"重叠顶点 {attr['overlap_vertex_indices']}")
    book.record(
        f"[{label}] 覆盖计数与重叠清单一致",
        attr["overlap_vertex_indices"] == ref["attribution"]["overlap_vertices"]
        and attr["uncovered_vertex_indices"] == ref["attribution"]["uncovered"],
    )

    # Conservation must pass on the correct implementation.
    for pt, rep in arrays["conservation"].items():
        book.record(
            f"[{label}] {pt} 梯度守恒通过",
            rep["status"] == "E_OK",
            f"total_residual={rep['total_residual']:+.3e}",
        )


def _load_synthetic():
    bundle = np.load(SYNTHETIC_NPZ, allow_pickle=False)
    mesh = load_mesh(SYNTHETIC_NPZ)
    with open(SYNTHETIC_CONFIG, "r", encoding="utf-8") as handle:
        raw_config = json.load(handle)
    config = PoolConfig(**{k: v for k, v in raw_config.items()
                           if k in PoolConfig.__dataclass_fields__})
    return mesh, config, bundle


def run_acceptance() -> Dict[str, Any]:
    book = CheckBook()

    # 1) Main anonymous dental crown sample with the shipped default config.
    from .meshio import load_dataset, default_config_path
    from .config import load_config

    mesh, manifest, manifest_dir = load_dataset(MANIFEST)
    cfg_path = default_config_path(manifest, manifest_dir)
    default_config = load_config(cfg_path) if cfg_path else PoolConfig()
    _crosscheck(mesh, default_config, book, "牙模样本/默认配置")

    # 2) Randomized / edge parameter sets on the same geometry.
    param_sets = [
        dict(window_size=6, stride=4, coordinate_mode=COORD_START_GRID),
        dict(window_size=10, stride=3, coordinate_mode=COORD_WINDOW_CENTER),
        dict(window_size=5, stride=7, coordinate_mode=COORD_START_GRID),  # gaps
        dict(window_size=3, stride=2, coordinate_mode=COORD_WINDOW_CENTER),  # heavy overlap
        dict(window_size=8, stride=4, pool_types=["max"]),
        dict(window_size=8, stride=4, pool_types=["avg"]),
    ]
    for i, overrides in enumerate(param_sets):
        base = default_config.summary()
        base.pop("fault_mode", None)
        merged = {**default_config.__dict__, **overrides}
        cfg = PoolConfig(**{k: v for k, v in merged.items()
                             if k in PoolConfig.__dataclass_fields__})
        _crosscheck(mesh, cfg, book, f"参数组合{i + 1}")

    # 3) Synthetic overlapping windows: clamp behaviour.
    syn_mesh, syn_cfg, _bundle = _load_synthetic()
    syn_result = run_pipeline(syn_mesh, syn_cfg)
    plan = syn_result.arrays["plan"]
    clamped = list(plan.clamped_vertices)
    book.record(
        "人造重叠用例: 右外沿顶点被夹取 (v10, t=10/3>K-1=3)",
        10 in clamped, f"clamped={clamped}",
    )
    u_max = syn_result.arrays["upsampled"]["max"]
    p_max = syn_result.arrays["max_result"].values
    book.record(
        "人造重叠用例: 夹取顶点上采样值等于外沿窗口池化值",
        np.allclose(u_max[10], p_max[3], atol=1e-12),
        f"U[10]={u_max[10]} P[W3]={p_max[3]}",
    )
    # Direct low-edge clamp unit check on the weight kernel.
    q = np.array([-0.5, 0.0, 1.2, 3.0, 3.7])
    nodes = np.array([0.0, 1.0, 2.0, 3.0])
    wplan = bilinear_window_weights(q, nodes, clamp_edges=True)
    low_clamp_ok = int(wplan.idx_low[0]) == 0 and int(wplan.idx_high[0]) == 1 \
        and abs(float(wplan.weight_low[0]) - 1.0) < 1e-15
    high_clamp_ok = int(wplan.idx_low[4]) == 2 and int(wplan.idx_high[4]) == 3 \
        and abs(float(wplan.weight_high[4]) - 1.0) < 1e-15
    book.record("权重核: 左右外沿坐标均按边界夹取为端节点权重 1",
                low_clamp_ok and high_clamp_ok)

    # 4) Synthetic overlap: correct run conserves; fault injection -> E_GRAD
    #    with the tail window, pool type and measured residual.
    fault_cfg = PoolConfig(**{**syn_cfg.__dict__, "fault_mode": "avg_zero_pad"})
    try:
        run_pipeline(syn_mesh, fault_cfg)
        book.record("故障注入 avg_zero_pad 必须触发 E_GRAD", False, "未抛出")
    except GradientConservationError as exc:
        report = exc.details["conservation"]
        violations = report["violations"]
        tail = [v for v in violations if v.get("window_id") == 3
                and v.get("pool_type") == "avg"
                and v.get("kind") == "pool_allocation_sum"]
        measured = tail[0]["residual"] if tail else None
        book.record(
            "人造重叠用例: 尾块零填充故障返回 E_GRAD 且列出 W3/avg/残差",
            exc.code == "E_GRAD" and bool(tail) and abs(measured) > 0.1,
            f"code={exc.code} violations={len(violations)} "
            f"W3 residual={measured:+.6e}" if measured is not None else
            f"code={exc.code} violations={[ (v.get('window_id'),v.get('pool_type')) for v in violations]}",
        )

    overwrite_cfg = PoolConfig(**{**syn_cfg.__dict__,
                                  "fault_mode": "overwrite_overlap"})
    try:
        run_pipeline(syn_mesh, overwrite_cfg)
        book.record("覆盖写回故障必须触发 E_GRAD", False, "未抛出")
    except GradientConservationError as exc:
        report = exc.details["conservation"]
        kinds = {(v.get("kind"), v.get("vertex")) for v in report["violations"]}
        overlap_hits = {3, 6, 9}
        hit = any(v.get("kind") == "overlap_accumulation"
                  and v.get("vertex") in overlap_hits
                  for v in report["violations"])
        book.record(
            "人造重叠用例: 重叠区覆盖写回触发 E_GRAD 并定位重叠顶点",
            exc.code == "E_GRAD" and hit,
            f"violation kinds={sorted(kinds, key=str)}",
        )

    # 5) E_MESH malformed fixtures catalog.
    malformed_catalog = os.path.join(DATA_DIR, "malformed", "cases.json")
    if os.path.isfile(malformed_catalog):
        with open(malformed_catalog, "r", encoding="utf-8") as handle:
            cases = json.load(handle)
        for case in cases.get("cases", []):
            try:
                _run_malformed_case(case)
                book.record(f"E_MESH 用例 {case['id']}", False, "未抛出错误")
            except WorkbenchError as exc:
                expected_code = case.get("expect_code", "E_MESH")
                needles = case.get("expect_contains", [])
                haystack = exc.message + json.dumps(exc.details, ensure_ascii=False)
                ok = exc.code == expected_code and all(n in haystack for n in needles)
                book.record(
                    f"E_MESH 用例 {case['id']} -> {exc.code}",
                    ok,
                    f"message={exc.message[:160]}",
                )

    return {"ok": book.ok, "checks": book.checks}


def _run_malformed_case(case: Dict[str, Any]) -> None:
    base = DATA_DIR
    mesh_path = os.path.join(base, case["mesh_file"])
    features = case.get("features_file")
    features_path = os.path.join(base, features) if features else None
    expected_dim = case.get("feature_dim")
    mesh = load_mesh(mesh_path, features_path=features_path,
                    expected_feature_dim=expected_dim)
    if case.get("run_pipeline"):
        cfg = PoolConfig(window_size=case.get("window_size", 8),
                         stride=case.get("stride", 4),
                         feature_dim=expected_dim)
        run_pipeline(mesh, cfg)


def render_acceptance(report: Dict[str, Any]) -> str:
    lines = ["===== 验收自检（独立参考 + 人造重叠 + 边界夹取 + E_MESH） ====="]
    for check in report["checks"]:
        mark = "PASS" if check["ok"] else "FAIL"
        line = f"[{mark}] {check['name']}"
        if check["detail"] and not check["ok"]:
            line += f"  -- {check['detail']}"
        elif check["detail"]:
            line += f"  ({check['detail']})"
        lines.append(line)
    lines.append("")
    lines.append("总体结果: " + ("全部通过 ✅" if report["ok"] else "存在失败 ❌"))
    return "\n".join(lines)
