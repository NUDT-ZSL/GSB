from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from .calibration import reliability_curve
from .constants import CLASS_CN, CLASSES, SCHEMA_VERSION
from .util import BusinessError, read_json, write_json


def _reliability_for_candidates(
    candidates: list[dict[str, Any]],
    class_name: str | None,
    calibrated: bool,
    bin_count: int,
) -> dict[str, Any]:
    selected = [
        candidate
        for candidate in candidates
        if class_name is None or candidate["class"] == class_name
    ]
    confidence_key = "calibrated_confidence" if calibrated else "initial_confidence"
    return reliability_curve(
        [candidate[confidence_key] for candidate in selected],
        [1 if candidate.get("is_correct") else 0 for candidate in selected],
        bin_count,
    )


def _write_reliability_csv(
    path: Path,
    test_candidates: list[dict[str, Any]],
    bin_count: int,
) -> None:
    lines = [
        "class,phase,bin_index,lower,upper,count,mean_confidence,accuracy"
    ]
    scopes: list[str | None] = [None, *CLASSES]
    for class_name in scopes:
        scope_label = "overall" if class_name is None else class_name
        for calibrated, phase in ((False, "before"), (True, "after")):
            curve = _reliability_for_candidates(
                test_candidates, class_name, calibrated, bin_count
            )
            for bin_data in curve["bins"]:
                mean_confidence = bin_data["mean_confidence"]
                accuracy = bin_data["accuracy"]
                lines.append(
                    ",".join(
                        [
                            scope_label,
                            phase,
                            str(bin_data["index"]),
                            f"{bin_data['lower']:.6f}",
                            f"{bin_data['upper']:.6f}",
                            str(bin_data["count"]),
                            "" if mean_confidence is None else f"{mean_confidence:.8f}",
                            "" if accuracy is None else f"{accuracy:.8f}",
                        ]
                    )
                )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _review_metrics(
    review_payload: dict[str, Any],
    test_candidates: list[dict[str, Any]],
    manifest: dict[str, Any],
) -> dict[str, Any]:
    by_id = {
        candidate["candidate_id"]: candidate
        for candidate in test_candidates
    }
    image_tags = {
        record["image_id"]: set(record.get("degradation_tags", []))
        for record in manifest.get("images", [])
    }
    true_count = 0
    evaluated_count = 0
    by_class: dict[str, Any] = {}
    shadow_mixed_total = 0
    shadow_mixed_true = 0
    rust_total = 0
    rust_true = 0
    exact_items: list[dict[str, Any]] = []
    for item in review_payload.get("items", []):
        candidate = by_id.get(item["candidate_id"])
        if candidate is None:
            continue
        evaluated_count += 1
        is_true = bool(candidate.get("is_true_positive_after"))
        true_count += 1 if is_true else 0
        class_name = item["class"]
        if class_name not in by_class:
            by_class[class_name] = {"count": 0, "true_defect_count": 0}
        by_class[class_name]["count"] += 1
        by_class[class_name]["true_defect_count"] += 1 if is_true else 0
        tags = image_tags.get(item["image_id"], set())
        if class_name == "rust":
            rust_total += 1
            rust_true += 1 if is_true else 0
        if class_name == "rust" and "shadow_over_rust" in tags:
            shadow_mixed_total += 1
            shadow_mixed_true += 1 if is_true else 0
        exact_items.append(
            {
                "review_priority": item["review_priority"],
                "candidate_id": item["candidate_id"],
                "class": class_name,
                "true_defect": is_true,
                "calibrated_confidence": item["calibrated_confidence"],
            }
        )
    for class_name in CLASSES:
        entry = by_class.setdefault(
            class_name, {"count": 0, "true_defect_count": 0}
        )
        entry["true_defect_ratio"] = (
            entry["true_defect_count"] / entry["count"] if entry["count"] else 0.0
        )
    top_count = min(10, len(exact_items))
    top_true = sum(1 for item in exact_items[:top_count] if item["true_defect"])
    precision = true_count / evaluated_count if evaluated_count else 0.0
    return {
        "review_count": int(review_payload.get("review_count", 0)),
        "evaluated_review_count": evaluated_count,
        "true_defect_count": true_count,
        "false_positive_count": evaluated_count - true_count,
        "true_defect_ratio": float(precision),
        "by_class": by_class,
        "top_10_true_defect_ratio": float(top_true / top_count)
        if top_count
        else 0.0,
        "shadow_mixed_rust_review_count": shadow_mixed_total,
        "shadow_mixed_rust_true_defect_count": shadow_mixed_true,
        "shadow_mixed_rust_true_defect_ratio": float(
            shadow_mixed_true / shadow_mixed_total
        )
        if shadow_mixed_total
        else 0.0,
        "rust_review_true_defect_ratio": float(rust_true / rust_total)
        if rust_total
        else 0.0,
        "items": exact_items,
    }


