"""Deterministic sample generation, input validation, and disagreement derivation."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from .config import Settings
from .errors import BusinessError

LABELS = ("bird", "butterfly", "moth", "beetle", "spider", "dragonfly")
CLASS_COUNTS = {
    "bird": 128,
    "butterfly": 98,
    "moth": 78,
    "beetle": 58,
    "spider": 34,
    "dragonfly": 4,
}

NUMERIC_FEATURES = (
    "hist_red_mean",
    "hist_green_mean",
    "hist_blue_mean",
    "hist_hue_mean",
    "hist_hue_entropy",
    "hist_saturation_mean",
    "hist_value_mean",
    "texture_contrast",
    "texture_energy",
    "texture_homogeneity",
    "texture_correlation",
    "edge_density",
    "shape_aspect_ratio",
    "shape_solidity",
    "shape_circularity",
    "shape_extent",
    "shape_area_log",
)

METADATA_FIELDS = ("label_source", "station", "device_type")
ANNOTATION_COLUMNS = ("annotation_1", "annotation_2", "annotation_3")
REQUIRED_COLUMNS = (
    "observation_id",
    "uploaded_at",
    *METADATA_FIELDS,
    *NUMERIC_FEATURES,
    *ANNOTATION_COLUMNS,
    "label",
)

CANONICAL_STATIONS = ("north_ridge", "south_marsh", "east_forest", "west_lake")
CANONICAL_SOURCES = ("volunteer", "school", "ngo", "researcher")
CANONICAL_DEVICES = ("smartphone", "dslr", "trapping_camera", "tablet")

_RAW_ALIASES = {
    "station": {
        "north ridge": "north_ridge",
        "north ridge station": "north_ridge",
        "nr 01": "north_ridge",
        "nr 1": "north_ridge",
        "nr01": "north_ridge",
        "south marsh": "south_marsh",
        "south marsh reserve": "south_marsh",
        "sm 02": "south_marsh",
        "sm02": "south_marsh",
        "east forest": "east_forest",
        "east forest plot": "east_forest",
        "ef 03": "east_forest",
        "ef03": "east_forest",
        "west lake": "west_lake",
        "west lake shore": "west_lake",
        "wl 04": "west_lake",
        "wl04": "west_lake",
    },
    "label_source": {
        "volunteer": "volunteer",
        "volunteers": "volunteer",
        "citizen science": "volunteer",
        "citizen scientist": "volunteer",
        "citsci": "volunteer",
        "school": "school",
        "school group": "school",
        "classroom": "school",
        "ngo": "ngo",
        "nonprofit": "ngo",
        "non profit": "ngo",
        "researcher": "researcher",
        "research team": "researcher",
        "university lab": "researcher",
    },
    "device_type": {
        "smartphone": "smartphone",
        "smart phone": "smartphone",
        "phone": "smartphone",
        "mobile phone": "smartphone",
        "dslr": "dslr",
        "digital camera": "dslr",
        "camera": "dslr",
        "trapping camera": "trapping_camera",
        "trail camera": "trapping_camera",
        "camera trap": "trapping_camera",
        "tablet": "tablet",
        "ipad": "tablet",
    },
}

_RAW_ALIAS_LISTS = {
    "station": {
        "north_ridge": ["North Ridge", "north-ridge", "NR-01", "north ridge station"],
        "south_marsh": ["South Marsh", "south_marsh", "SM-02", "south marsh reserve"],
        "east_forest": ["East Forest", "east-forest", "EF-03", "east forest plot"],
        "west_lake": ["West Lake", "west-lake", "WL-04", "west lake shore"],
    },
    "label_source": {
        "volunteer": ["volunteer", "Volunteer", "citizen_science", "CitSci"],
        "school": ["school", "School group", "classroom"],
        "ngo": ["NGO", "nonprofit", "non-profit"],
        "researcher": ["researcher", "university lab", "research-team"],
    },
    "device_type": {
        "smartphone": ["smartphone", "Phone", "mobile-phone"],
        "dslr": ["DSLR", "digital camera", "Camera"],
        "trapping_camera": ["trapping camera", "Trail Camera", "camera-trap"],
        "tablet": ["tablet", "iPad", "Tablet"],
    },
}


def normalize_slug(value: Any) -> str:
    text = str(value).strip().casefold()
    text = text.replace("_", " ").replace("-", " ").replace("/", " ")
    return " ".join(text.split())


def normalize_category(field: str, value: Any) -> str:
    slug = normalize_slug(value)
    if not slug:
        return "other"
    aliases = _RAW_ALIASES.get(field, {})
    if slug in aliases:
        return aliases[slug]
    direct = {normalize_slug(item) for item in aliases.values()}
    if slug in direct:
        return slug
    compact = slug.replace(" ", "")
    for alias, canonical in aliases.items():
        if alias.replace(" ", "") == compact:
            return canonical
    return "other"


def normalize_label(value: Any) -> str:
    return normalize_slug(value)


def _parse_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    text = str(value).strip().casefold()
    if not text:
        return default
    if text in {"1", "true", "yes", "y", "reviewed"}:
        return True
    if text in {"0", "false", "no", "n", "pending"}:
        return False
    return default


def _provided_disagreement(value: Any) -> int:
    text = normalize_slug(value)
    if not text or text in {"none", "no", "0", "false", "clean", "no disagreement"}:
        return 0
    return 1


def derive_disagreement(
    frame: pd.DataFrame,
    annotation_columns: list[str] | None = None,
) -> pd.DataFrame:
    """Add consensus/agreement/conflict columns without using the target label."""

    output = frame.copy()
    annotation_columns = annotation_columns or [
        column for column in output.columns if column.startswith("annotation_")
        and not column.startswith("annotation_agreement")
    ]
    agreement_ratios = []
    consensus_labels = []
    conflict_flags = []
    annotator_counts = []
    tie_flags = []
    disagreement_degrees = []
    record_texts = []

    raw_flag_column = output["disagreement_flag"] if "disagreement_flag" in output else pd.Series("", index=output.index)
    raw_record_column = (
        output["disagreement_record"] if "disagreement_record" in output else pd.Series("", index=output.index)
    )
    for row_index, row in output.iterrows():
        labels = [
            normalize_label(row[column])
            for column in annotation_columns
            if str(row.get(column, "")).strip() and normalize_label(row.get(column, ""))
        ]
        count = len(labels)
        if labels:
            unique, counts = np.unique(labels, return_counts=True)
            best_count = int(counts.max())
            tied = int((counts == best_count).sum() > 1)
            winners = sorted(unique[counts == best_count])
            consensus = winners[0]
            agreement = float(best_count / count)
        else:
            unique = np.array([], dtype=object)
            count = 0
            best_count = 0
            tied = 0
            consensus = normalize_label(row.get("label", ""))
            agreement = 1.0

        has_annotation_conflict = int(len(unique) > 1)
        provided_flag = _provided_disagreement(raw_flag_column.loc[row_index])
        conflict = int(bool(has_annotation_conflict or provided_flag or tied))
        degree = float(np.clip(0.65 * (1.0 - agreement) + 0.35 * conflict, 0.0, 1.0))
        agreement_ratios.append(agreement)
        consensus_labels.append(consensus)
        conflict_flags.append(conflict)
        annotator_counts.append(count)
        tie_flags.append(tied)
        disagreement_degrees.append(degree)

        record = str(raw_record_column.loc[row_index]).strip()
        if not record:
            if tied:
                record = "tie"
            elif has_annotation_conflict:
                record = "minority-labels:" + "|".join(sorted(unique.tolist()))
            elif provided_flag:
                record = "flagged"
            else:
                record = "none"
        record_texts.append(record)

    output["annotation_consensus"] = consensus_labels
    output["annotation_count"] = annotator_counts
    output["annotation_agreement_ratio"] = agreement_ratios
    output["disagreement_flag"] = conflict_flags
    output["disagreement_tie"] = tie_flags
    output["disagreement_degree"] = disagreement_degrees
    output["disagreement_record"] = record_texts

    reviewed = output.get("reviewed", pd.Series("", index=output.index)).map(_parse_bool)
    expert_labels = output.get("expert_label", pd.Series("", index=output.index)).fillna("").astype(str)
    current = []
    for reviewed_value, expert_label, base_label in zip(
        reviewed.tolist(), expert_labels.tolist(), output["label"].tolist()
    ):
        normalized_expert = normalize_label(expert_label)
        current.append(normalized_expert if reviewed_value and normalized_expert else normalize_label(base_label))
    output["reviewed"] = reviewed.astype(int)
    output["expert_label"] = expert_labels.map(normalize_label)
    output["current_label"] = current
    return output


def _validate_columns(frame: pd.DataFrame) -> None:
    missing = [column for column in REQUIRED_COLUMNS if column not in frame.columns]
    if missing:
        raise BusinessError(
            "DATA_002",
            "观测数据缺少必需字段",
            {"missing_columns": missing},
        )


def load_observations(path: str | Path) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Load observations, report bad rows, and retain valid rows."""

    source = Path(path)
    if not source.exists():
        raise BusinessError("DATA_001", "观测数据文件不存在", {"path": str(source)})
    try:
        frame = pd.read_csv(source, dtype=str, keep_default_na=False, encoding="utf-8")
    except Exception as exc:
        raise BusinessError(
            "DATA_001",
            "观测数据文件无法读取",
            {"path": str(source), "detail": str(exc)},
        ) from exc
    frame.columns = [str(column).strip() for column in frame.columns]
    _validate_columns(frame)
    if frame.empty:
        raise BusinessError("DATA_001", "观测数据为空", {"path": str(source)})

    bad_records: list[dict[str, Any]] = []
    valid_rows: list[int] = []
    seen_ids: set[str] = set()
    parsed: list[dict[str, Any]] = []

    for row_index, row in frame.iterrows():
        row_number = int(row_index) + 2
        problems: list[dict[str, Any]] = []
        observation_id = str(row.get("observation_id", "")).strip()
        if not observation_id:
            problems.append({"code": "DATA_101", "field": "observation_id", "message": "观测编号为空"})
        elif observation_id in seen_ids:
            problems.append(
                {
                    "code": "DATA_102",
                    "field": "observation_id",
                    "message": "观测编号重复，保留首次出现记录",
                }
            )

        numeric_values: dict[str, float] = {}
        for column in NUMERIC_FEATURES:
            raw_value = str(row.get(column, "")).strip()
            try:
                value = float(raw_value)
                if not np.isfinite(value):
                    raise ValueError("non-finite")
                numeric_values[column] = value
            except (TypeError, ValueError):
                problems.append(
                    {
                        "code": "DATA_103",
                        "field": column,
                        "message": "数值字段缺失或无法解析",
                        "value": raw_value,
                    }
                )

        base_label = normalize_label(row.get("label", ""))
        if not base_label:
            problems.append({"code": "DATA_104", "field": "label", "message": "类别标签为空"})
        agreed_annotations = [
            normalize_label(row.get(column, ""))
            for column in ANNOTATION_COLUMNS
            if normalize_label(row.get(column, ""))
        ]
        if not agreed_annotations:
            problems.append(
                {
                    "code": "DATA_105",
                    "field": "annotation_1",
                    "message": "至少需要一条志愿者类别标注",
                }
            )
        reviewed = _parse_bool(row.get("reviewed", "0"))
        expert_label = normalize_label(row.get("expert_label", ""))
        if reviewed and not expert_label:
            problems.append(
                {
                    "code": "DATA_106",
                    "field": "expert_label",
                    "message": "已复核记录缺少专家类别",
                }
            )

        if problems:
            bad_records.append(
                {
                    "row_number": row_number,
                    "observation_id": observation_id,
                    "problems": problems,
                }
            )
            if any(problem["code"] == "DATA_102" for problem in problems):
                seen_ids.add(observation_id)
            continue

        seen_ids.add(observation_id)
        valid_rows.append(row_index)
        record = row.to_dict()
        record.update(numeric_values)
        record["observation_id"] = observation_id
        record["label"] = base_label
        record["reviewed"] = int(reviewed)
        record["expert_label"] = expert_label
        for column in METADATA_FIELDS:
            record[column] = normalize_category(column, row.get(column, ""))
        for column in ANNOTATION_COLUMNS:
            record[column] = normalize_label(row.get(column, ""))
        parsed.append(record)

    if not parsed:
        raise BusinessError(
            "DATA_006",
            "没有可用观测记录",
            {"path": str(source), "bad_record_count": len(bad_records)},
            bad_records=bad_records,
        )
    cleaned = pd.DataFrame(parsed)
    cleaned = cleaned.sort_values("observation_id", kind="mergesort").reset_index(drop=True)
    cleaned = derive_disagreement(cleaned, list(ANNOTATION_COLUMNS))
    labels = sorted(cleaned["current_label"].unique().tolist())
    if len(labels) < 2:
        raise BusinessError(
            "DATA_007",
            "可用数据至少需要两个类别",
            {"labels": labels},
            bad_records=bad_records,
        )
    summary = {
        "input_rows": int(len(frame)),
        "valid_rows": int(len(cleaned)),
        "bad_record_count": len(bad_records),
        "bad_records": bad_records,
        "labels": labels,
        "conflict_rows": int(cleaned["disagreement_flag"].sum()),
    }
    return cleaned, summary


