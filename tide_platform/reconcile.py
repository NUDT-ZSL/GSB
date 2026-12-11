"""Parse independent whole-corpus results and reconcile them with batching."""

from __future__ import annotations

import csv
import json
import math
from pathlib import Path
from typing import Any, Iterable

import numpy as np

from .constants import STATUS_NORMAL
from .engine import RunResult

CATEGORY_ALIASES = {
    "regular semidiurnal": "正规半日潮",
    "regular_semidiurnal": "正规半日潮",
    "semidiurnal": "正规半日潮",
    "regular diurnal": "正规全日潮",
    "regular_diurnal": "正规全日潮",
    "diurnal": "正规全日潮",
    "mixed": "混合潮",
    "irregular diurnal": "不正规日潮",
    "irregular_diurnal": "不正规日潮",
}


def _category(value: str) -> str:
    token = value.strip()
    return CATEGORY_ALIASES.get(token.casefold(), token)


def _window_id(value: str) -> str:
    token = value.strip()
    if token.isdigit():
        return f"W{int(token):04d}"
    return token


def _float(value: object, default: float = 0.0) -> float:
    try:
        result = float(str(value).strip())
    except (TypeError, ValueError):
        return default
    return result if math.isfinite(result) else default


def _int(value: object, default: int = 0) -> int:
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return default


def _read_rows(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle, delimiter="\t"))


def _pick(row: dict[str, str], *names: str, default: str = "") -> str:
    for name in names:
        if name in row:
            return row[name]
    return default


def _probabilities(
    row: dict[str, str], class_labels: tuple[str, ...]
) -> np.ndarray | None:
    class_count = len(class_labels)
    columns = [f"p_{index}" for index in range(class_count)]
    if not all(column in row for column in columns):
        columns = [f"probability_{index}" for index in range(class_count)]
    if all(column in row for column in columns):
        return np.asarray([_float(row[column]) for column in columns], dtype=np.float64)
    if all(label in row for label in class_labels):
        return np.asarray([_float(row[label]) for label in class_labels], dtype=np.float64)
    for column in ("probabilities_json", "probabilities", "probability_vector"):
        if column not in row:
            continue
        raw = row[column].strip()
        if not raw:
            continue
        try:
            values = np.asarray(json.loads(raw), dtype=np.float64)
        except (ValueError, TypeError, json.JSONDecodeError):
            values = np.fromstring(
                raw.strip("[]()").replace(",", " "), dtype=np.float64, sep=" "
            )
        if values.size == class_count:
            return values
    return None


def _oracle_record_key(row: dict[str, str]) -> tuple[str, str, str]:
    sample_id = _pick(row, "sample_id", "样本编号").strip()
    station_id = _pick(row, "station_id", "站位编号").strip()
    depth_band = _pick(row, "depth_band", "深度档").strip()
    return sample_id, station_id, depth_band


def _load_oracle_records(
    path: Path, class_labels: tuple[str, ...]
) -> dict[tuple[str, str, str], dict[str, Any]]:
    result: dict[tuple[str, str, str], dict[str, Any]] = {}
    for row in _read_rows(path):
        sample_id, station_id, depth_band = _oracle_record_key(row)
        if not sample_id or not station_id:
            continue
        probabilities = _probabilities(row, class_labels)
        result[(sample_id, station_id, depth_band)] = {
            "probabilities": probabilities,
            "category": _category(
                _pick(
                    row,
                    "category",
                    "类别",
                    "predicted_category",
                    "class",
                    default="",
                )
            ),
            "window_id": _window_id(
                _pick(row, "window_id", "窗口编号", default="")
            ),
            "arrival_seq": _int(
                _pick(row, "arrival_seq", "到达序号", default=""), default=-1
            ),
        }
    return result


