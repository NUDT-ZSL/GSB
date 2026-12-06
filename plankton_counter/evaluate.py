"""用确定性生成器的已知真值核对流水线：
逐视野精确率/召回率/分类准确率、分层密度误差、去重组、拒收与复核标记。"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from . import CLASS_KEYS, CLASS_NAMES_ZH
from .config import Config
from .cvops import iou
from .report import write_json


def _center(box: list[float]) -> tuple[float, float]:
    return ((box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0)


def match_instances(
    gt_objects: list[dict],
    pred_detections: list[dict],
    config: Config,
) -> list[tuple[int, int, str, float]]:
    """贪心匹配：优先 IoU 达阈值；未匹配再用中心距离兜底。"""
    pairs: list[tuple[int, int, int, float, int, int]] = []
    for gt_index, gt in enumerate(gt_objects):
        gt_box = gt["bbox"]
        gx, gy = _center(gt_box)
        gt_diag = math.hypot(gt_box[2] - gt_box[0], gt_box[3] - gt_box[1])
        for pred_index, pred in enumerate(pred_detections):
            pred_box = pred["bbox"]
            iou_value = iou(gt_box, pred_box)
            if iou_value >= config.match_iou_min:
                pairs.append((0, -iou_value, gt_index, pred_index, gt_index, pred_index))
                continue
            px, py = _center(pred_box)
            distance = math.hypot(px - gx, py - gy)
            if distance <= config.match_center_ratio * gt_diag:
                pairs.append((1, distance, gt_index, pred_index, gt_index, pred_index))
    pairs.sort(key=lambda item: (item[0], item[1]))
    used_gt: set[int] = set()
    used_pred: set[int] = set()
    matches: list[tuple[int, int, str, float]] = []
    for kind, score, gt_index, pred_index, _, _ in pairs:
        if gt_index in used_gt or pred_index in used_pred:
            continue
        used_gt.add(gt_index)
        used_pred.add(pred_index)
        matches.append((
            gt_index, pred_index, "iou" if kind == 0 else "center",
            -score if kind == 0 else score,
        ))
    return matches


def _load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def evaluate_run(data_dir: str | Path, out_dir: str | Path, config: Config | None = None) -> dict:
    config = config or Config()
    data_dir = Path(data_dir)
    out_dir = Path(out_dir)
    truth = _load_json(data_dir / "ground_truth.json")
    detections = _load_json(out_dir / "detections.json")

    gt_fields = {field["field_id"]: field for field in truth["fields"]}
    pred_fields = {field["field_id"]: field for field in detections["fields"]}

    per_field_rows: list[dict] = []
    tp_total = fp_total = fn_total = 0
    class_correct = class_matched = 0
    confusion = {gt_cls: {pred_cls: 0 for pred_cls in CLASS_KEYS} for gt_cls in CLASS_KEYS}
    per_class_stats = {
        cls: {"tp": 0, "fp": 0, "fn": 0, "correct": 0} for cls in CLASS_KEYS
    }

    for field_id in sorted(set(gt_fields) & set(pred_fields)):
        gt_field = gt_fields[field_id]
        pred_field = pred_fields[field_id]
        gt_objects = gt_field["objects"]
        pred_dets = pred_field["detections"]
        matches = match_instances(gt_objects, pred_dets, config)
        matched_gt = {m[0] for m in matches}
        matched_pred = {m[1] for m in matches}
        tp = len(matches)
        fp = len(pred_dets) - len(matched_pred)
        fn = len(gt_objects) - len(matched_gt)
        tp_total += tp
        fp_total += fp
        fn_total += fn

        field_class_correct = 0
        for gt_index, pred_index, _kind, _score in matches:
            gt_cls = gt_objects[gt_index]["class"]
            pred_cls = pred_dets[pred_index]["class"]
            confusion[gt_cls][pred_cls] += 1
            per_class_stats[gt_cls]["tp"] += 1
            if pred_cls == gt_cls:
                class_correct += 1
                field_class_correct += 1
                per_class_stats[gt_cls]["correct"] += 1
            else:
                per_class_stats[pred_cls]["fp"] += 1
        for pred_index in range(len(pred_dets)):
            if pred_index not in matched_pred:
                per_class_stats[pred_dets[pred_index]["class"]]["fp"] += 1
        for gt_index in range(len(gt_objects)):
            if gt_index not in matched_gt:
                per_class_stats[gt_objects[gt_index]["class"]]["fn"] += 1
        class_matched += tp

        precision = tp / max(1, tp + fp)
        recall = tp / max(1, tp + fn)
        per_field_rows.append({
            "field_id": field_id,
            "depth_m": gt_field["depth_m"],
            "role": pred_field.get("role", ""),
            "gt_objects": len(gt_objects),
            "pred_detections": len(pred_dets),
            "tp": tp, "fp": fp, "fn": fn,
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "class_correct": field_class_correct,
            "class_accuracy": round(field_class_correct / tp, 4) if tp else None,
        })

    precision = tp_total / max(1, tp_total + fp_total)
    recall = tp_total / max(1, tp_total + fn_total)
    f1 = 2 * precision * recall / max(1e-12, precision + recall)
    class_accuracy = class_correct / max(1, class_matched)

    # ---------------- 分层密度误差（仅去重后保留视野） ----------------
    kept_pred_ids = {
        field["field_id"]
        for field in detections["fields"]
        if field.get("role") in ("keeper", "standalone")
    }
    params = truth["parameters"]
    count_volume = float(params["count_volume_ml"])
    concentration = float(params["concentration_factor"])
    density_scale = 1000.0 / (count_volume * concentration)

    gt_counts: dict[tuple[float, str], int] = {}
    pred_counts: dict[tuple[float, str], int] = {}
    for field_id in kept_pred_ids:
        gt_field = gt_fields.get(field_id)
        pred_field = pred_fields.get(field_id)
        if gt_field is None or pred_field is None:
            continue
        depth = float(gt_field["depth_m"])
        for obj in gt_field["objects"]:
            key = (depth, obj["class"])
            gt_counts[key] = gt_counts.get(key, 0) + 1
        for det in pred_field["detections"]:
            key = (depth, det["class"])
            pred_counts[key] = pred_counts.get(key, 0) + 1

    density_rows = []
    relative_errors = []
    for depth in sorted({depth for depth, _ in gt_counts} | {depth for depth, _ in pred_counts}):
        for cls in CLASS_KEYS:
            gt_count = gt_counts.get((depth, cls), 0)
            pred_count = pred_counts.get((depth, cls), 0)
            gt_density = gt_count * density_scale
            pred_density = pred_count * density_scale
            if gt_density > 0:
                rel_error = abs(pred_density - gt_density) / gt_density
            elif pred_density > 0:
                rel_error = 1.0
            else:
                rel_error = 0.0
            relative_errors.append(rel_error)
            density_rows.append({
                "layer": f"{depth:g}m",
                "depth_m": depth,
                "class": cls,
                "class_zh": CLASS_NAMES_ZH[cls],
                "gt_count": gt_count,
                "pred_count": pred_count,
                "gt_density_ind_L": round(gt_density, 2),
                "pred_density_ind_L": round(pred_density, 2),
                "abs_relative_error": round(rel_error, 4),
            })

    gt_total = sum(gt_counts.values())
    pred_total = sum(pred_counts.values())
    total_relative_error = abs(pred_total - gt_total) / max(1, gt_total)
    mean_are = sum(relative_errors) / max(1, len(relative_errors))

    # ---------------- 去重核对 ----------------
    expected_groups = [
        {
            "group_id": group["group_id"],
            "keeper": group["keeper"],
            "members": sorted(group["members"]),
        }
        for group in truth["dedup_truth"]
    ]
    predicted_groups = []
    for group in detections.get("duplicate_groups", []):
        members = [m for m in str(group.get("members", "")).split(";") if m]
        predicted_groups.append({
            "group_id": group.get("group_id", ""),
            "keeper": group["kept_field_id"],
            "members": sorted(members),
        })
    expected_norm = {(g["keeper"], tuple(g["members"])) for g in expected_groups}
    predicted_norm = {(g["keeper"], tuple(g["members"])) for g in predicted_groups}
    dedup_exact = expected_norm == predicted_norm

    # ---------------- 拒收核对 ----------------
    expected_rejections = dict(truth["rejection_truth"])
    predicted_rejections = {
        item["field_id"]: item["reject_code"] for item in detections.get("rejections", [])
    }
    rejection_match = predicted_rejections == expected_rejections

    # ---------------- 待复核标记核对 ----------------
    flagged_by_field: dict[str, list[dict]] = {}
    flag_total = 0
    for field in detections["fields"]:
        for det in field["detections"]:
            if det.get("review"):
                flagged_by_field.setdefault(field["field_id"], []).append(det)
                flag_total += 1
    review_items = []
    matched_expected = 0
    for expected in truth["review_truth"]:
        field_id = expected["field_id"]
        object_id = expected["object_id"]
        reason = expected["reasons"][0]
        gt_obj = next(
            (obj for obj in gt_fields[field_id]["objects"] if obj["object_id"] == object_id),
            None,
        )
        matched_flag = None
        if gt_obj is not None:
            gx, gy = _center(gt_obj["bbox"])
            for flag in flagged_by_field.get(field_id, []):
                fx, fy = _center(flag["bbox"])
                close = (
                    iou(gt_obj["bbox"], flag["bbox"]) >= 0.2
                    or math.hypot(fx - gx, fy - gy) <= 45.0
                )
                if close and reason in flag.get("review_reasons", []):
                    matched_flag = flag["det_id"]
                    break
        ok = matched_flag is not None
        matched_expected += int(ok)
        review_items.append({
            "field_id": field_id,
            "object_id": object_id,
            "expected_reason": reason,
            "matched_flag": matched_flag,
            "ok": ok,
        })
    expected_review_total = len(truth["review_truth"])
    review_recall = matched_expected / max(1, expected_review_total)

    per_class = {}
    for cls in CLASS_KEYS:
        stats = per_class_stats[cls]
        cls_precision = stats["tp"] / max(1, stats["tp"] + stats["fp"])
        cls_recall = stats["tp"] / max(1, stats["tp"] + stats["fn"])
        per_class[cls] = {
            "class_zh": CLASS_NAMES_ZH[cls],
            "tp": stats["tp"], "fp": stats["fp"], "fn": stats["fn"],
            "precision": round(cls_precision, 4),
            "recall": round(cls_recall, 4),
            "accuracy_on_matched": round(stats["correct"] / max(1, stats["tp"]), 4),
        }

    checks = {
        "precision_ge_0.95": precision >= 0.95,
        "recall_ge_0.95": recall >= 0.95,
        "class_accuracy_ge_0.90": class_accuracy >= 0.90,
        "density_mean_are_le_0.10": mean_are <= 0.10,
        "dedup_exact_match": dedup_exact,
        "rejection_match": rejection_match,
        "review_expected_recall_ge_0.80": review_recall >= 0.80,
    }
    evaluation = {
        "config_thresholds": {
            "match_iou_min": config.match_iou_min,
            "conf_review_min": config.conf_review_min,
        },
        "detection": {
            "tp": tp_total, "fp": fp_total, "fn": fn_total,
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "f1": round(f1, 4),
            "class_accuracy": round(class_accuracy, 4),
            "per_field": per_field_rows,
            "per_class": per_class,
            "confusion_matrix": confusion,
        },
        "density": {
            "rows": density_rows,
            "mean_abs_relative_error": round(mean_are, 4),
            "max_abs_relative_error": round(max(relative_errors), 4),
            "total_relative_error": round(total_relative_error, 4),
            "gt_total_count": gt_total,
            "pred_total_count": pred_total,
        },
        "dedup_check": {
            "expected_groups": expected_groups,
            "predicted_groups": predicted_groups,
            "expected_groups_count": len(expected_groups),
            "predicted_groups_count": len(predicted_groups),
            "exact_match": dedup_exact,
        },
        "rejection_check": {
            "expected": expected_rejections,
            "actual": predicted_rejections,
            "expected_count": len(expected_rejections),
            "actual_count": len(predicted_rejections),
            "match": rejection_match,
        },
        "review_check": {
            "items": review_items,
            "expected_total": expected_review_total,
            "matched_expected": matched_expected,
            "expected_recall": round(review_recall, 4),
            "flag_total": flag_total,
        },
        "acceptance_checks": checks,
        "acceptance_passed": all(checks.values()),
    }
    write_json(out_dir / "evaluation.json", evaluation)
    (out_dir / "evaluation.md").write_text(_render_evaluation_md(evaluation), encoding="utf-8")
    return evaluation


def _md_table(headers: list[str], rows: list[list[Any]]) -> str:
    lines = ["| " + " | ".join(headers) + " |",
             "| " + " | ".join(["---"] * len(headers)) + " |"]
    for row in rows:
        lines.append("| " + " | ".join(str(value) for value in row) + " |")
    return "\n".join(lines)


def _render_evaluation_md(ev: dict) -> str:
    det = ev["detection"]
    density = ev["density"]
    lines = ["# 真值核对评估报告", ""]
    lines.append(f"- 检测 Precision：**{det['precision']:.4f}** "
                 f"(TP={det['tp']}, FP={det['fp']}, FN={det['fn']})")
    lines.append(f"- 检测 Recall：**{det['recall']:.4f}**；F1：**{det['f1']:.4f}**")
    lines.append(f"- 匹配个体类别准确率：**{det['class_accuracy']:.4f}**")
    lines.append(f"- 分层密度平均绝对相对误差：**{density['mean_abs_relative_error']*100:.2f}%**；"
                 f"最大 {density['max_abs_relative_error']*100:.2f}%；"
                 f"总计数相对误差 {density['total_relative_error']*100:.2f}% "
                 f"(真值 {density['gt_total_count']} vs 预测 {density['pred_total_count']})")
    lines.append("")
    lines.append("## 逐视野检测指标")
    lines.append("")
    lines.append(_md_table(
        ["视野", "水层", "角色", "真值数", "预测数", "TP", "FP", "FN", "Precision", "Recall", "类别准确率"],
        [[r["field_id"], r["depth_m"], r["role"], r["gt_objects"], r["pred_detections"],
          r["tp"], r["fp"], r["fn"], r["precision"], r["recall"], r["class_accuracy"]]
         for r in det["per_field"]],
    ))
    lines.append("")
    lines.append("## 分类别指标")
    lines.append("")
    lines.append(_md_table(
        ["类别", "TP", "FP", "FN", "Precision", "Recall", "匹配后准确率"],
        [[cls, stats["tp"], stats["fp"], stats["fn"], stats["precision"],
          stats["recall"], stats["accuracy_on_matched"]]
         for cls, stats in det["per_class"].items()],
    ))
    lines.append("")
    lines.append("## 分层密度误差（去重后）")
    lines.append("")
    lines.append(_md_table(
        ["水层", "类别", "真值计数", "预测计数", "真值密度", "预测密度", "相对误差"],
        [[r["layer"], r["class_zh"], r["gt_count"], r["pred_count"],
          r["gt_density_ind_L"], r["pred_density_ind_L"], f"{r['abs_relative_error']*100:.1f}%"]
         for r in density["rows"]],
    ))
    lines.append("")
    dedup = ev["dedup_check"]
    lines.append("## 去重合并核对")
    lines.append("")
    lines.append(f"- 真值组 {dedup['expected_groups_count']} 个，预测组 "
                 f"{dedup['predicted_groups_count']} 个，完全匹配：**{dedup['exact_match']}**")
    lines.append("")
    lines.append(_md_table(
        ["来源", "组", "保留", "成员"],
        [["真值", g["group_id"], g["keeper"], ", ".join(g["members"])] for g in dedup["expected_groups"]]
        + [["预测", g["group_id"], g["keeper"], ", ".join(g["members"])] for g in dedup["predicted_groups"]],
    ))
    lines.append("")
    rej = ev["rejection_check"]
    lines.append("## 拒收核对")
    lines.append("")
    lines.append(f"- 真值拒收：`{json.dumps(rej['expected'], ensure_ascii=False)}`")
    lines.append(f"- 预测拒收：`{json.dumps(rej['actual'], ensure_ascii=False)}`")
    lines.append(f"- 匹配：**{rej['match']}**")
    lines.append("")
    review = ev["review_check"]
    lines.append("## 待复核标记核对")
    lines.append("")
    lines.append(f"- 预期复核项召回：**{review['expected_recall']:.4f}** "
                 f"({review['matched_expected']}/{review['expected_total']})；"
                 f"全流程实际标记 {review['flag_total']} 项")
    lines.append("")
    lines.append(_md_table(
        ["视野", "真值对象", "预期原因", "命中标记", "结果"],
        [[item["field_id"], item["object_id"], item["expected_reason"],
          item["matched_flag"] or "-", "OK" if item["ok"] else "MISS"]
         for item in review["items"]],
    ))
    lines.append("")
    lines.append("## 验收门槛")
    lines.append("")
    lines.append(_md_table(
        ["检查项", "通过"],
        [[name, "PASS" if ok else "FAIL"] for name, ok in ev["acceptance_checks"].items()],
    ))
    lines.append("")
    lines.append(f"**总体验收：{'PASS' if ev['acceptance_passed'] else 'FAIL'}**")
    lines.append("")
    return "\n".join(lines)
