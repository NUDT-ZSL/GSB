"""批次档案与分级清单的持久化、读取与表格导出。

每个批号写出独立的 ``output/archives/<batch_id>.json``，
内含可复算的 B 样条系数、统一网格平滑值、原始曲线、形态特征、
距离与通道分量、逐批分数、队列阈值/密度参数、归因证据与分级依据。
"""
from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any, Iterable

from . import config as C


def write_json(path: Path, obj: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False)
    path.write_text(text + "\n", encoding="utf-8")


def load_json(path: Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def archive_path_for(batch_id: str, archive_dir: Path = C.ARCHIVE_DIR) -> Path:
    return Path(archive_dir) / f"{batch_id}.json"


def write_batch_archive(record: dict[str, Any], archive_dir: Path = C.ARCHIVE_DIR) -> Path:
    path = archive_path_for(record["batch_id"], archive_dir)
    write_json(path, record)
    return path


def load_batch_archive(batch_id: str, archive_dir: Path = C.ARCHIVE_DIR) -> dict[str, Any]:
    return load_json(archive_path_for(batch_id, archive_dir))


def _fmt(value: Any, digits: int = 6) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, str)):
        return str(value)
    try:
        return f"{float(value):.{digits}f}"
    except (TypeError, ValueError):
        return str(value)


FEATURES_COLUMNS = [
    ("batch_id", "批号"),
    ("grade", "质量等级"),
    ("is_anomaly", "判定异常"),
    ("anomaly_score", "异常分数"),
    ("score_over_threshold", "分数/阈值"),
    ("morph_distance_weighted", "加权形态距离"),
    ("baseline_channel_distance", "基线通道距离"),
    ("peak_channel_distance", "峰形通道距离"),
    ("peak_t_min", "峰位(min)"),
    ("peak_y_ru", "峰高(RU)"),
    ("fwhm_min", "FWHM(min)"),
    ("fwhm_left_min", "左半宽(min)"),
    ("fwhm_right_min", "右半宽(min)"),
    ("fwhm_asym_ratio", "半高宽不对称比"),
    ("fwhm_ratio_vs_standard", "FWHM/标准"),
    ("rise_slope_abs_ru_per_min", "上升斜率绝对值"),
    ("fall_slope_abs_ru_per_min", "下降斜率绝对值"),
    ("n_candidate_records", "候选峰记录数"),
    ("n_secondary_peaks", "次级候选峰数"),
    ("shoulder_position_min", "肩峰位置(min)"),
    ("shoulder_index", "肩峰指数"),
    ("baseline_dev_left_ru", "左端基线偏差"),
    ("baseline_dev_right_ru", "右端基线偏差"),
    ("edge_slope_deviation_ru_per_min", "边缘斜率偏差"),
    ("baseline_dev_max_ru", "基线端偏差最大值"),
    ("attributed_categories", "归因类别"),
]


def _row_from_record(record: dict[str, Any]) -> dict[str, Any]:
    feat = record["morphological_features"]
    dist = record["shape_distance"]
    det = record["detection"]["per_batch"]
    grade = record["grading"]
    attr = record["attribution"]
    fwhm_ratio = grade["boundary_values"]["fwhm_ratio"]
    shoulder_pos = None
    for ev in attr.get("evidence_index", []):
        if ev["category"] == C.CATEGORY_SHOULDER:
            shoulder_pos = ev["structured_evidence"].get("shoulder_position_min")
            break
    return {
        "batch_id": record["batch_id"],
        "grade": grade["grade"],
        "is_anomaly": det["is_anomaly"],
        "anomaly_score": det["anomaly_score"],
        "score_over_threshold": det.get("score_over_threshold"),
        "morph_distance_weighted": dist["morph_distance_weighted"],
        "baseline_channel_distance": dist["baseline_channel_distance"],
        "peak_channel_distance": dist["peak_channel_distance"],
        "peak_t_min": feat["peak_t_min"],
        "peak_y_ru": feat["peak_y_ru"],
        "fwhm_min": feat["fwhm_min"],
        "fwhm_left_min": feat["fwhm_left_min"],
        "fwhm_right_min": feat["fwhm_right_min"],
        "fwhm_asym_ratio": feat["fwhm_asym_ratio"],
        "fwhm_ratio_vs_standard": fwhm_ratio,
        "rise_slope_abs_ru_per_min": feat["rise_slope_abs_ru_per_min"],
        "fall_slope_abs_ru_per_min": feat["fall_slope_abs_ru_per_min"],
        "n_candidate_records": len(feat["candidate_peaks"]),
        "n_secondary_peaks": feat["n_secondary_peaks"],
        "shoulder_position_min": shoulder_pos,
        "shoulder_index": feat["shoulder_index"],
        "baseline_dev_left_ru": dist["baseline_deviation_left_ru"],
        "baseline_dev_right_ru": dist["baseline_deviation_right_ru"],
        "edge_slope_deviation_ru_per_min": dist["edge_slope_deviation_ru_per_min"],
        "baseline_dev_max_ru": grade["boundary_values"]["baseline_dev_max_ru"],
        "attributed_categories": ";".join(attr["categories"]),
    }


