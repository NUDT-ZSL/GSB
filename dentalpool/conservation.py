"""Gradient conservation checking and E_GRAD reporting.

Two layers are checked for every enabled pool type:

* interpolation layer: ``sum(gU) == sum(gP)`` (weights per vertex sum to 1);
* pooling layer: the gradient at the pooled outputs ``gP`` must equal the
  gradient scattered to input vertices ``gF``, both globally and per window
  via the allocation ledger.

Any residual beyond the declared tolerance produces a report with explicit
deviant window ids, pool type and measured residual; the engine turns it into
``E_GRAD``.
"""

from typing import Any, Dict, List

import numpy as np

from .errors import GradientConservationError
from .gradients import GradientResult, reconstruct_vertex_gradients
from .upsample import upsample_conservation


def _within(residual: float, tolerance: float, reference: float = 0.0) -> bool:
    scale = max(1.0, abs(float(reference)))
    return abs(residual) <= tolerance * scale + tolerance * 1e-12


def check_conservation(
    grad_pooled: np.ndarray,
    gradient: GradientResult,
    tolerance: float,
    upstream_grad: np.ndarray = None,
) -> Dict[str, Any]:
    """Run all conservation checks; always returns a JSON-safe report."""
    g_p = np.asarray(grad_pooled, dtype=np.float64)
    g_f = np.asarray(gradient.grad_vertices, dtype=np.float64)
    n_vertices, d_dim = g_f.shape
    pool_type = gradient.pool_type

    rebuilt = reconstruct_vertex_gradients(
        gradient.sources, n_vertices, d_dim
    )

    window_checks: List[Dict[str, Any]] = []
    violations: List[Dict[str, Any]] = []
    max_abs_window_residual = 0.0

    vertex_to_windows: Dict[int, List[int]] = {}
    for record in gradient.sources:
        k = int(record["window_id"])
        for allocation in record["allocations"]:
            vertex_to_windows.setdefault(int(allocation["vertex"]), []).append(k)

    for k, record in enumerate(gradient.sources):
        expected_sum = float(g_p[k].sum())
        allocated_sum = float(gradient.ledger_window_sums[k])
        residual = expected_sum - allocated_sum
        max_abs_window_residual = max(max_abs_window_residual, abs(residual))
        ok = _within(residual, tolerance, expected_sum)
        window_checks.append(
            {
                "window_id": k,
                "pool_type": pool_type,
                "coverage_range": record.get("coverage_range"),
                "pool_grad_sum": expected_sum,
                "allocated_grad_sum": allocated_sum,
                "residual": residual,
                "ok": ok,
            }
        )
        if not ok:
            violations.append(
                {
                    "kind": "pool_allocation_sum",
                    "window_id": k,
                    "pool_type": pool_type,
                    "expected_sum": expected_sum,
                    "actual_sum": allocated_sum,
                    "residual": residual,
                    "abs_residual": abs(residual),
                    "tolerance": tolerance,
                    "detail": (
                        f"W{k} ({pool_type}) 窗口梯度和 {expected_sum:.10g} 与"
                        f"分配台账和 {allocated_sum:.10g} 不一致，残差 "
                        f"{residual:+.6e} 超过容差 {tolerance:g}"
                    ),
                }
            )

    # Scatter / accumulation cross-check: actual vertex gradient array versus
    # the correct scatter-add rebuilt from the per-window ledger.
    vertex_checks: List[Dict[str, Any]] = []
    scatter_mismatch_vertices: List[Dict[str, Any]] = []
    for v in range(n_vertices):
        actual_sum = float(g_f[v].sum())
        ledger_sum = float(rebuilt[v].sum())
        residual = ledger_sum - actual_sum
        row_ok = _within(residual, tolerance, ledger_sum)
        vertex_checks.append(
            {
                "vertex": v,
                "input_grad_sum": actual_sum,
                "ledger_grad_sum": ledger_sum,
                "residual": residual,
                "max_abs_column_diff": float(np.max(np.abs(g_f[v] - rebuilt[v]))),
                "ok": row_ok,
                "source_windows": sorted(set(vertex_to_windows.get(v, []))),
            }
        )
        if not row_ok:
            mismatch = {
                "vertex": v,
                "residual": residual,
                "abs_residual": abs(residual),
                "related_windows": sorted(set(vertex_to_windows.get(v, []))),
            }
            scatter_mismatch_vertices.append(mismatch)

    for mismatch in scatter_mismatch_vertices:
        for k in mismatch["related_windows"]:
            violations.append(
                {
                    "kind": "overlap_accumulation",
                    "window_id": k,
                    "pool_type": pool_type,
                    "vertex": mismatch["vertex"],
                    "residual": mismatch["residual"],
                    "abs_residual": mismatch["abs_residual"],
                    "tolerance": tolerance,
                    "detail": (
                        f"顶点 v{mismatch['vertex']} 在窗口 "
                        f"{mismatch['related_windows']} 的重叠梯度未按累加保留"
                        f"（疑似覆盖写回），丢失/多出质量 "
                        f"{mismatch['residual']:+.6e}"
                    ),
                }
            )

    total_pool_sum = float(g_p.sum())
    total_vertex_sum = float(g_f.sum())
    total_residual = total_pool_sum - total_vertex_sum
    global_ok = _within(total_residual, tolerance, total_pool_sum)

    upsample_layer = None
    if upstream_grad is not None:
        up_ok, up_residual = upsample_conservation(upstream_grad, g_p, tolerance)
        upsample_layer = {
            "upstream_grad_sum": float(np.asarray(upstream_grad).sum()),
            "pool_grad_sum": total_pool_sum,
            "residual": up_residual,
            "ok": up_ok,
        }
        if not up_ok:
            violations.append(
                {
                    "kind": "upsample_layer_sum",
                    "window_id": None,
                    "pool_type": pool_type,
                    "residual": up_residual,
                    "abs_residual": abs(up_residual),
                    "tolerance": tolerance,
                    "detail": f"双线性上采样层梯度守恒残差 {up_residual:+.6e}",
                }
            )

    # De-duplicate identical scatter violations (same window/vertex/kind).
    seen = set()
    deduped: List[Dict[str, Any]] = []
    for violation in violations:
        sig = (
            violation["kind"], violation["window_id"], violation.get("vertex"),
            violation["pool_type"], round(violation["residual"], 12),
        )
        if sig in seen:
            continue
        seen.add(sig)
        deduped.append(violation)

    status = "E_OK" if not deduped and global_ok else "E_GRAD"
    report = {
        "status": status,
        "code": "E_OK" if status == "E_OK" else "E_GRAD",
        "pool_type": pool_type,
        "tolerance": tolerance,
        "fault_mode": gradient.fault_mode,
        "total_pool_grad_sum": total_pool_sum,
        "total_vertex_grad_sum": total_vertex_sum,
        "total_residual": total_residual,
        "global_ok": global_ok,
        "max_abs_window_residual": max_abs_window_residual,
        "n_window_checks": len(window_checks),
        "n_vertex_checks": len(vertex_checks),
        "n_vertex_residuals": len(scatter_mismatch_vertices),
        "window_checks": window_checks,
        "vertex_checks": vertex_checks,
        "violations": deduped,
        "upsample_layer": upsample_layer,
    }
    return report


def assert_conservation(report: Dict[str, Any]) -> None:
    if report["status"] != "E_OK":
        raise GradientConservationError(report)