def reconcile_result(
    result: RunResult,
    oracle_dir: str | Path,
    *,
    probability_rtol: float = 1e-6,
    station_share_atol: float = 0.001,
) -> dict[str, Any]:
    oracle_dir = Path(oracle_dir)
    class_count = len(result.class_labels)
    records_path = oracle_dir / "overall_records.tsv"
    if not records_path.exists():
        records_path = oracle_dir / "records.tsv"
    if not records_path.exists():
        return {
            "available": False,
            "passed": False,
            "reason": f"missing overall_records.tsv in {oracle_dir}",
        }

    oracle_records = _load_oracle_records(records_path, result.class_labels)
    predictions_by_key = {
        (item.sample_id, item.station_id, item.depth_band): item
        for item in result.predictions
    }
    observed_by_key = {
        (item.sample_id, item.station_id, item.depth_band): item
        for item in result.observations
    }
    # Some independent accounts omit the depth dimension.  If the sample and
    # station identify a single record, bind that row to the unique full key.
    if any(not key[2] for key in oracle_records):
        remapped: dict[tuple[str, str, str], dict[str, Any]] = {}
        for key, value in oracle_records.items():
            if key[2]:
                remapped[key] = value
                continue
            candidates = [
                candidate
                for candidate in predictions_by_key
                if candidate[0] == key[0] and candidate[1] == key[1]
            ]
            remapped[candidates[0] if len(candidates) == 1 else key] = value
        oracle_records = remapped
    missing = sorted(set(oracle_records) - set(predictions_by_key))
    extra = sorted(set(predictions_by_key) - set(oracle_records))
    common = sorted(set(oracle_records) & set(predictions_by_key))

    sample_id_set_equal = {key[0] for key in oracle_records} == {
        key[0] for key in predictions_by_key
    }
    station_id_set_equal = {key[1] for key in oracle_records} == {
        key[1] for key in predictions_by_key
    }
    oracle_categories = {
        value["category"] for value in oracle_records.values() if value["category"]
    }
    class_value_set_equal = oracle_categories.issubset(set(result.class_labels))

    probability_violations: list[dict[str, Any]] = []
    category_mismatches: list[dict[str, Any]] = []
    window_mismatches: list[dict[str, Any]] = []
    max_relative = 0.0
    compared_probability_records = 0
    for key in common:
        predicted = predictions_by_key[key]
        oracle = oracle_records[key]
        if oracle["probabilities"] is not None:
            compared_probability_records += 1
            reference = oracle["probabilities"]
            relative = np.abs(predicted.probabilities - reference) / np.maximum(
                np.abs(reference), 1e-12
            )
            record_max = float(relative.max())
            max_relative = max(max_relative, record_max)
            if record_max > probability_rtol:
                probability_violations.append(
                    {
                        "sample_id": key[0],
                        "station_id": key[1],
                        "depth_band": key[2],
                        "max_relative_deviation": record_max,
                        "observed": predicted.probability_list,
                        "oracle": [float(x) for x in reference],
                    }
                )
        if oracle["category"] and predicted.category != oracle["category"]:
            category_mismatches.append(
                {
                    "sample_id": key[0],
                    "station_id": key[1],
                    "depth_band": key[2],
                    "observed": predicted.category,
                    "oracle": oracle["category"],
                }
            )
        if oracle["window_id"]:
            expected_window = predicted.window_id if predicted.status == STATUS_NORMAL else ""
            if oracle["window_id"] != expected_window:
                window_mismatches.append(
                    {
                        "sample_id": key[0],
                        "station_id": key[1],
                        "depth_band": key[2],
                        "observed": expected_window,
                        "oracle": oracle["window_id"],
                    }
                )

    record_probability_ok = len(probability_violations) == 0
    record_category_ok = len(category_mismatches) == 0
    record_set_ok = sample_id_set_equal and station_id_set_equal and not missing and not extra
    window_ok = len(window_mismatches) == 0

    station_report = _reconcile_stations(
        result,
        oracle_dir,
        station_share_atol=station_share_atol,
    )
    window_report = _reconcile_windows(
        result,
        oracle_dir,
        station_share_atol=station_share_atol,
    )

    passed = all(
        (
            record_set_ok,
            record_probability_ok,
            record_category_ok,
            class_value_set_equal,
            window_ok,
            station_report["passed"],
            window_report["passed"],
        )
    )
    return {
        "available": True,
        "passed": passed,
        "oracle_dir": str(oracle_dir),
        "class_value_set_equal": class_value_set_equal,
        "class_values": list(result.class_labels),
        "record_set": {
            "passed": record_set_ok,
            "sample_id_set_equal": sample_id_set_equal,
            "station_id_set_equal": station_id_set_equal,
            "shared_record_count": len(common),
            "missing_record_count": len(missing),
            "extra_record_count": len(extra),
            "missing_records": [
                {"sample_id": key[0], "station_id": key[1], "depth_band": key[2]}
                for key in missing[:100]
            ],
            "extra_records": [
                {"sample_id": key[0], "station_id": key[1], "depth_band": key[2]}
                for key in extra[:100]
            ],
        },
        "probabilities": {
            "passed": record_probability_ok,
            "relative_tolerance": probability_rtol,
            "compared_record_count": compared_probability_records,
            "violation_count": len(probability_violations),
            "violation_stations": sorted(
                {item["station_id"] for item in probability_violations}
            ),
            "max_relative_deviation": max_relative,
            "violations": probability_violations,
        },
        "categories": {
            "passed": record_category_ok,
            "mismatch_count": len(category_mismatches),
            "mismatches": category_mismatches,
        },
        "windows": window_report,
        "stations": station_report,
        "arrival_seq_set_equal": {
            key[0] for key in observed_by_key
        }
        == {
            key[0] for key in oracle_records if oracle_records[key]["arrival_seq"] >= 0
        }
        if any(value["arrival_seq"] >= 0 for value in oracle_records.values())
        else None,
    }


