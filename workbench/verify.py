from __future__ import annotations

from pathlib import Path
from typing import Any

from .io_utils import save_json, sha256_file


def _window_checks(geometry: dict[str, Any]) -> dict[str, Any]:
    active = []
    for segment in geometry.get("segments", []):
        active.extend(segment.get("frames", []))
    deviations = [float(item["position_deviation_px"]) for item in active]
    return {
        "window_frame_count": len(active),
        "max_position_deviation_px": max(deviations) if deviations else 0.0,
        "mean_position_deviation_px": (
            sum(deviations) / len(deviations) if deviations else 0.0
        ),
        "clamped_frame_count": sum(
            1 for item in active if item.get("clamped_x") or item.get("clamped_y")
        ),
        "all_windows_within_frame": all(bool(item.get("within_frame")) for item in active),
        "segments": [
            {
                "segment_id": int(segment["segment_id"]),
                "window_active_frame_count": int(segment["window_active_frame_count"]),
                "max_position_deviation_px": float(
                    segment["max_position_deviation_px"]
                ),
                "mean_position_deviation_px": float(
                    segment["mean_position_deviation_px"]
                ),
            }
            for segment in geometry.get("segments", [])
        ],
    }


def _validation_checks(report: dict[str, Any]) -> dict[str, Any]:
    checks = report["subtitle_checks"]
    return {
        "ok": bool(report["ok"]),
        "error_count": int(report["error_count"]),
        "warning_count": int(report["warning_count"]),
        "subtitle_count": len(checks),
        "subtitle_relation_ok_count": sum(1 for item in checks if item["relation_ok"]),
        "subtitle_relations_all_ok": all(item["relation_ok"] for item in checks)
        if checks
        else True,
        "segment_overlap_count": len(report["segment_overlap_issues"]),
        "issue_codes": [item["code"] for item in report["issues"]],
    }


def build_verification_report(
    *,
    output_root: str | Path,
    sample_dir: str | Path,
    keying_report: dict[str, Any],
    validations: dict[str, dict[str, Any]],
    conflicts: dict[str, dict[str, Any]],
    geometries: dict[str, dict[str, Any]],
    comparisons: dict[str, dict[str, Any]],
    versions: dict[str, Any],
    config: dict[str, Any],
) -> dict[str, Any]:
    root = Path(output_root)
    keying_quality = keying_report["truth_quality"]
    threshold = {
        "edge_alpha_mae_max": 0.06,
        "alpha_iou_min": 0.95,
        "chroma_spill_ratio_max": 0.03,
    }
    keying_pass = (
        float(keying_quality["edge_alpha_mae"]) <= threshold["edge_alpha_mae_max"]
        and float(keying_quality["alpha_iou_at_0_5"]) >= threshold["alpha_iou_min"]
        and float(keying_quality["chroma_spill_ratio"])
        <= threshold["chroma_spill_ratio_max"]
    )
    window_checks = {
        version: _window_checks(geometry)
        for version, geometry in geometries.items()
    }
    window_pass = all(item["all_windows_within_frame"] for item in window_checks.values())
    validation_checks = {
        version: _validation_checks(report)
        for version, report in validations.items()
    }
    validation_pass = all(item["ok"] for item in validation_checks.values())
    rerender_pass = all(item["consistent"] for item in comparisons.values())
    outside_pass = all(
        item.get("outside_affected_pixels_equal", False)
        for item in comparisons.values()
    )
    conflict_summaries = {
        version: {
            "conflict_count": int(report["conflict_count"]),
            "conflicts": [
                {
                    "keyword_id": item["keyword_id"],
                    "paragraph": item["paragraph"],
                    "time_interval": item["time_interval"],
                    "frame_range": item["frame_range"],
                    "overlap_fraction_of_keyword": item[
                        "overlap_fraction_of_keyword"
                    ],
                }
                for item in report["conflicts"]
            ],
        }
        for version, report in conflicts.items()
    }
    files = {}
    for relative in (
        "sample/main_frames.npy",
        "sample/sign_frames.npy",
        "sample/hand_contour_truth.npy",
        "sample/hand_alpha_truth.npy",
        "keying/alpha.npy",
        "keying/foreground.npy",
        "render/snapshots/v1/full_frames.npz",
        "render/snapshots/v2/full_frames.npz",
        "render/snapshots/v3/full_frames.npz",
    ):
        path = root / relative
        if path.exists():
            files[relative] = {
                "sha256": sha256_file(path),
                "bytes": path.stat().st_size,
            }

    checks = [
        {
            "name": "keying_truth_metrics",
            "pass": keying_pass,
            "threshold": threshold,
        },
        {
            "name": "all_sign_windows_within_frame",
            "pass": window_pass,
        },
        {
            "name": "subtitle_and_segment_validation",
            "pass": validation_pass,
        },
        {
            "name": "local_vs_full_rerender",
            "pass": rerender_pass,
        },
        {
            "name": "outside_dependency_closure_pixels_equal",
            "pass": outside_pass,
        },
    ]
    overall_pass = all(item["pass"] for item in checks)
    report = {
        "schema_version": 1,
        "overall_pass": overall_pass,
        "checks": checks,
        "keying": {
            "truth_basis": "sample/hand_contour_truth.npy and sample/hand_alpha_truth.npy",
            "metrics": keying_quality,
        },
        "window_position": window_checks,
        "validation": validation_checks,
        "conflicts": conflict_summaries,
        "local_rerender": comparisons,
        "versions": versions,
        "reproducibility": {
            "command": "python3 run_workbench.py --fresh --out artifacts/workbench",
            "seed": int(config["seed"]),
            "config_hash": versions["versions"][0]["config_hash"],
            "metric_formulas": {
                "edge_alpha_mae": "mean(abs(alpha_hat-alpha_truth)) on 2px contour band",
                "chroma_spill_ratio": (
                    "edge-band pixels with alpha_hat>0.08 and G-max(R,B)>18, "
                    "divided by all edge-band pixels with alpha_hat>0.08"
                ),
                "window_position_deviation": (
                    "Euclidean distance between requested top-left and clipped "
                    "rendered top-left in pixels"
                ),
                "keyword_conflict_fraction": (
                    "intersection(keyword_rect, actual_window_bounds) area / keyword_rect area"
                ),
                "local_rerender_consistency": (
                    "exact uint8 RGB equality between local snapshot and full "
                    "reference render; outside affected frames must have zero mismatches"
                ),
            },
            "input_files": files,
        },
    }
    target = root / "verification"
    save_json(target / "report.json", report)
    save_json(
        target / "recompute.json",
        {
            "command": report["reproducibility"]["command"],
            "config_hash": report["reproducibility"]["config_hash"],
            "expected_overall_pass": overall_pass,
            "checks": checks,
            "input_files": files,
        },
    )
    write_summary(target / "summary.md", report)
    return report