def write_features_csv(records: list[dict[str, Any]], path: Path = C.FEATURES_CSV) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = [_row_from_record(r) for r in records]
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow([label for _, label in FEATURES_COLUMNS])
        for row in rows:
            writer.writerow([_fmt(row.get(key)) for key, _ in FEATURES_COLUMNS])


GRADING_COLUMNS = [
    ("batch_id", "批号"),
    ("grade", "质量等级"),
    ("anomaly_score", "异常分数"),
    ("threshold", "自适应阈值"),
    ("morph_distance_weighted", "形态距离"),
    ("peak_t_min", "峰位(min)"),
    ("fwhm_min", "FWHM(min)"),
    ("fwhm_ratio", "FWHM/标准"),
    ("baseline_dev_max_ru", "基线端偏差(RU)"),
    ("key_features", "关键特征值"),
    ("attribution_conclusion", "归因结论"),
]


def write_grading_csv(records: list[dict[str, Any]], path: Path = C.GRADING_CSV) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow([label for _, label in GRADING_COLUMNS])
        for record in records:
            feat = record["morphological_features"]
            dist = record["shape_distance"]
            det = record["detection"]["per_batch"]
            cohort = record["detection"]["cohort"]
            grade = record["grading"]
            attr = record["attribution"]
            key_features = (
                f"峰位 {feat['peak_t_min']:.2f} min；FWHM {feat['fwhm_min']:.2f} min "
                f"(比值 {grade['boundary_values']['fwhm_ratio']:.2f})；"
                f"上升/下降斜率 {feat['rise_slope_abs_ru_per_min']:.2f}/{feat['fall_slope_abs_ru_per_min']:.2f} RU/min；"
                f"基线端偏差 {dist['baseline_deviation_left_ru']:+.2f}/{dist['baseline_deviation_right_ru']:+.2f} RU；"
                f"候选峰 {len(feat['candidate_peaks'])} 个"
            )
            writer.writerow(
                [
                    record["batch_id"],
                    grade["grade"],
                    _fmt(det["anomaly_score"]),
                    _fmt(cohort["threshold"]),
                    _fmt(dist["morph_distance_weighted"]),
                    _fmt(feat["peak_t_min"]),
                    _fmt(feat["fwhm_min"]),
                    _fmt(grade["boundary_values"]["fwhm_ratio"]),
                    _fmt(grade["boundary_values"]["baseline_dev_max_ru"]),
                    key_features,
                    attr["conclusion"],
                ]
            )


def write_anomaly_csv(records: list[dict[str, Any]], path: Path = C.ANOMALY_CSV) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    anomaly_records = [r for r in records if r["detection"]["per_batch"]["is_anomaly"]]
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(["批号", "等级", "异常分数", "阈值", "归因类别", "形态证据", "档案路径"])
        for record in anomaly_records:
            attr = record["attribution"]
            evidence = " | ".join(f["evidence_text"] for f in attr["findings"]) or attr["conclusion"]
            writer.writerow(
                [
                    record["batch_id"],
                    record["grading"]["grade"],
                    _fmt(record["detection"]["per_batch"]["anomaly_score"]),
                    _fmt(record["detection"]["cohort"]["threshold"]),
                    ";".join(attr["category_labels"]),
                    evidence,
                    f"output/archives/{record['batch_id']}.json",
                ]
            )
    return len(anomaly_records)


def iter_archive_records(archive_dir: Path = C.ARCHIVE_DIR) -> Iterable[dict[str, Any]]:
    for path in sorted(Path(archive_dir).glob("B*.json")):
        yield load_json(path)