def _class_feature_parameters(class_index: int) -> dict[str, float]:
    hue = [0.06, 0.17, 0.29, 0.43, 0.62, 0.79][class_index]
    parameters = {
        "hist_red_mean": 0.52 - 0.05 * class_index,
        "hist_green_mean": 0.38 + 0.035 * class_index,
        "hist_blue_mean": 0.31 + 0.04 * class_index,
        "hist_hue_mean": hue,
        "hist_hue_entropy": 1.75 + 0.12 * class_index,
        "hist_saturation_mean": 0.50 + 0.045 * class_index,
        "hist_value_mean": 0.54 - 0.018 * class_index,
        "texture_contrast": 0.43 + 0.055 * class_index,
        "texture_energy": 0.31 - 0.015 * class_index,
        "texture_homogeneity": 0.57 - 0.025 * class_index,
        "texture_correlation": 0.48 + 0.035 * class_index,
        "edge_density": 0.27 + 0.03 * class_index,
        "shape_aspect_ratio": 1.12 + 0.17 * class_index,
        "shape_solidity": 0.84 - 0.035 * class_index,
        "shape_circularity": 0.69 - 0.045 * class_index,
        "shape_extent": 0.61 + 0.02 * class_index,
        "shape_area_log": 4.10 + 0.22 * class_index,
    }
    return parameters