def write_summary(path: str | Path, report: dict[str, Any]) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    status = "PASS" if report["overall_pass"] else "FAIL"
    keying = report["keying"]["metrics"]
    lines = [
        "# 无障碍课堂合成与核验摘要",
        "",
        f"总体结论：**{status}**",
        "",
        "## 独立真值核验",
        "",
        f"- 手部边缘 alpha MAE：`{keying['edge_alpha_mae']:.6f}`",
        f"- 手部区域 alpha MAE：`{keying['hand_alpha_mae']:.6f}`",
        f"- alpha IoU（阈值 0.5）：`{keying['alpha_iou_at_0_5']:.6f}`",
        f"- 色度溢出像素比例：`{keying['chroma_spill_ratio']:.6f}`",
        f"- 边缘像素计数：`{keying['edge_pixels']}`",
        "",
        "## 版本与局部重渲",
        "",
        "| 版本 | 依赖变更段 | 重渲帧数 | 复用帧数 | 与全量重渲一致 | 首个分歧帧 |",
        "| --- | --- | ---: | ---: | --- | --- |",
    ]
    for version in report["versions"]["versions"]:
        name = version["version"]
        comparison = report["local_rerender"].get(name)
        if comparison is None:
            lines.append(
                f"| {name} | 基线 | {version['frame_count']} | 0 | 是（基线） | - |"
            )
        else:
            changed = ",".join(str(item) for item in version["changed_segments"])
            first = comparison["first_divergence_frame"]
            lines.append(
                "| {name} | {changed} | {rendered} | {reused} | {consistent} | {first} |".format(
                    name=name,
                    changed=changed or "-",
                    rendered=version["rendered_frame_count"],
                    reused=version["reused_frame_count"],
                    consistent="是" if comparison["consistent"] else "否",
                    first="-" if first is None else str(first),
                )
            )
    lines.extend(
        [
            "",
            "## 窗口与冲突",
            "",
            "| 版本 | 最大位置偏差(px) | 越界窗口帧 | 关键词冲突数 | 字幕校验错误 |",
            "| --- | ---: | ---: | ---: | ---: |",
        ]
    )
    for version, window in report["window_position"].items():
        validation = report["validation"][version]
        conflict = report["conflicts"][version]
        lines.append(
            f"| {version} | {window['max_position_deviation_px']:.3f} | "
            f"{window['clamped_frame_count']} | {conflict['conflict_count']} | "
            f"{validation['error_count']} |"
        )
    lines.extend(
        [
            "",
            "关键词冲突是“手语窗遮挡板书高亮”的预期覆盖判定，不等同于流程失败；"
            "详单位于 `reports/conflicts_<version>.json`。",
            "",
            "## 复算入口",
            "",
            "```bash",
            report["reproducibility"]["command"],
            "```",
            "",
            "机器可读报告：`verification/report.json`；核验卡：`verification/recompute.json`。",
            "",
        ]
    )
    target.write_text("\n".join(lines), encoding="utf-8")