def _mechanism_verdict(
    ece_before: float,
    ece_after: float,
    iou_before: float,
    iou_after: float,
) -> dict[str, Any]:
    ece_reduction = max(0.0, ece_before - ece_after)
    iou_gain = max(0.0, iou_after - iou_before)
    ece_gap_closed = ece_reduction / ece_before if ece_before > 1e-12 else 0.0
    iou_gap_closed = iou_gain / (1.0 - iou_before) if iou_before < 1.0 - 1e-12 else 0.0
    score_contributing = ece_reduction > 0.005
    location_contributing = iou_gain > 0.005
    if not score_contributing and not location_contributing:
        mechanism = "inconclusive"
    elif score_contributing and location_contributing:
        if abs(ece_gap_closed - iou_gap_closed) < 0.05:
            mechanism = "combined"
        elif ece_gap_closed > iou_gap_closed:
            mechanism = "score_calibration"
        else:
            mechanism = "location_correction"
    elif score_contributing:
        mechanism = "score_calibration"
    else:
        mechanism = "location_correction"
    descriptions = {
        "score_calibration": "分数校准贡献主要改善",
        "location_correction": "位置修正贡献主要改善",
        "combined": "分数校准与位置修正贡献接近",
        "inconclusive": "两项改善均不显著",
    }
    return {
        "primary_contributor": mechanism,
        "description": descriptions[mechanism],
        "score_ece_reduction": float(ece_reduction),
        "location_mean_iou_gain": float(iou_gain),
        "ece_fraction_of_gap_closed": float(ece_gap_closed),
        "iou_fraction_of_gap_closed": float(iou_gap_closed),
        "method": "比较 ECE 向零与平均 IoU 向一闭合的相对比例",
    }


