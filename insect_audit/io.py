"""Input loading and strict record-level validation."""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any, Iterable

from .models import Box, Dataset, HistoryRecord, Photo


ANOMALY_CODES = {
    "E_DATASET": "数据集级错误",
    "E_PHOTO_META": "照片元数据非法",
    "E_PHOTO_DUPLICATE": "照片编号重复",
    "E_PHOTO_MISSING": "照片编号不存在",
    "E_ANNOTATOR_MISSING": "标注者缺失或不在名册",
    "E_BATCH_MISMATCH": "批次编号不一致",
    "E_RECORD_TYPE": "标注记录结构非法",
    "E_BOX_ID": "框编号缺失或重复",
    "E_BOX_TYPE": "框字段类型非法",
    "E_BOX_COORD": "框坐标非法",
    "E_BOX_OUT_OF_BOUNDS": "框超出照片边界",
    "E_BOX_AREA": "框面积为零或方向错误",
    "E_LABEL_UNKNOWN": "类别标签不在目录",
    "E_HISTORY_RECORD": "历史记录非法",
}


class DatasetLoadError(RuntimeError):
    """Raised when required dataset files cannot be read."""


def _canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _read_json(path: Path) -> Any:
    try:
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError as exc:
        raise DatasetLoadError(f"文件不存在: {path}") from exc
    except json.JSONDecodeError as exc:
        raise DatasetLoadError(f"JSON 解析失败: {path}:{exc.lineno}:{exc.colno}: {exc.msg}") from exc


def _as_list(value: Any, key_names: tuple[str, ...]) -> list[Any]:
    if isinstance(value, list):
        return list(value)
    if isinstance(value, dict):
        for key in key_names:
            candidate = value.get(key)
            if isinstance(candidate, list):
                return list(candidate)
    return []


def _first_present(mapping: dict[str, Any], names: tuple[str, ...]) -> Any:
    for name in names:
        if name in mapping:
            return mapping[name]
    return None


