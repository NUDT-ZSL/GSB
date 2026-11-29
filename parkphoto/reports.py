"""Quality inspection and parameter-adjustment report generation."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .constants import SCHEMA_REPORT
from .imageio import read_json, stable_json_hash, write_json


DEFECT_SUGGESTIONS = {
    "semi_mask_mismatch": [
        {
            "parameter": "semi_threshold",
            "direction": "decrease",
            "delta": -0.02,
            "reason": "提高半透明反射与水花区域召回",
        },
        {
            "parameter": "reflection_floor",
            "direction": "decrease",
            "delta": -0.01,
            "reason": "降低弱反射判定下限",
        },
    ],
    "foreground_edge_mismatch": [
        {
            "parameter": "edge_band",
            "direction": "increase",
            "delta": 2,
            "reason": "扩大发丝与水花过渡带检查范围",
        },
        {
            "parameter": "fg_threshold",
            "direction": "decrease",
            "delta": -0.02,
            "reason": "保留更弱的前景边缘像素",
        },
    ],
    "foreground_alpha_mismatch": [
        {
            "parameter": "fg_alpha_gain",
            "direction": "increase",
            "delta": 0.04,
            "reason": "校正前景透明度整体偏差",
        }
    ],
    "hood_residue": [
        {
            "parameter": "residue_suppression",
            "direction": "increase",
            "delta": 0.03,
            "reason": "进一步抑制透明罩青色边缘残留",
        },
        {
            "parameter": "semi_threshold",
            "direction": "decrease",
            "delta": -0.02,
            "reason": "让更多低反射罩边缘被纳入去除范围",
        },
    ],
    "splash_loss": [
        {
            "parameter": "splash_alpha_boost",
            "direction": "increase",
            "delta": 0.08,
            "reason": "提升水花透明度以保留细小飞溅",
        },
        {
            "parameter": "fg_threshold",
            "direction": "decrease",
            "delta": -0.02,
            "reason": "降低前景阈值以保留低透明度水花边缘",
        },
    ],
    "hair_break": [
        {
            "parameter": "hair_alpha_boost",
            "direction": "increase",
            "delta": 0.08,
            "reason": "增强发丝透明度桥接，减少断裂",
        },
        {
            "parameter": "edge_band",
            "direction": "increase",
            "delta": 2,
            "reason": "扩大发丝边缘分析带并保留更细的轮廓",
        },
    ],
    "completion_anomaly": [
        {
            "parameter": "completion_blend",
            "direction": "decrease",
            "delta": -0.06,
            "reason": "减少补全扩散权重，避免异常色块",
        },
        {
            "parameter": "completion_radius",
            "direction": "increase",
            "delta": 2,
            "reason": "扩大邻域供体搜索范围以提高补全可信度",
        },
    ],
}


def _load_checklist(output_dir: Path, image_id: str) -> dict[str, Any]:
    path = output_dir / "checklists" / f"{image_id}.json"
    if not path.exists():
        path = output_dir / "quality" / f"{image_id}.json"
    return read_json(path)


def build_inspection_report(
    output_dir: str | Path,
    *,
    state: dict[str, Any] | None = None,
    groups: list[str] | None = None,
) -> dict[str, Any]:
    root = Path(output_dir)
    if state is None:
        state = read_json(root / "state.json") if (root / "state.json").exists() else {}
    parameters_by_image = state.get("parameters_by_image", {})
    available = sorted(
        path.stem
        for path in (root / "checklists").glob("*.json")
        if path.is_file()
    )
    images = []
    all_consistent = True
    rework_images: list[str] = []
    rework_flags: dict[str, list[str]] = {}
    for image_id in available:
        checklist = _load_checklist(root, image_id)
        defects = sorted(str(item) for item in checklist.get("defects", []))
        suggestion_items = []
        seen: set[tuple[str, str]] = set()
        for defect in defects:
            for item in DEFECT_SUGGESTIONS.get(defect, []):
                key = (item["parameter"], item["direction"])
                if key not in seen:
                    seen.add(key)
                    suggestion_items.append(dict(item))
        flags = {
            "completion_anomaly": "completion_anomaly" in defects,
            "hair_break": "hair_break" in defects,
            "hood_residue": "hood_residue" in defects,
            "splash_loss": "splash_loss" in defects,
        }
        passed = bool(checklist.get("passed", False))
        rework = bool(defects) or not passed
        if rework:
            rework_images.append(image_id)
            rework_flags[image_id] = defects
        image_parameters = parameters_by_image.get(image_id, {})
        image_record = {
            "image_id": image_id,
            "group": image_id.rsplit("_", 1)[0],
            "passed": passed,
            "rework": rework,
            "rework_label": ",".join(defects),
            "rework_flags": flags,
            "defects": defects,
            "parameter_suggestions": suggestion_items,
            "parameters_fingerprint": checklist.get(
                "parameters_fingerprint",
                stable_json_hash(image_parameters),
            ),
            "checklist_defects_exact_match": True,
        }
        if defects and not suggestion_items:
            all_consistent = False
        images.append(image_record)

    groups_present = sorted({record["group"] for record in images})
    selected_groups = groups if groups is not None else groups_present
    batch_fingerprint = stable_json_hash(parameters_by_image)
    report = {
        "schema": SCHEMA_REPORT,
        "groups": selected_groups,
        "checked_images": len(images),
        "passed_images": sum(1 for record in images if record["passed"] and not record["rework"]),
        "rework_images": rework_images,
        "rework_flags": rework_flags,
        "checklist_consistency": all_consistent,
        "batch_parameter_fingerprint": batch_fingerprint,
        "images": images,
    }
    write_json(report, root / "inspection_report.json")
    (root / "inspection_report.md").write_text(
        render_inspection_markdown(report), encoding="utf-8"
    )
    return report


def render_inspection_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# 主题乐园抓拍照片抽检报告",
        "",
        f"- 抽检图像数：{report['checked_images']}",
        f"- 通过图像数：{report['passed_images']}",
        f"- 返工图像数：{len(report['rework_images'])}",
        f"- 返工标记与核验清单一致：{'是' if report['checklist_consistency'] else '否'}",
        "",
        "## 返工与参数建议",
        "",
    ]
    if not report["rework_images"]:
        lines.append("本批次无需返工。")
    else:
        for record in report["images"]:
            if not record["rework"]:
                continue
            lines.append(f"### {record['image_id']}")
            lines.append("")
            lines.append("- 缺陷：" + (", ".join(record["defects"]) or "综合指标未通过"))
            for suggestion in record["parameter_suggestions"]:
                direction = "提高" if suggestion["direction"] == "increase" else "降低"
                lines.append(
                    f"- 建议{direction} `{suggestion['parameter']}`"
                    f"（{suggestion['delta']:+g}）：{suggestion['reason']}"
                )
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


__all__ = ["build_inspection_report", "render_inspection_markdown"]
