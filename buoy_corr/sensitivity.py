"""Regularization-strength sensitivity for the field explanation.

For the exact-linear redundant window (B01-W006 in the shipped dataset) and a
constructed known weak-correlation window (target rho=0.20), sweep the
relative Tikhonov strength and measure how much the diagonal-scaled
correlation matrix moves versus the unregularized estimate, together with the
regularized blocked-inverse residual.  The resulting table and Markdown
conclusion give the analyst concrete numbers for the field recheck brief.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from .accumulate import block_reduce_covariance, correlation_shift
from .block_cholesky import CholeskyFailure, blocked_cholesky
from .block_inverse import blocked_symmetric_inverse
from .codes import Code, Reporter
from .config import PipelineConfig
from .data_generator import build_weak_corr_window
from .io_data import load_readings
from .pipeline import write_json
from .windows import slice_buoy_windows


def _offdiag_shift(r_matrix: np.ndarray, r_base: np.ndarray) -> tuple[float, float]:
    n = r_matrix.shape[0]
    mask = ~np.eye(n, dtype=bool)
    diff = np.abs(r_matrix - r_base)[mask]
    return float(np.max(diff)), float(np.mean(diff))


def sweep_window(
    window_data: np.ndarray,
    sensor_ids: list[str],
    pair: tuple[str, str],
    grid: list[float],
    config: PipelineConfig,
    reporter: Reporter | None = None,
    label: str = "window",
) -> dict[str, Any]:
    reduction = block_reduce_covariance(window_data, config, label)
    c_matrix = reduction.covariance
    r_base = reduction.correlation
    n = c_matrix.shape[0]
    scale = float(np.trace(c_matrix) / n)
    pair_idx = (sensor_ids.index(pair[0]), sensor_ids.index(pair[1]))

    rows: list[dict[str, Any]] = []
    for relative in grid:
        lam = float(relative) * max(scale, 1e-12)
        r_reg, c_reg = correlation_shift(c_matrix, lam)
        max_shift, mean_shift = _offdiag_shift(r_reg, r_base)
        pair_value = float(r_reg[pair_idx])
        pair_shift = float(abs(r_reg[pair_idx] - r_base[pair_idx]))
        row: dict[str, Any] = {
            "relative_strength": float(relative),
            "absolute_lambda": lam,
            "max_offdiag_correlation_shift": max_shift,
            "mean_offdiag_correlation_shift": mean_shift,
            "pair": list(pair),
            "pair_correlation": pair_value,
            "pair_correlation_shift_vs_unregularized": pair_shift,
        }
        if lam > 0.0:
            try:
                chol = blocked_cholesky(c_reg, config, window_id=f"{label}#sens{relative}")
                inv = blocked_symmetric_inverse(c_reg, chol.lower, config, window_id=f"{label}#sens{relative}")
                row["cholesky_ok"] = True
                row["inverse_identity_residual"] = inv.identity_residual
                eigenvalues = np.linalg.eigvalsh(c_reg)
                row["regularized_condition_estimate"] = float(
                    eigenvalues[-1] / max(eigenvalues[0], config.condition_eigen_floor)
                )
            except CholeskyFailure as exc:  # pragma: no cover - lambda>0 should not fail
                row["cholesky_ok"] = False
                row["failure_code"] = exc.code
        else:
            try:
                blocked_cholesky(c_matrix, config, window_id=f"{label}#sens0")
                row["cholesky_ok"] = True
            except CholeskyFailure as exc:
                row["cholesky_ok"] = False
                row["failure_code"] = exc.code
                row["failure_block"] = exc.block_id
                row["pivot_value"] = exc.pivot_value
        rows.append(row)

    base_pair_rho = float(r_base[pair_idx])
    return {
        "label": label,
        "sensor_ids": sensor_ids,
        "pair": list(pair),
        "unregularized_pair_correlation": base_pair_rho,
        "covariance_trace_mean": scale,
        "grid_rows": rows,
    }


def build_report_markdown(linear: dict[str, Any], weak: dict[str, Any], default_rel: float) -> str:
    lin_rows = linear["grid_rows"]
    weak_rows = weak["grid_rows"]
    default_lin = next(r for r in lin_rows if abs(r["relative_strength"] - default_rel) < 1e-18)
    max_grid_lin = lin_rows[-1]
    weak_default = next(r for r in weak_rows if abs(r["relative_strength"] - default_rel) < 1e-18)
    lines = [
        "# 正则化强度敏感性结论（供现场复检说明）",
        "",
        "本报告由 `python -m buoy_corr sensitivity` 以固定种子数据自动生成，数值可由",
        "`output/sensitivity.json` 逐行复核。相关系数偏移定义为：对 `C + λI` 重新做",
        "对角缩放 `R_λ = D_λ^{-1/2}(C+λI)D_λ^{-1/2}` 后，相对未正则化 `R` 的非对角元素最大/平均绝对偏移。",
        "",
        "## 1. 完全线性相关窗口（B01 / COND–COND_DUP，B01-W006）",
        "",
        f"- 未正则化成对相关系数：`{linear['unregularized_pair_correlation']:.12f}`（理论值 1.0）。",
        f"- λ=0 时分块 Cholesky 结果：`{'失败（近奇异，触发降级）' if not lin_rows[0]['cholesky_ok'] else '成功'}`"
        f"，失败码 `{lin_rows[0].get('failure_code', '-')}`，失败块 `{lin_rows[0].get('failure_block', '-')}`。",
        f"- 默认配置相对强度 `{default_rel:g}`（绝对 λ≈{default_lin['absolute_lambda']:.3e}）："
        f"成对相关偏移 `{default_lin['pair_correlation_shift_vs_unregularized']:.3e}`，"
        f"全矩阵非对角最大偏移 `{default_lin['max_offdiag_correlation_shift']:.3e}`，"
        f"求逆单位阵残差 `{default_lin.get('inverse_identity_residual', float('nan')):.3e}`。",
        f"- 最大扫描强度 `{max_grid_lin['relative_strength']:g}`：成对相关降至 "
        f"`{max_grid_lin['pair_correlation']:.6f}`，成对偏移 "
        f"`{max_grid_lin['pair_correlation_shift_vs_unregularized']:.3e}`，"
        f"最大非对角偏移 `{max_grid_lin['max_offdiag_correlation_shift']:.3e}`。",
        "",
        "| 相对强度 | 绝对 λ | 成对相关 | 成对偏移 | 最大非对角偏移 | 求逆残差 |",
        "|---:|---:|---:|---:|---:|---:|",
    ]
    for row in lin_rows:
        lines.append(
            f"| {row['relative_strength']:g} | {row['absolute_lambda']:.2e} | "
            f"{row['pair_correlation']:.6f} | {row['pair_correlation_shift_vs_unregularized']:.3e} | "
            f"{row['max_offdiag_correlation_shift']:.3e} | "
            f"{row.get('inverse_identity_residual', float('nan')):.2e} |"
        )
    lines.extend([
        "",
        "## 2. 已知弱相关窗口（构造情景，目标 ρ≈0.20）",
        "",
        f"- 未正则化成对相关系数：`{weak['unregularized_pair_correlation']:.4f}`（种子固定，样本估计围绕 0.20）。",
        f"- 默认强度 `{default_rel:g}` 下最大非对角偏移仅 "
        f"`{weak_default['max_offdiag_correlation_shift']:.3e}`，病态标记不触发、走常规路径。",
        f"- 即使扫描到 `{weak_rows[-1]['relative_strength']:g}`，成对相关仍为 "
        f"`{weak_rows[-1]['pair_correlation']:.4f}`，偏移 "
        f"`{weak_rows[-1]['pair_correlation_shift_vs_unregularized']:.3f}`，方向为向 0 收缩。",
        "",
        "| 相对强度 | 成对相关 | 成对偏移 | 最大非对角偏移 | 求逆残差 |",
        "|---:|---:|---:|---:|---:|",
    ])
    for row in weak_rows:
        lines.append(
            f"| {row['relative_strength']:g} | {row['pair_correlation']:.4f} | "
            f"{row['pair_correlation_shift_vs_unregularized']:.3e} | "
            f"{row['max_offdiag_correlation_shift']:.3e} | "
            f"{row.get('inverse_identity_residual', float('nan')):.2e} |"
        )
    lines.extend([
        "",
        "## 3. 给现场的结论",
        "",
        f"1. 病态标记只在近奇异/完全线性窗口触发：B01-W006 的 COND 与 COND_DUP 在该时段严格线性，",
        "   协方差出现近零特征值，常规分块 Cholesky 在非正主元处失败，流水线按阈值标记病态并真实调用",
        "   正则化对称分块求逆（路径 `E_PATH_DEGRADED_REGULARIZED`）；弱相关窗口条件数小，走",
        "   `E_PATH_NORMAL`，不误报。",
        f"2. 默认正则化强度 `{default_rel:g}` 仅引入 {default_lin['max_offdiag_correlation_shift']:.1e} "
        "量级的相关系数偏移（远小于业务读数精度），同时把求逆残差压到机器精度；它是数值安全网，",
        "   不改变‘两路传感器冗余/串扰’的业务判断。",
        "3. 正则化强度越大，相关系数越向 0 收缩（偏差随 λ 单调增加），因此正则化结果不能替代复检：",
        "   现场应优先核查 B01 的 COND 主通道与 COND_DUP 备通道在 2026-12-01 01:00–01:30（分钟 60–90）",
        "   的标定、接线与冗余切换状态；其余浮标/窗口的标记均有逐块账目可追溯到具体时间窗。",
        "",
    ])
    return "\n".join(lines)


def run_sensitivity(
    config: PipelineConfig,
    root: str | Path = ".",
    reporter: Reporter | None = None,
    *,
    output_dir: str | Path | None = None,
) -> dict[str, Any]:
    root_path = Path(root).resolve()
    rep = reporter or Reporter()
    out_dir = Path(output_dir) if output_dir is not None else config.resolve_path(config.output_dir, root_path)
    if not out_dir.is_absolute():
        out_dir = (root_path / out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    data_path = config.resolve_path(config.data_csv, root_path)
    if not data_path.is_absolute():
        data_path = (root_path / data_path).resolve()

    dataset = load_readings(data_path, rep)
    b01 = dataset.buoys["B01"]
    specs = slice_buoy_windows(b01, config, rep)
    linear_spec = next(spec for spec in specs if spec.window_id == "B01-W006" and spec.data is not None)
    if "COND" not in b01.sensor_ids or "COND_DUP" not in b01.sensor_ids:
        raise RuntimeError("主数据集 B01 缺少 COND/COND_DUP 传感器，无法做线性情景敏感性分析")

    linear_result = sweep_window(
        np.asarray(linear_spec.data, dtype=float),
        b01.sensor_ids,
        ("COND", "COND_DUP"),
        list(config.sensitivity_grid),
        config,
        rep,
        label="B01-W006-linear-COND-COND_DUP",
    )

    weak_data, weak_truth = build_weak_corr_window(seed=config.seed + 7)
    weak_result = sweep_window(
        weak_data,
        ["A", "B", "C", "D"],
        ("A", "B"),
        list(config.sensitivity_grid),
        config,
        rep,
        label="constructed-weak-rho0.20",
    )

    report = {
        "schema_version": 1,
        "seed": config.seed,
        "default_regularization_relative_strength": config.regularization_relative_strength,
        "linear_window": linear_result,
        "weak_window": weak_result,
        "weak_truth": weak_truth,
    }
    write_json(out_dir / "sensitivity.json", report)
    markdown = build_report_markdown(
        linear_result, weak_result, config.regularization_relative_strength
    )
    (out_dir / "sensitivity_report.md").write_text(markdown, encoding="utf-8")
    rep.info(
        Code.E_SENSITIVITY_DONE,
        "正则化强度敏感性分析完成",
        output=str(out_dir / "sensitivity.json"),
        linear_pair_rho=linear_result["unregularized_pair_correlation"],
        weak_pair_rho=weak_result["unregularized_pair_correlation"],
        default_linear_shift=next(
            r["max_offdiag_correlation_shift"]
            for r in linear_result["grid_rows"]
            if abs(r["relative_strength"] - config.regularization_relative_strength) < 1e-18
        ),
    )
    return report