def _string_id(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    return None


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    result = float(value)
    if not math.isfinite(result):
        return None
    return result


def _class_names(raw: Any) -> list[str]:
    if isinstance(raw, list):
        values = raw
    elif isinstance(raw, dict):
        values = (
            raw.get("classes")
            or raw.get("class_catalog")
            or raw.get("labels")
            or raw.get("items")
            or []
        )
    else:
        values = []
    names: list[str] = []
    for item in values if isinstance(values, list) else []:
        if isinstance(item, str):
            name = item.strip()
        elif isinstance(item, dict):
            name = _string_id(
                _first_present(item, ("name", "label", "class_label", "class_id", "id"))
            )
        else:
            name = None
        if name and name not in names:
            names.append(name)
    return names


def _annotator_names(raw: Any) -> list[str]:
    if isinstance(raw, dict):
        values = raw.get("annotators") or raw.get("volunteers") or []
    else:
        values = raw
    result: list[str] = []
    for item in values if isinstance(values, list) else []:
        if isinstance(item, str):
            name = item.strip()
        elif isinstance(item, dict):
            name = _string_id(
                _first_present(item, ("annotator_id", "volunteer_id", "id", "name"))
            )
        else:
            name = None
        if name and name not in result:
            result.append(name)
    return result


def _photo_records(raw: Any) -> list[Any]:
    return _as_list(raw, ("photos", "records", "items", "images"))


def _annotation_records(raw: Any) -> tuple[list[Any], list[str], str | None]:
    annotators: list[str] = []
    batch_id: str | None = None
    if isinstance(raw, dict):
        annotators = _annotator_names(raw)
        batch_id = _string_id(raw.get("batch_id"))
        records = _as_list(raw, ("annotations", "records", "items"))
        if records:
            return records, annotators, batch_id
    if isinstance(raw, list):
        return list(raw), annotators, batch_id
    return [], annotators, batch_id


def _history_records(raw: Any) -> list[Any]:
    if isinstance(raw, list):
        return list(raw)
    if isinstance(raw, dict):
        records = _as_list(raw, ("history", "records", "items", "annotators"))
        if records:
            return records
        # Mapping form: {"volunteer": {...}}
        result: list[dict[str, Any]] = []
        for key, value in raw.items():
            if isinstance(value, dict):
                result.append({"annotator_id": key, **value})
        return result
    return []


def _load_optional_json(path: Path) -> Any:
    if not path.exists():
        return None
    return _read_json(path)


def _find_input_file(input_dir: Path, names: Iterable[str]) -> Path | None:
    for name in names:
        candidate = input_dir / name
        if candidate.exists():
            return candidate
    return None


def _load_sections(input_dir: Path) -> tuple[Any, Any, Any, Any, dict[str, str], dict[str, Any]]:
    source_paths: dict[str, str] = {}
    manifest: dict[str, Any] = {}
    combined_path = _find_input_file(input_dir, ("dataset.json", "input.json"))
    if combined_path is not None:
        combined = _read_json(combined_path)
        if not isinstance(combined, dict):
            raise DatasetLoadError(f"合并数据集必须是 JSON 对象: {combined_path}")
        source_paths["combined"] = str(combined_path)
        manifest = combined
        classes_raw = combined.get("class_catalog") or combined.get("classes")
        photos_raw = combined.get("photos") or combined.get("metadata")
        annotations_raw = combined.get("annotations") or combined.get("annotation_records")
        history_raw = combined.get("history") or combined.get("annotator_history")
        return classes_raw, photos_raw, annotations_raw, history_raw, source_paths, manifest

    manifest_path = _find_input_file(input_dir, ("manifest.json", "batch.json"))
    if manifest_path is not None:
        value = _read_json(manifest_path)
        if isinstance(value, dict):
            manifest = value
            source_paths["manifest"] = str(manifest_path)
            files = value.get("files") if isinstance(value.get("files"), dict) else {}
            for key, section in (
                ("classes", "class_catalog"),
                ("photos", "photos"),
                ("annotations", "annotations"),
                ("history", "history"),
            ):
                if key in files and isinstance(files[key], str):
                    source_paths[f"{section}_override"] = files[key]

    def pick(override_key: str, names: tuple[str, ...], raw_manifest_keys: tuple[str, ...]) -> Any:
        override = source_paths.get(override_key)
        if override:
            return _read_json(input_dir / override)
        for key in raw_manifest_keys:
            if key in manifest:
                return manifest[key]
        path = _find_input_file(input_dir, names)
        if path is None:
            return None
        return _read_json(path)

    classes_raw = pick(
        "class_catalog_override",
        ("class_catalog.json", "classes.json", "taxa.json"),
        ("class_catalog", "classes"),
    )
    photos_raw = pick(
        "photos_override",
        ("photos.json", "photo_metadata.json", "metadata.json"),
        ("photos",),
    )
    annotations_raw = pick(
        "annotations_override",
        ("annotations.json", "annotation_records.json", "labels.json"),
        ("annotations", "annotation_records"),
    )
    history_raw = pick(
        "history_override",
        ("history.json", "annotator_history.json"),
        ("history", "annotator_history"),
    )
    return classes_raw, photos_raw, annotations_raw, history_raw, source_paths, manifest


def _anomaly(
    code: str,
    message: str,
    *,
    photo_id: str | None = None,
    annotator_id: str | None = None,
    box_id: str | None = None,
    record_id: str | None = None,
    field: str | None = None,
) -> dict[str, Any]:
    return {
        "code": code,
        "message": message,
        "photo_id": photo_id,
        "annotator_id": annotator_id,
        "box_id": box_id,
        "record_id": record_id,
        "field": field,
    }


def load_dataset(input_dir: str | Path) -> Dataset:
    """Load JSON input files and reject invalid annotation boxes individually."""

    root = Path(input_dir).resolve()
    classes_raw, photos_raw, annotations_raw, history_raw, source_paths, manifest = _load_sections(root)
    anomalies: list[dict[str, Any]] = []
    classes = _class_names(classes_raw)
    if not classes:
        raise DatasetLoadError("类别目录为空或缺失（class_catalog.json / dataset.json）")
    if photos_raw is None:
        raise DatasetLoadError("照片元数据缺失（photos.json / dataset.json）")
    if annotations_raw is None:
        raise DatasetLoadError("标注记录缺失（annotations.json / dataset.json）")

    photos: dict[str, Photo] = {}
    photo_batch_ids: set[str] = set()
    photo_records = _photo_records(photos_raw)
    if not photo_records:
        raise DatasetLoadError("照片元数据中没有可用照片记录")
    for index, raw in enumerate(photo_records):
        if not isinstance(raw, dict):
            anomalies.append(
                _anomaly(
                    "E_PHOTO_META",
                    f"照片记录 {index} 不是 JSON 对象",
                )
            )
            continue
        photo_id = _string_id(_first_present(raw, ("photo_id", "image_id", "id")))
        if not photo_id:
            anomalies.append(
                _anomaly("E_PHOTO_META", f"照片记录 {index} 缺少 photo_id", field="photo_id")
            )
            continue
        if photo_id in photos:
            anomalies.append(
                _anomaly("E_PHOTO_DUPLICATE", "照片编号重复，仅保留首次记录", photo_id=photo_id)
            )
            continue
        width = _number(_first_present(raw, ("width", "image_width", "w")))
        height = _number(_first_present(raw, ("height", "image_height", "h")))
        if width is None or height is None or width <= 0 or height <= 0:
            anomalies.append(
                _anomaly(
                    "E_PHOTO_META",
                    "照片宽高必须为正的有限数值",
                    photo_id=photo_id,
                    field="width/height",
                )
            )
            continue
        probs_raw = _first_present(
            raw, ("appearance_probabilities", "class_probabilities", "appearance_scores")
        )
        probs: dict[str, float] = {}
        if probs_raw is not None:
            if not isinstance(probs_raw, dict):
                anomalies.append(
                    _anomaly(
                        "E_PHOTO_META",
                        "appearance_probabilities 必须是类别到概率的对象",
                        photo_id=photo_id,
                        field="appearance_probabilities",
                    )
                )
                continue
            valid_probs = True
            for label, value in probs_raw.items():
                numeric = _number(value)
                if not isinstance(label, str) or numeric is None or numeric < 0:
                    valid_probs = False
                    break
                probs[label] = numeric
            if not valid_probs or sum(probs.values()) <= 0:
                anomalies.append(
                    _anomaly(
                        "E_PHOTO_META",
                        "外观类别概率必须是非负有限数值且总和大于零",
                        photo_id=photo_id,
                        field="appearance_probabilities",
                    )
                )
                continue
        uncertainty_raw = _first_present(raw, ("appearance_uncertainty", "image_uncertainty"))
        uncertainty: float | None = None
        if uncertainty_raw is not None:
            uncertainty = _number(uncertainty_raw)
            if uncertainty is None or not 0.0 <= uncertainty <= 1.0:
                anomalies.append(
                    _anomaly(
                        "E_PHOTO_META",
                        "appearance_uncertainty 必须是 [0,1] 内的数值",
                        photo_id=photo_id,
                        field="appearance_uncertainty",
                    )
                )
                continue
        batch_id = _string_id(raw.get("batch_id"))
        if batch_id:
            photo_batch_ids.add(batch_id)
        metadata = {
            key: value
            for key, value in raw.items()
            if key
            not in {
                "photo_id",
                "image_id",
                "id",
                "width",
                "image_width",
                "w",
                "height",
                "image_height",
                "h",
                "image_path",
                "path",
                "captured_at",
                "appearance_probabilities",
                "class_probabilities",
                "appearance_scores",
                "appearance_uncertainty",
                "image_uncertainty",
            }
        }
        photos[photo_id] = Photo(
            photo_id=photo_id,
            width=width,
            height=height,
            image_path=_string_id(_first_present(raw, ("image_path", "path", "file"))),
            captured_at=_string_id(_first_present(raw, ("captured_at", "timestamp", "shot_at"))),
            appearance_probabilities=dict(sorted(probs.items())),
            appearance_uncertainty=uncertainty,
            metadata=metadata,
        )

    records, declared_from_annotations, annotation_batch_id = _annotation_records(annotations_raw)
    history_raw_records = _history_records(history_raw)
    declared_annotators = _annotator_names(manifest)
    if not declared_annotators:
        declared_annotators = _annotator_names(photos_raw)
    declared_annotators = sorted(set(declared_annotators) | set(declared_from_annotations))

    batch_candidates: list[str] = []
    for value in (
        _string_id(manifest.get("batch_id")) if isinstance(manifest, dict) else None,
        _string_id(photos_raw.get("batch_id")) if isinstance(photos_raw, dict) else None,
        annotation_batch_id,
    ):
        if value:
            batch_candidates.append(value)
    batch_candidates.extend(sorted(photo_batch_ids))
    batch_id = batch_candidates[0] if batch_candidates else root.name
    for candidate in batch_candidates[1:]:
        if candidate != batch_id:
            anomalies.append(
                _anomaly(
                    "E_BATCH_MISMATCH",
                    f"批次编号不一致: {candidate} != {batch_id}",
                    field="batch_id",
                )
            )
            break

    history: dict[str, HistoryRecord] = {}
    for index, raw in enumerate(history_raw_records):
        if not isinstance(raw, dict):
            anomalies.append(
                _anomaly("E_HISTORY_RECORD", f"历史记录 {index} 不是 JSON 对象")
            )
            continue
        annotator_id = _string_id(
            _first_present(raw, ("annotator_id", "volunteer_id", "id", "name"))
        )
        if not annotator_id:
            anomalies.append(
                _anomaly("E_HISTORY_RECORD", f"历史记录 {index} 缺少标注者编号")
            )
            continue
        values: list[int] = []
        valid = True
        for key in ("reviewed_boxes", "matched_boxes", "accepted_as_baseline", "isolated_boxes"):
            raw_value = raw.get(key, 0)
            if isinstance(raw_value, bool) or not isinstance(raw_value, int) or raw_value < 0:
                valid = False
                values = []
                break
            values.append(raw_value)
        if not valid:
            anomalies.append(
                _anomaly(
                    "E_HISTORY_RECORD",
                    f"历史记录 {index} 的计数字段必须是非负整数",
                    annotator_id=annotator_id,
                )
            )
            continue
        reviewed, matched, accepted, isolated = values
        if matched > reviewed:
            anomalies.append(
                _anomaly(
                    "E_HISTORY_RECORD",
                    "历史 matched_boxes 不得大于 reviewed_boxes",
                    annotator_id=annotator_id,
                )
            )
            continue
        previous = history.get(annotator_id)
        if previous is None:
            history[annotator_id] = HistoryRecord(
                annotator_id=annotator_id,
                reviewed_boxes=reviewed,
                matched_boxes=matched,
                accepted_as_baseline=accepted,
                isolated_boxes=isolated,
            )
        else:
            history[annotator_id] = HistoryRecord(
                annotator_id=annotator_id,
                reviewed_boxes=previous.reviewed_boxes + reviewed,
                matched_boxes=previous.matched_boxes + matched,
                accepted_as_baseline=previous.accepted_as_baseline + accepted,
                isolated_boxes=previous.isolated_boxes + isolated,
            )
    declared_annotators = sorted(set(declared_annotators) | set(history))

    valid_box_ids: set[str] = set()
    boxes_by_photo: dict[str, list[Box]] = {}
    valid_annotators_by_photo: dict[str, list[str]] = {}
    loaded_annotator_ids: set[str] = set()
    loaded_annotators: set[str] = set()
    ordinal = 0
    for record_index, record in enumerate(records):
        ordinal += 1
        if not isinstance(record, dict):
            anomalies.append(
                _anomaly(
                    "E_RECORD_TYPE",
                    f"标注记录 {record_index} 不是 JSON 对象",
                )
            )
            continue
        record_id = _string_id(_first_present(record, ("record_id", "annotation_id", "id")))
        photo_id = _string_id(_first_present(record, ("photo_id", "image_id", "photo")))
        annotator_id = _string_id(
            _first_present(record, ("annotator_id", "volunteer_id", "annotator"))
        )
        record_batch_id = _string_id(record.get("batch_id"))
        boxes_raw = record.get("boxes")
        if boxes_raw is None and any(
            key in record for key in ("box_id", "id", "x1", "left", "bbox")
        ):
            boxes_raw = [record]
        if not isinstance(boxes_raw, list):
            anomalies.append(
                _anomaly(
                    "E_RECORD_TYPE",
                    "标注记录必须包含 boxes 数组",
                    photo_id=photo_id,
                    annotator_id=annotator_id,
                    record_id=record_id,
                )
            )
            continue
        if record_batch_id and record_batch_id != batch_id:
            anomalies.append(
                _anomaly(
                    "E_BATCH_MISMATCH",
                    f"标注批次 {record_batch_id} 与数据集批次 {batch_id} 不一致",
                    photo_id=photo_id,
                    annotator_id=annotator_id,
                    record_id=record_id,
                    field="batch_id",
                )
            )
            continue
        for box_index, box_raw in enumerate(boxes_raw):
            ordinal += 1
            if not isinstance(box_raw, dict):
                anomalies.append(
                    _anomaly(
                        "E_BOX_TYPE",
                        f"记录 {record_index} 的第 {box_index} 个框不是对象",
                        photo_id=photo_id,
                        annotator_id=annotator_id,
                        record_id=record_id,
                    )
                )
                continue
            box_id = _string_id(_first_present(box_raw, ("box_id", "annotation_box_id", "id")))
            box_photo_id = _string_id(
                _first_present(box_raw, ("photo_id", "image_id", "photo"))
            ) or photo_id
            box_annotator_id = _string_id(
                _first_present(box_raw, ("annotator_id", "volunteer_id", "annotator"))
            ) or annotator_id
            box_record_id = _string_id(box_raw.get("record_id")) or record_id
            if not box_id:
                anomalies.append(
                    _anomaly(
                        "E_BOX_ID",
                        "框缺少非空 box_id",
                        photo_id=box_photo_id,
                        annotator_id=box_annotator_id,
                        record_id=box_record_id,
                    )
                )
                continue
            if not box_photo_id:
                anomalies.append(
                    _anomaly(
                        "E_BOX_TYPE",
                        "框缺少 photo_id",
                        box_id=box_id,
                        annotator_id=box_annotator_id,
                        record_id=box_record_id,
                    )
                )
                continue
            if box_photo_id not in photos:
                anomalies.append(
                    _anomaly(
                        "E_PHOTO_MISSING",
                        "框引用的照片不在照片元数据中",
                        photo_id=box_photo_id,
                        annotator_id=box_annotator_id,
                        box_id=box_id,
                        record_id=box_record_id,
                    )
                )
                continue
            if not box_annotator_id:
                anomalies.append(
                    _anomaly(
                        "E_ANNOTATOR_MISSING",
                        "框缺少标注者编号",
                        photo_id=box_photo_id,
                        box_id=box_id,
                        record_id=box_record_id,
                    )
                )
                continue
            if declared_annotators and box_annotator_id not in declared_annotators:
                anomalies.append(
                    _anomaly(
                        "E_ANNOTATOR_MISSING",
                        "标注者不在本批次名册中",
                        photo_id=box_photo_id,
                        annotator_id=box_annotator_id,
                        box_id=box_id,
                        record_id=box_record_id,
                    )
                )
                continue
            if box_id in valid_box_ids:
                anomalies.append(
                    _anomaly(
                        "E_BOX_ID",
                        "框编号在数据集中重复",
                        photo_id=box_photo_id,
                        annotator_id=box_annotator_id,
                        box_id=box_id,
                        record_id=box_record_id,
                    )
                )
                continue
            coordinates: dict[str, float | None] = {}
            for target, names in (
                ("x1", ("x1", "left", "xmin")),
                ("y1", ("y1", "top", "ymin")),
                ("x2", ("x2", "right", "xmax")),
                ("y2", ("y2", "bottom", "ymax")),
            ):
                coordinates[target] = _number(_first_present(box_raw, names))
            bbox_raw = box_raw.get("bbox")
            if all(value is None for value in coordinates.values()) and isinstance(bbox_raw, list):
                if len(bbox_raw) == 4:
                    parsed = [_number(value) for value in bbox_raw]
                    coordinates["x1"], coordinates["y1"], coordinates["x2"], coordinates["y2"] = parsed
            if any(value is None for value in coordinates.values()):
                anomalies.append(
                    _anomaly(
                        "E_BOX_TYPE",
                        "框坐标必须提供 x1/y1/x2/y2 四个有限数值",
                        photo_id=box_photo_id,
                        annotator_id=box_annotator_id,
                        box_id=box_id,
                        record_id=box_record_id,
                        field="x1/y1/x2/y2",
                    )
                )
                continue
            x1 = float(coordinates["x1"])
            y1 = float(coordinates["y1"])
            x2 = float(coordinates["x2"])
            y2 = float(coordinates["y2"])
            photo = photos[box_photo_id]
            if x1 < 0 or y1 < 0 or x2 > photo.width or y2 > photo.height:
                anomalies.append(
                    _anomaly(
                        "E_BOX_OUT_OF_BOUNDS",
                        f"框 ({x1:g},{y1:g},{x2:g},{y2:g}) 超出照片 "
                        f"{photo.width:g}x{photo.height:g}",
                        photo_id=box_photo_id,
                        annotator_id=box_annotator_id,
                        box_id=box_id,
                        record_id=box_record_id,
                    )
                )
                continue
            if x1 >= x2 or y1 >= y2:
                anomalies.append(
                    _anomaly(
                        "E_BOX_AREA",
                        "框必须满足 x1<x2 且 y1<y2",
                        photo_id=box_photo_id,
                        annotator_id=box_annotator_id,
                        box_id=box_id,
                        record_id=box_record_id,
                    )
                )
                continue
            label = _string_id(
                _first_present(box_raw, ("label", "category", "class_label", "class"))
            )
            if not label or label not in classes:
                anomalies.append(
                    _anomaly(
                        "E_LABEL_UNKNOWN",
                        f"类别标签 {label!r} 不在当前类群目录内",
                        photo_id=box_photo_id,
                        annotator_id=box_annotator_id,
                        box_id=box_id,
                        record_id=box_record_id,
                        field="label",
                    )
                )
                continue
            box = Box(
                box_id=box_id,
                photo_id=box_photo_id,
                annotator_id=box_annotator_id,
                label=label,
                x1=x1,
                y1=y1,
                x2=x2,
                y2=y2,
                record_id=box_record_id,
            )
            valid_box_ids.add(box_id)
            boxes_by_photo.setdefault(box_photo_id, []).append(box)
            loaded_annotators.add(box_annotator_id)
            loaded_annotator_ids.add(box_annotator_id)
            valid_annotators_by_photo.setdefault(box_photo_id, [])
            if box_annotator_id not in valid_annotators_by_photo[box_photo_id]:
                valid_annotators_by_photo[box_photo_id].append(box_annotator_id)
        if not boxes_raw:
            if not photo_id or photo_id not in photos:
                anomalies.append(
                    _anomaly(
                        "E_PHOTO_MISSING",
                        "空框标注记录引用的照片不存在",
                        photo_id=photo_id,
                        annotator_id=annotator_id,
                        record_id=record_id,
                    )
                )
            elif not annotator_id:
                anomalies.append(
                    _anomaly(
                        "E_ANNOTATOR_MISSING",
                        "空框标注记录缺少标注者编号",
                        photo_id=photo_id,
                        record_id=record_id,
                    )
                )
            elif declared_annotators and annotator_id not in declared_annotators:
                anomalies.append(
                    _anomaly(
                        "E_ANNOTATOR_MISSING",
                        "空框标注记录的标注者不在本批次名册中",
                        photo_id=photo_id,
                        annotator_id=annotator_id,
                        record_id=record_id,
                    )
                )
            else:
                loaded_annotator_ids.add(annotator_id)
                valid_annotators_by_photo.setdefault(photo_id, [])
                if annotator_id not in valid_annotators_by_photo[photo_id]:
                    valid_annotators_by_photo[photo_id].append(annotator_id)

    for photo_id in boxes_by_photo:
        boxes_by_photo[photo_id].sort(
            key=lambda box: (box.annotator_id, box.label, box.box_id)
        )
    for photo_id in valid_annotators_by_photo:
        valid_annotators_by_photo[photo_id] = sorted(
            set(valid_annotators_by_photo[photo_id])
        )

    for index, anomaly in enumerate(anomalies, start=1):
        anomaly["ordinal"] = index
        anomaly["description"] = ANOMALY_CODES.get(anomaly["code"], "未知错误")
    declared_annotators = sorted(set(declared_annotators) | loaded_annotators)
    return Dataset(
        batch_id=batch_id,
        classes=tuple(classes),
        declared_annotators=tuple(declared_annotators),
        photos=photos,
        boxes_by_photo=boxes_by_photo,
        valid_annotators_by_photo=valid_annotators_by_photo,
        loaded_annotator_ids=tuple(sorted(loaded_annotator_ids)),
        history=history,
        anomalies=anomalies,
        source_paths=source_paths,
        manifest=manifest,
    )


def dataset_digest(dataset: Dataset) -> str:
    """Stable digest of every field that contributes to an analysis run."""

    payload = {
        "batch_id": dataset.batch_id,
        "classes": list(dataset.classes),
        "declared_annotators": list(dataset.declared_annotators),
        "photos": {
            photo_id: {
                "width": photo.width,
                "height": photo.height,
                "image_path": photo.image_path,
                "captured_at": photo.captured_at,
                "appearance_probabilities": dict(photo.appearance_probabilities),
                "appearance_uncertainty": photo.appearance_uncertainty,
                "metadata": photo.metadata,
            }
            for photo_id, photo in sorted(dataset.photos.items())
        },
        "boxes": [
            box.as_dict()
            for box in sorted(
                dataset.boxes,
                key=lambda item: (
                    item.photo_id,
                    item.annotator_id,
                    item.box_id,
                    item.label,
                ),
            )
        ],
        "history": {
            annotator_id: record.as_dict()
            for annotator_id, record in sorted(dataset.history.items())
        },
        "anomalies": dataset.anomalies,
    }
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()