def _markdown_report(payload: dict[str, Any]) -> str:
    lines = [
        "# 船体分段缺陷校准与位置修正评估",
        "",
        f"- 留出测试集图像：{', '.join(payload['test_image_ids'])}",
        f"- 校准集/测试集重叠：{payload['split_overlap']}",
        f"- 测试候选数：{payload['test_candidate_count']}",
        f"- 主要改善来源：{payload['mechanism']['description']} "
        f"(`{payload['mechanism']['primary_contributor']}`)",
        "",
        "## 分数可靠性",
        "",
        "| 范围 | 校准前 ECE | 校准后 ECE | ECE 降幅 | 校准前平均置信度 | 校准后平均置信度 | 实测正确率 |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    overall = payload["reliability"]["overall"]
    lines.append(
        f"| 总体 | {overall['before']['ece']:.4f} | "
        f"{overall['after']['ece']:.4f} | {overall['ece_reduction']:.4f} | "
        f"{overall['before']['mean_confidence']:.4f} | "
        f"{overall['after']['mean_confidence']:.4f} | "
        f"{overall['before']['accuracy']:.4f} |"
    )
    for class_name in CLASSES:
        class_entry = payload["reliability"]["by_class"][class_name]
        lines.append(
            f"| {CLASS_CN[class_name]} | {class_entry['before']['ece']:.4f} | "
            f"{class_entry['after']['ece']:.4f} | "
            f"{class_entry['ece_reduction']:.4f} | "
            f"{class_entry['before']['mean_confidence']:.4f} | "
            f"{class_entry['after']['mean_confidence']:.4f} | "
            f"{class_entry['before']['accuracy']:.4f} |"
        )
    lines.extend(
        [
            "",
            "## 位置平均交并比",
            "",
            "| 类别 | 修正前平均 IoU | 修正后平均 IoU | 增益 | 匹配样本修正后 IoU |",
            "|---|---:|---:|---:|---:|",
        ]
    )
    for class_name in CLASSES:
        entry = payload["localization"]["by_class"][class_name]
        lines.append(
            f"| {CLASS_CN[class_name]} | {entry['mean_iou_before']:.4f} | "
            f"{entry['mean_iou_after']:.4f} | "
            f"{entry['mean_iou_after'] - entry['mean_iou_before']:.4f} | "
            f"{entry['matched_iou_after']:.4f} |"
        )
    lines.extend(
        [
            "",
            "总体平均 IoU："
            f"{payload['localization']['mean_iou_before']:.4f} → "
            f"{payload['localization']['mean_iou_after']:.4f}。",
            "",
            "## 复核清单可信度",
            "",
            f"- 条目数：{payload['review']['review_count']}",
            f"- 其中真实缺陷：{payload['review']['true_defect_count']}，"
            f"占比 {payload['review']['true_defect_ratio']:.2%}",
            f"- 前 10 条真实缺陷占比："
            f"{payload['review']['top_10_true_defect_ratio']:.2%}",
            f"- 阴影混杂锈蚀条目："
            f"{payload['review']['shadow_mixed_rust_review_count']}，真实缺陷占比 "
            f"{payload['review']['shadow_mixed_rust_true_defect_ratio']:.2%}",
            "",
            "## 改善归因",
            "",
            f"- ECE 向零闭合比例："
            f"{payload['mechanism']['ece_fraction_of_gap_closed']:.2%}",
            f"- 平均 IoU 向一闭合比例："
            f"{payload['mechanism']['iou_fraction_of_gap_closed']:.2%}",
            f"- 判定：{payload['mechanism']['description']}。",
            "",
            "逐箱可靠性数据见 `report/reliability_curve.csv`，"
            "结构化结果见 `report/evaluation.json`。",
        ]
    )
    return "\n".join(lines) + "\n"


def evaluate_test_set(
    located_test_path: str | Path,
    calibration_path: str | Path,
    review_path: str | Path,
    manifest_path: str | Path,
    split_path: str | Path,
    report_json_path: str | Path,
    report_markdown_path: str | Path,
    reliability_csv_path: str | Path,
) -> dict[str, Any]:
    located = read_json(located_test_path, "测试集位置修正结果")
    calibration = read_json(calibration_path, "温度校准参数")
    review = read_json(review_path, "复核清单")
    manifest = read_json(manifest_path, "合成数据 manifest")
    split = read_json(split_path, "数据划分")
    calibration_ids = set(split.get("calibration_image_ids", []))
    test_ids = set(split.get("test_image_ids", []))
    overlap = sorted(calibration_ids & test_ids)
    if overlap:
        raise BusinessError(f"校准集与测试集重叠: {', '.join(overlap)}")
    located_ids = set(located.get("image_ids", []))
    if located_ids != test_ids:
        raise BusinessError("测试位置结果的图像集合与划分不一致")
    test_candidates = located.get("candidates", [])
    bin_count = int(calibration.get("bin_count", 10))
    before_overall = _reliability_for_candidates(
        test_candidates, None, False, bin_count
    )
    after_overall = _reliability_for_candidates(
        test_candidates, None, True, bin_count
    )
    reliability_by_class: dict[str, Any] = {}
    for class_name in CLASSES:
        before = _reliability_for_candidates(
            test_candidates, class_name, False, bin_count
        )
        after = _reliability_for_candidates(
            test_candidates, class_name, True, bin_count
        )
        reliability_by_class[class_name] = {
            "before": before,
            "after": after,
            "ece_reduction": before["ece"] - after["ece"],
        }
    review_metrics = _review_metrics(review, test_candidates, manifest)
    localization_summary = located.get("summary", {})
    mechanism = _mechanism_verdict(
        before_overall["ece"],
        after_overall["ece"],
        float(localization_summary.get("mean_iou_before", 0.0)),
        float(localization_summary.get("mean_iou_after", 0.0)),
    )
    payload = {
        "schema_version": SCHEMA_VERSION,
        "artifact": "held_out_evaluation",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "parameters_version": located.get("parameters_version"),
        "review_version": review.get("review_version"),
        "calibration_image_ids": sorted(calibration_ids),
        "test_image_ids": sorted(test_ids),
        "split_overlap": overlap,
        "test_candidate_count": len(test_candidates),
        "reliability": {
            "overall": {
                "before": before_overall,
                "after": after_overall,
                "ece_reduction": before_overall["ece"] - after_overall["ece"],
            },
            "by_class": reliability_by_class,
        },
        "localization": {
            "mean_iou_before": float(localization_summary.get("mean_iou_before", 0.0)),
            "mean_iou_after": float(localization_summary.get("mean_iou_after", 0.0)),
            "by_class": localization_summary.get("by_class", {}),
        },
        "review": review_metrics,
        "mechanism": mechanism,
    }
    write_json(report_json_path, payload)
    Path(report_markdown_path).parent.mkdir(parents=True, exist_ok=True)
    Path(report_markdown_path).write_text(
        _markdown_report(payload), encoding="utf-8"
    )
    _write_reliability_csv(Path(reliability_csv_path), test_candidates, bin_count)
    return payload