def generate_observations(settings: Settings, output_path: str | Path) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Generate a deterministic, imbalanced, station-stratified sample."""

    rng = np.random.default_rng(settings.seed)
    desired = int(settings.n_observations)
    base_total = sum(CLASS_COUNTS.values())
    scaled = {label: max(1, int(round(count * desired / base_total))) for label, count in CLASS_COUNTS.items()}
    while sum(scaled.values()) < desired:
        scaled["bird"] += 1
    while sum(scaled.values()) > desired:
        largest = max(scaled, key=lambda item: scaled[item])
        if scaled[largest] <= 1:
            break
        scaled[largest] -= 1

    class_positions = []
    for class_index, label in enumerate(LABELS):
        class_positions.extend([class_index] * scaled[label])
    order = np.arange(len(class_positions), dtype=int)
    order = rng.permutation(order)

    station_choices = np.asarray(CANONICAL_STATIONS, dtype=object)
    source_choices = np.asarray(CANONICAL_SOURCES, dtype=object)
    device_choices = np.asarray(CANONICAL_DEVICES, dtype=object)
    parameter_cache = [_class_feature_parameters(index) for index in range(len(LABELS))]
    noise_scale = np.asarray([0.075, 0.072, 0.070, 0.078, 0.082, 0.080, 0.065, 0.085, 0.080, 0.072, 0.075, 0.078, 0.115, 0.065, 0.075, 0.070, 0.24])
    station_shift = {
        "north_ridge": np.linspace(-0.010, 0.010, len(NUMERIC_FEATURES)),
        "south_marsh": np.linspace(0.008, -0.006, len(NUMERIC_FEATURES)),
        "east_forest": np.linspace(0.004, 0.006, len(NUMERIC_FEATURES)),
        "west_lake": np.linspace(-0.004, -0.004, len(NUMERIC_FEATURES)),
    }

    records: list[dict[str, Any]] = []
    upload_base = np.datetime64("2026-10-01T08:00:00")
    for sequence, shuffled_position in enumerate(order.tolist()):
        class_index = int(class_positions[shuffled_position])
        label = LABELS[class_index]
        station_probability = np.asarray([0.31, 0.27, 0.24, 0.18])
        station_probability = station_probability / station_probability.sum()
        station = str(rng.choice(station_choices, p=station_probability))
        source = str(rng.choice(source_choices, p=np.asarray([0.56, 0.18, 0.15, 0.11])))
        device = str(rng.choice(device_choices, p=np.asarray([0.48, 0.25, 0.17, 0.10])))
        parameters = parameter_cache[class_index]
        station_offset = station_shift[station]
        feature_values: dict[str, float] = {}
        for feature_index, feature in enumerate(NUMERIC_FEATURES):
            value = (
                parameters[feature]
                + station_offset[feature_index]
                + float(rng.normal(0.0, noise_scale[feature_index]))
            )
            if "mean" in feature or feature in {
                "edge_density",
                "shape_solidity",
                "shape_circularity",
                "shape_extent",
            }:
                value = float(np.clip(value, 0.0, 1.0))
            if feature == "shape_area_log":
                value = float(np.clip(value, 1.0, 9.0))
            if feature == "shape_aspect_ratio":
                value = float(np.clip(value, 0.5, 3.9))
            feature_values[feature] = round(value, 6)

        annotator_count = int(rng.integers(2, 5))
        conflict = bool(rng.random() < 0.20)
        annotations = [label] * annotator_count
        if conflict:
            alternate = LABELS[(class_index + int(rng.integers(1, len(LABELS)))) % len(LABELS)]
            if annotator_count in {2, 4}:
                replace_count = annotator_count // 2
            else:
                replace_count = 1
            indices = rng.choice(np.arange(annotator_count), size=replace_count, replace=False)
            for index in indices.tolist():
                annotations[index] = alternate
        if not conflict and rng.random() < 0.03:
            flag_record = "flagged"
        elif conflict:
            flag_record = "tie" if annotations.count(label) == annotator_count - annotations.count(label) else "minority"
        else:
            flag_record = "none"

        padded_annotations = annotations + [""] * (3 - len(annotations))
        station_raw = str(rng.choice(_RAW_ALIAS_LISTS["station"][station]))
        source_raw = str(rng.choice(_RAW_ALIAS_LISTS["label_source"][source]))
        device_raw = str(rng.choice(_RAW_ALIAS_LISTS["device_type"][device]))
        uploaded_at = upload_base + np.timedelta64(sequence * 7, "m")
        record = {
            "observation_id": f"OBS-{sequence + 1:06d}",
            "uploaded_at": pd.Timestamp(uploaded_at).isoformat(),
            "label_source": source_raw,
            "station": station_raw,
            "device_type": device_raw,
            **feature_values,
            "annotation_1": padded_annotations[0],
            "annotation_2": padded_annotations[1],
            "annotation_3": padded_annotations[2],
            "disagreement_flag": int(conflict or flag_record == "flagged"),
            "disagreement_record": flag_record,
            "label": label,
            "ground_truth": label,
            "reviewed": 0,
            "expert_label": "",
        }
        records.append(record)

    frame = pd.DataFrame(records)
    frame = frame.sort_values("observation_id", kind="mergesort").reset_index(drop=True)
    destination = Path(output_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    frame.to_csv(destination, index=False, encoding="utf-8", lineterminator="\n")
    summary = {
        "path": str(destination),
        "seed": settings.seed,
        "rows": int(len(frame)),
        "class_counts": {label: int((frame["label"] == label).sum()) for label in LABELS},
        "station_counts": {
            station: int((frame["station"].map(lambda value: normalize_category("station", value)) == station).sum())
            for station in CANONICAL_STATIONS
        },
        "conflict_rows": int(frame["disagreement_flag"].sum()),
    }
    return frame, summary


def write_demo_reviews(observations: pd.DataFrame, output_path: str | Path, limit: int = 6) -> pd.DataFrame:
    """Write a deterministic review file using the held-out ground truth."""

    if "ground_truth" not in observations.columns:
        raise BusinessError(
            "DATA_008",
            "样本缺少 ground_truth，无法生成演示复核文件",
        )
    candidates = observations[observations["disagreement_flag"] == 1].copy()
    candidates = candidates.sort_values("observation_id", kind="mergesort").head(limit)
    if candidates.empty:
        candidates = observations.sort_values("observation_id", kind="mergesort").head(limit)
    reviews = pd.DataFrame(
        {
            "observation_id": candidates["observation_id"].to_numpy(),
            "expert_label": candidates["ground_truth"].to_numpy(),
            "reviewer": ["expert-demo"] * len(candidates),
            "notes": ["demo conflict adjudication"] * len(candidates),
        }
    )
    destination = Path(output_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    reviews.to_csv(destination, index=False, encoding="utf-8", lineterminator="\n")
    return reviews


def load_reviews(path: str | Path) -> tuple[pd.DataFrame, list[dict[str, Any]]]:
    source = Path(path)
    if not source.exists():
        raise BusinessError("REV_001", "复核文件不存在", {"path": str(source)})
    try:
        frame = pd.read_csv(source, dtype=str, keep_default_na=False, encoding="utf-8")
    except Exception as exc:
        raise BusinessError(
            "REV_001",
            "复核文件无法读取",
            {"path": str(source), "detail": str(exc)},
        ) from exc
    frame.columns = [str(column).strip() for column in frame.columns]
    missing = [column for column in ("observation_id", "expert_label") if column not in frame.columns]
    if missing:
        raise BusinessError("REV_002", "复核文件缺少必需字段", {"missing_columns": missing})
    accepted: list[dict[str, Any]] = []
    bad_records: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row_index, row in frame.iterrows():
        problems = []
        observation_id = str(row.get("observation_id", "")).strip()
        expert_label = normalize_label(row.get("expert_label", ""))
        if not observation_id:
            problems.append({"code": "REV_101", "field": "observation_id", "message": "复核观测编号为空"})
        if not expert_label:
            problems.append({"code": "REV_102", "field": "expert_label", "message": "专家类别为空"})
        if observation_id and observation_id in seen:
            problems.append(
                {
                    "code": "REV_103",
                    "field": "observation_id",
                    "message": "同一观测重复复核，保留首次记录",
                }
            )
        if problems:
            bad_records.append(
                {
                    "row_number": int(row_index) + 2,
                    "observation_id": observation_id,
                    "problems": problems,
                }
            )
            if any(problem["code"] == "REV_103" for problem in problems):
                seen.add(observation_id)
            continue
        seen.add(observation_id)
        corrections: dict[str, Any] = {}
        for field in METADATA_FIELDS:
            value = str(row.get(field, "")).strip()
            if value:
                corrections[field] = normalize_category(field, value)
        for field in NUMERIC_FEATURES:
            value = str(row.get(field, "")).strip()
            if not value:
                continue
            try:
                numeric_value = float(value)
                if not np.isfinite(numeric_value):
                    raise ValueError("non-finite")
                corrections[field] = numeric_value
            except ValueError:
                problems.append(
                    {
                        "code": "REV_104",
                        "field": field,
                        "message": "复核中的修正数值无法解析",
                        "value": value,
                    }
                )
        if problems:
            bad_records.append(
                {
                    "row_number": int(row_index) + 2,
                    "observation_id": observation_id,
                    "problems": problems,
                }
            )
            continue
        accepted.append(
            {
                "observation_id": observation_id,
                "expert_label": expert_label,
                "reviewer": str(row.get("reviewer", "expert")).strip() or "expert",
                "notes": str(row.get("notes", "")).strip(),
                "corrections": corrections,
            }
        )
    if not accepted:
        raise BusinessError(
            "REV_004",
            "没有可用复核记录",
            {"path": str(source), "bad_record_count": len(bad_records)},
            bad_records=bad_records,
        )
    return pd.DataFrame(accepted), bad_records