def _share_columns(
    row: dict[str, str], class_labels: tuple[str, ...]
) -> list[float] | None:
    class_count = len(class_labels)
    columns = [f"share_{index}" for index in range(class_count)]
    if all(column in row for column in columns):
        return [_float(row[column]) for column in columns]
    columns = [f"p_{index}" for index in range(class_count)]
    if all(column in row for column in columns):
        return [_float(row[column]) for column in columns]
    if all(label in row for label in class_labels):
        return [_float(row[label]) for label in class_labels]
    return None


def _reconcile_stations(
    result: RunResult, oracle_dir: Path, *, station_share_atol: float
) -> dict[str, Any]:
    path = oracle_dir / "overall_stations.tsv"
    if not path.exists():
        path = oracle_dir / "stations.tsv"
    if not path.exists():
        return {"available": False, "passed": False, "reason": "missing station oracle"}

    observed = {item.station_id: item for item in result.stations}
    oracle_rows = _read_rows(path)
    oracle_stations = {
        _pick(row, "station_id", "站位编号").strip(): row
        for row in oracle_rows
        if _pick(row, "station_id", "站位编号").strip()
    }
    violations: list[dict[str, Any]] = []
    count_violations: list[dict[str, Any]] = []
    max_deviation = 0.0
    for station_id in sorted(set(observed) | set(oracle_stations)):
        if station_id not in observed or station_id not in oracle_stations:
            violations.append(
                {
                    "station_id": station_id,
                    "reason": "station missing from one side",
                }
            )
            continue
        station = observed[station_id]
        row = oracle_stations[station_id]
        shares = _share_columns(row, result.class_labels)
        if shares is not None:
            relative = np.abs(station.shares - np.asarray(shares))
            deviation = float(relative.max())
            max_deviation = max(max_deviation, deviation)
            if deviation > station_share_atol:
                violations.append(
                    {
                        "station_id": station_id,
                        "record_count": station.record_count,
                        "max_share_deviation": deviation,
                        "observed": [float(x) for x in station.shares],
                        "oracle": shares,
                    }
                )
        oracle_count = _int(
            _pick(row, "record_count", "valid_record_count", "记录条数", default=""), -1
        )
        if oracle_count >= 0 and oracle_count != station.record_count:
            count_violations.append(
                {
                    "station_id": station_id,
                    "observed": station.record_count,
                    "oracle": oracle_count,
                }
            )

    return {
        "available": True,
        "passed": not violations and not count_violations,
        "share_absolute_tolerance": station_share_atol,
        "max_share_deviation": max_deviation,
        "violation_count": len(violations),
        "violations": violations,
        "count_violation_count": len(count_violations),
        "count_violations": count_violations,
        "station_count": len(observed),
        "record_count_total": sum(item.record_count for item in result.stations),
    }


def _reconcile_windows(
    result: RunResult, oracle_dir: Path, *, station_share_atol: float
) -> dict[str, Any]:
    path = oracle_dir / "overall_windows.tsv"
    if not path.exists():
        path = oracle_dir / "windows.tsv"
    if not path.exists():
        return {"available": False, "passed": False, "reason": "missing window oracle"}
    observed = {item.window_id: item for item in result.windows}
    oracle_rows = _read_rows(path)
    oracle_windows = {
        _window_id(_pick(row, "window_id", "窗口编号")): row
        for row in oracle_rows
        if _pick(row, "window_id", "窗口编号").strip()
    }
    violations: list[dict[str, Any]] = []
    max_deviation = 0.0
    for window_id in sorted(set(observed) | set(oracle_windows)):
        if window_id not in observed or window_id not in oracle_windows:
            violations.append({"window_id": window_id, "reason": "window missing from one side"})
            continue
        window = observed[window_id]
        row = oracle_windows[window_id]
        shares = _share_columns(row, result.class_labels)
        deviation = 0.0
        if shares is not None:
            deviation = float(np.max(np.abs(window.shares - np.asarray(shares))))
            max_deviation = max(max_deviation, deviation)
        oracle_count = _int(_pick(row, "record_count", "记录条数", default=""), -1)
        if deviation > station_share_atol or (
            oracle_count >= 0 and oracle_count != window.record_count
        ):
            violations.append(
                {
                    "window_id": window_id,
                    "record_count": window.record_count,
                    "oracle_record_count": oracle_count,
                    "max_share_deviation": deviation,
                    "observed": [float(x) for x in window.shares],
                    "oracle": shares,
                }
            )
    return {
        "available": True,
        "passed": not violations,
        "share_absolute_tolerance": station_share_atol,
        "max_share_deviation": max_deviation,
        "violation_count": len(violations),
        "violations": violations,
        "window_count": len(observed),
    }
