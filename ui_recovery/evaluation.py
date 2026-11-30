"""Optional offline evaluation against human annotations."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .class_dictionary import canonical_category
from .config import load_json
from .geometry import iou


STATE_NAMES = ("enabled", "disabled", "selected", "focused")


def _truth_images(raw: Any) -> list[dict[str, Any]]:
    if isinstance(raw, list):
        return [item for item in raw if isinstance(item, dict)]
    if isinstance(raw, dict):
        for key in ("images", "screenshots", "annotations", "samples", "items"):
            value = raw.get(key)
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
            if isinstance(value, dict):
                result = []
                for name, record in value.items():
                    if isinstance(record, dict):
                        item = dict(record)
                        item.setdefault("image", name)
                        result.append(item)
                return result
        if "controls" in raw:
            return [raw]
        mapping = []
        for name, record in raw.items():
            if isinstance(record, (list, dict)):
                item = dict(record) if isinstance(record, dict) else {"controls": record}
                item.setdefault("image", name)
                mapping.append(item)
        return mapping
    return []


def _truth_controls(record: dict[str, Any]) -> list[dict[str, Any]]:
    for key in ("controls", "objects", "elements", "annotations", "boxes"):
        value = record.get(key)
        if isinstance(value, list):
            return [item for item in value if isinstance(item, dict)]
    return []


def _norm_from_truth(control: dict[str, Any], width: int | None, height: int | None) -> list[float]:
    for key in ("bbox_normalized", "bbox_norm", "normalized_bbox"):
        value = control.get(key)
        if isinstance(value, (list, tuple)) and len(value) == 4:
            return [float(item) for item in value]
    value = control.get("bbox", control.get("box"))
    if isinstance(value, dict):
        if all(key in value for key in ("x", "y", "width", "height")):
            value = [value["x"], value["y"], value["width"], value["height"]]
        elif all(key in value for key in ("x1", "y1", "x2", "y2")):
            value = [
                value["x1"],
                value["y1"],
                value["x2"] - value["x1"],
                value["y2"] - value["y1"],
            ]
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return [0.0, 0.0, 0.0, 0.0]
    box = [float(item) for item in value]
    if width and height and (box[2] > 1.5 or box[3] > 1.5):
        return [box[0] / width, box[1] / height, box[2] / width, box[3] / height]
    return box


def _truth_category(control: dict[str, Any]) -> str | None:
    for key in ("category", "class", "type", "control_type", "kind"):
        if key in control:
            canonical = canonical_category(control[key])
            if canonical:
                return canonical
            return str(control[key])
    return None


def _truth_states(control: dict[str, Any]) -> dict[str, bool]:
    source = control.get("states") if isinstance(control.get("states"), dict) else control
    states = {}
    for name in STATE_NAMES:
        value = source.get(name)
        if value is None and name == "focused":
            value = source.get("focus")
        if value is None and name == "disabled":
            value = source.get("disabled")
        states[name] = bool(value) if value is not None else False
    return states


def _truth_row(control: dict[str, Any]) -> str | None:
    for key in ("row_id", "group_id", "row"):
        value = control.get(key)
        if value is not None:
            return str(value)
    return None


def evaluate_predictions(
    result: dict[str, Any],
    truth_path: str,
    iou_threshold: float = 0.5,
) -> dict[str, Any]:
    raw = load_json(Path(truth_path), kind="ground-truth")
    truths = _truth_images(raw)
    truth_by_name: dict[str, dict[str, Any]] = {}
    for record in truths:
        name = record.get("image") or record.get("file") or record.get("filename")
        if isinstance(name, str):
            truth_by_name[Path(name).name] = record
    predictions: dict[str, dict[str, Any]] = {}
    for image in result.get("images", []):
        exact = str(image["image"]).replace("\\", "/")
        predictions[exact] = image
        predictions.setdefault(Path(exact).name, image)
    total_gt = 0
    total_matched = 0
    iou_sum = 0.0
    category_correct = 0
    state_correct = {name: 0 for name in STATE_NAMES}
    state_exact = 0
    group_pairs_total = 0
    group_pairs_correct = 0
    image_metrics: list[dict[str, Any]] = []
    for image_name, truth_record in sorted(truth_by_name.items()):
        normalized_name = image_name.replace("\\", "/")
        prediction = predictions.get(normalized_name) or predictions.get(Path(normalized_name).name)
        if prediction is None:
            image_metrics.append({"image": image_name, "matched": 0, "gt": len(_truth_controls(truth_record))})
            total_gt += len(_truth_controls(truth_record))
            continue
        width = int(prediction.get("width", 0)) or None
        height = int(prediction.get("height", 0)) or None
        gt_controls = _truth_controls(truth_record)
        pred_controls = prediction.get("controls", [])
        gt_boxes = [_norm_from_truth(item, width, height) for item in gt_controls]
        pred_boxes = [item.get("bbox_normalized", [0, 0, 0, 0]) for item in pred_controls]
        candidate_pairs: list[tuple[float, int, int]] = []
        for gt_index, gt_box in enumerate(gt_boxes):
            for pred_index, pred_box in enumerate(pred_boxes):
                value = iou(gt_box, pred_box)
                if value >= iou_threshold:
                    candidate_pairs.append((value, gt_index, pred_index))
        candidate_pairs.sort(reverse=True)
        used_gt: set[int] = set()
        used_pred: set[int] = set()
        matches: list[tuple[int, int, float]] = []
        for value, gt_index, pred_index in candidate_pairs:
            if gt_index in used_gt or pred_index in used_pred:
                continue
            used_gt.add(gt_index)
            used_pred.add(pred_index)
            matches.append((gt_index, pred_index, value))
        total_gt += len(gt_controls)
        total_matched += len(matches)
        iou_sum += sum(value for _, _, value in matches)
        for gt_index, pred_index, _ in matches:
            gt = gt_controls[gt_index]
            pred = pred_controls[pred_index]
            if _truth_category(gt) == pred.get("category"):
                category_correct += 1
            truth_states = _truth_states(gt)
            predicted_states = pred.get("states", {})
            exact = True
            for name in STATE_NAMES:
                equal = bool(truth_states[name]) == bool(predicted_states.get(name, False))
                if equal:
                    state_correct[name] += 1
                else:
                    exact = False
            if exact:
                state_exact += 1
        # Pairwise row co-membership agreement among matched controls.
        pair_rows: list[tuple[int, int, bool]] = []
        row_lookup: dict[str, list[int]] = {}
        for gt_index, gt in enumerate(gt_controls):
            row = _truth_row(gt)
            if row is not None:
                row_lookup.setdefault(row, []).append(gt_index)
        truth_pairs: dict[tuple[int, int], bool] = {}
        for indices in row_lookup.values():
            for first_index, first in enumerate(indices):
                for second in indices[first_index + 1 :]:
                    truth_pairs[(min(first, second), max(first, second))] = True
        match_map = {gt_index: pred_index for gt_index, pred_index, _ in matches}
        for (a, b), same in truth_pairs.items():
            if a not in match_map or b not in match_map:
                continue
            pred_a = pred_controls[match_map[a]]
            pred_b = pred_controls[match_map[b]]
            pair_rows.append((a, b, pred_a.get("row_id") == pred_b.get("row_id")))
        group_pairs_total += len(pair_rows)
        group_pairs_correct += sum(1 for _, _, same in pair_rows if same)
        image_metrics.append(
            {
                "image": image_name,
                "gt": len(gt_controls),
                "detected": len(pred_controls),
                "matched": len(matches),
                "mean_matched_iou": round(
                    sum(value for _, _, value in matches) / len(matches), 6
                )
                if matches
                else 0.0,
            }
        )
    matched = max(1, total_matched)
    metrics = {
        "iou_threshold": iou_threshold,
        "ground_truth_count": total_gt,
        "prediction_count": sum(len(image.get("controls", [])) for image in predictions.values()),
        "matched_count": total_matched,
        "recall_at_iou": round(total_matched / max(1, total_gt), 6),
        "mean_matched_iou": round(iou_sum / matched, 6),
        "category_accuracy": round(category_correct / matched, 6),
        "state_field_accuracy": {
            name: round(state_correct[name] / matched, 6) for name in STATE_NAMES
        },
        "state_exact_accuracy": round(state_exact / matched, 6),
        "row_pair_accuracy": round(group_pairs_correct / max(1, group_pairs_total), 6),
        "row_pair_count": group_pairs_total,
        "images": image_metrics,
    }
    return metrics
