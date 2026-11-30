"""Verification report assembly and human-readable Markdown rendering."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from .constants import SCHEMA_VERSION
from .io import write_json


def _sample_coords(mask: np.ndarray, limit: int = 8) -> list[list[int]]:
    coordinates = np.argwhere(np.asarray(mask, dtype=bool))[:limit]
    return [[int(x), int(y)] for y, x in coordinates]


def add_failure(
    failures: list[dict[str, Any]],
    failure_type: str,
    view_ids: list[str],
    coordinates: list[list[int]],
    value: float,
    threshold: float,
    files: list[str] | None = None,
) -> None:
    failures.append(
        {
            "type": failure_type,
            "view_ids": view_ids,
            "surface_coords": coordinates,
            "value": value,
            "threshold": threshold,
            "files": [] if files is None else files,
        }
    )


def build_verification_report(
    *,
    dataset_id: str,
    seed: int,
    thresholds: dict[str, float],
    parameters: dict[str, Any],
    projection_summary: list[dict[str, Any]],
    coverage: np.ndarray,
    residual_mean: np.ndarray,
    residual_max: np.ndarray,
    surface_specular_mask: np.ndarray,
    view_records: list[dict[str, Any]],
    stain_records: list[dict[str, Any]],
    failures: list[dict[str, Any]],
    run_mode: str = "full",
    incremental: dict[str, Any] | None = None,
) -> dict[str, Any]:
    valid_coverage = coverage > 0
    edge_means = [
        record["marking_edge_mean_px"]
        for record in view_records
        if np.isfinite(record["marking_edge_mean_px"])
    ]
    report = {
        "schema_version": SCHEMA_VERSION,
        "dataset_id": dataset_id,
        "generator_seed": seed,
        "run_mode": run_mode,
        "thresholds": thresholds,
        "parameters": parameters,
        "projection": {
            "views": projection_summary,
            "surface_pixels": int(coverage.size),
            "covered_surface_pixels": int(np.count_nonzero(coverage)),
            "coverage_hole_pixels": int(np.count_nonzero(coverage == 0)),
            "coverage_below_min_pixels": int(
                np.count_nonzero(
                    (coverage > 0) & (coverage < thresholds["min_view_coverage"])
                )
            ),
            "min_coverage": int(np.min(coverage)),
            "max_coverage": int(np.max(coverage)),
            "mean_coverage": float(np.mean(coverage)),
            "mean_reprojection_residual_px": float(
                np.mean(residual_mean[valid_coverage])
                if np.any(valid_coverage)
                else np.nan
            ),
            "p95_reprojection_residual_px": float(
                np.percentile(residual_mean[valid_coverage], 95)
                if np.any(valid_coverage)
                else np.nan
            ),
            "max_reprojection_residual_px": float(
                np.max(residual_max[valid_coverage]) if np.any(valid_coverage) else np.nan
            ),
        },
        "decomposition": {
            "surface_specular_mask_pixels": int(surface_specular_mask.sum()),
            "surface_specular_mask_ratio": float(
                surface_specular_mask.sum() / max(coverage.size, 1)
            ),
        },
        "ssim": {
            "threshold": thresholds["ssim_min"],
            "facility_threshold": thresholds["facility_ssim_min"],
            "values": {
                record["view_id"]: record["ssim"] for record in view_records
            },
            "facility_values": {
                record["view_id"]: record["facility_ssim"]
                for record in view_records
            },
            "below_threshold_view_ids": [
                record["view_id"]
                for record in view_records
                if record["ssim"] < thresholds["ssim_min"]
            ],
            "facility_below_threshold_view_ids": [
                record["view_id"]
                for record in view_records
                if record["facility_ssim"] < thresholds["facility_ssim_min"]
            ],
        },
        "markings": {
            "views": view_records,
            "overall_mean_edge_deviation_px": (
                float(np.mean(edge_means)) if edge_means else 0.0
            ),
        },
        "stains": {
            "regions": stain_records,
            "below_threshold_view_ids": [
                record["view_id"]
                for record in view_records
                if record["stain_residual"] > thresholds["stain_residual_max"]
            ],
            "per_view_residual_max": float(
                max(
                    (record["stain_residual"] for record in view_records),
                    default=0.0,
                )
            ),
        },
        "views": view_records,
        "failures": failures,
        "status": "pass" if not failures else "fail",
    }
    if incremental is not None:
        report["incremental"] = incremental
    return report


def render_markdown(report: dict[str, Any]) -> str:
    projection = report["projection"]
    lines = [
        "# 路面表面恢复核验报告",
        "",
        f"- 数据集：`{report['dataset_id']}`",
        f"- 运行模式：`{report['run_mode']}`",
        f"- 总体状态：**{report['status']}**",
        f"- 表面像素：{projection['surface_pixels']}，覆盖：{projection['covered_surface_pixels']}",
        f"- 平均覆盖次数：{projection['mean_coverage']:.3f}，空洞：{projection['coverage_hole_pixels']}",
        f"- 平均重投影残差：{projection['mean_reprojection_residual_px']:.4f} px",
        "",
        "## 逐视角结果",
        "",
        "| 视角 | 污渍残留 | 反光抑制 | 标线平均偏差(px) | 标线最大偏差(px) | SSIM | 状态 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for view in report["views"]:
        lines.append(
            "| {view_id} | {stain:.4f} | {refl:.4f} | {edge_mean:.4f} | "
            "{edge_max:.4f} | {ssim:.4f} | {status} |".format(
                view_id=view["view_id"],
                stain=view["stain_residual"],
                refl=view["reflection_suppression_ratio"],
                edge_mean=view["marking_edge_mean_px"],
                edge_max=view["marking_edge_max_px"],
                ssim=view["ssim"],
                status="pass" if not view["failed_metrics"] else "fail",
            )
        )
    lines.extend(
        [
            "",
            "## 未达标区域",
            "",
        ]
    )
    if not report["failures"]:
        lines.append("无。")
    else:
        for failure in report["failures"]:
            coords = failure["surface_coords"]
            coord_text = ", ".join(f"({x},{y})" for x, y in coords) or "无坐标"
            lines.append(
                f"- `{failure['type']}`：视角 {', '.join(failure['view_ids'])}；"
                f"值 {failure['value']:.5f}，阈值 {failure['threshold']:.5f}；"
                f"表面坐标 {coord_text}"
            )
    lines.extend(["", "## 阈值", ""])
    for key, value in sorted(report["thresholds"].items()):
        lines.append(f"- `{key}` = {value}")
    lines.append("")
    return "\n".join(lines)


def write_verification_report(
    output_dir: Path, report: dict[str, Any]
) -> None:
    reports = output_dir / "reports"
    write_json(reports / "verification_report.json", report)
    (reports / "verification_report.md").write_text(
        render_markdown(report), encoding="utf-8"
    )
