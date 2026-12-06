"""Key-by-key reconciliation between interval reads and same-version full reads."""

from __future__ import annotations

from collections import defaultdict
import json
from pathlib import Path
from typing import Any

from . import SCHEMA_REFERENCE
from .codec import read_all_fragments
from .kernel import evaluate_primary_block, select_version
from .repository import ImageBundle, load_optional_json, REFERENCE_CANDIDATES


MISSING = object()


def _interval_for_key(request_report: dict[str, Any], key: int) -> dict[str, Any] | None:
    for interval in request_report.get("unreadable_intervals", []):
        if interval["start_key"] <= key <= interval["end_key"]:
            return interval
    return None


def physical_full_reference(
    bundle: ImageBundle, request: dict[str, Any]
) -> tuple[dict[int, dict[str, Any]], list[dict[str, Any]]]:
    """Decode every fragment of the selected same-version blocks (not interval-limited)."""

    selection = select_version(bundle, request["sample_id"], request.get("requested_version"))
    if selection.selected_version is None:
        return {}, []
    records = [
        record
        for record in bundle.records
        if record.sample_id == request["sample_id"]
        and record.version == selection.selected_version
        and not record.tombstone
    ]
    block_ids = sorted({record.block_id for record in records})
    values: dict[int, dict[str, Any]] = {}
    source_notes: list[dict[str, Any]] = []
    for block_id in block_ids:
        evaluation = evaluate_primary_block(bundle, block_id)
        if evaluation.selected_layout is None:
            source_notes.append(
                {"block_id": block_id, "status": evaluation.primary_account["status"]}
            )
            continue
        for fragment in read_all_fragments(evaluation.selected_layout.path):
            values[fragment.wavelength_key] = fragment.value
        source_notes.append(
            {
                "block_id": block_id,
                "source_block_id": evaluation.selected_layout.block_id,
                "status": evaluation.primary_account["status"],
            }
        )
    return values, source_notes


def _expected_reference(
    bundle: ImageBundle,
    request_report: dict[str, Any],
    reference_payload: dict[str, Any] | list[Any] | None,
) -> tuple[dict[int, dict[str, Any]], str]:
    parsed = request_report.get("parsed_range") or {}
    request = request_report.get("request") or {}
    sample_id = parsed.get("sample_id") or request.get("sample_id")
    selected_version = parsed.get("selected_version")
    start_key = int(parsed.get("start_key", request.get("start_key", 0)))
    end_key = int(parsed.get("end_key", request.get("end_key", 0)))

    if isinstance(reference_payload, dict) and isinstance(
        reference_payload.get("version_references"), dict
    ):
        reference_key = f"{sample_id}|v{selected_version}"
        version_reference = reference_payload["version_references"].get(reference_key)
        if not isinstance(version_reference, dict):
            return {}, f"missing_version_reference:{reference_key}"
        if version_reference.get("tombstoned") or parsed.get("selected_version_tombstoned"):
            return {}, "tombstoned_version_reference"
        raw_values = version_reference.get("values", {})
        return (
            {
                int(key): value
                for key, value in raw_values.items()
                if start_key <= int(key) <= end_key
            },
            "generator_same_version_full_reference",
        )

    values, _notes = physical_full_reference(bundle, request)
    return {key: value for key, value in values.items() if start_key <= key <= end_key}, (
        "physical_same_version_full_block_reference"
    )


def compare_read_report(
    bundle: ImageBundle,
    read_report: dict[str, Any],
    reference_payload: dict[str, Any] | list[Any] | None = None,
) -> dict[str, Any]:
    if reference_payload is None:
        reference_payload = load_optional_json(bundle.root, REFERENCE_CANDIDATES)

    differences: list[dict[str, Any]] = []
    coverage_observations: list[dict[str, Any]] = []
    attribution_stats: dict[str, int] = defaultdict(int)
    difference_stats: dict[str, int] = defaultdict(int)
    per_request: list[dict[str, Any]] = []
    compared_keys = 0
    matched_keys = 0
    physical_check = {
        "reference": "physical_same_version_full_block_decode",
        "matched_keys": 0,
        "difference_count": 0,
        "differences": [],
    }

    for request_report in read_report["requests"]:
        request_id = request_report["request_id"]
        ordinal = request_report.get("ordinal", 0)
        if request_report.get("status") == "ERROR":
            per_request.append(
                {
                    "request_id": request_id,
                    "compared_keys": 0,
                    "matched_keys": 0,
                    "difference_count": 0,
                    "coverage_observation_count": 0,
                    "reference_source": "skipped_error_request",
                    "error": request_report.get("error"),
                }
            )
            continue

        parsed = request_report["parsed_range"]
        start_key = int(parsed["start_key"])
        end_key = int(parsed["end_key"])
        expected_map, reference_source = _expected_reference(
            bundle, request_report, reference_payload
        )
        actual_items = {
            item["wavelength_key"]: item for item in request_report.get("results", [])
        }
        request_matched = 0
        request_differences = 0
        request_observations = 0

        for key in range(start_key, end_key + 1):
            compared_keys += 1
            expected_value = expected_map.get(key, MISSING)
            actual_item = actual_items.get(key)
            actual_value = actual_item["value"] if actual_item else MISSING
            interval = _interval_for_key(request_report, key)

            if expected_value is not MISSING and actual_value is not MISSING:
                if expected_value == actual_value:
                    matched_keys += 1
                    request_matched += 1
                    attribution_stats["MATCH"] += 1
                    continue
                attribution = "VALUE_MISMATCH"
                source_block_id = actual_item.get("source_block_id") if actual_item else None
                detail = "同键同版本解码值与全量参考值不一致"
                diff_type = "VALUE_MISMATCH"
            elif expected_value is not MISSING and actual_value is MISSING:
                if interval and interval["reason_code"] == "BLOCK_CORRUPT":
                    attribution = "BLOCK_CORRUPTION"
                    source_block_id = (interval.get("source_block_ids") or [None])[0]
                    detail = (
                        f"全量参考存在键值，但区间内核因块损坏且无可用副本未读出；"
                        f"归属区间 {interval['interval_id']}"
                    )
                elif interval:
                    attribution = interval.get("subreason", "VERSION_GAP")
                    source_block_id = None
                    detail = (
                        f"全量参考存在键值但区间结果缺失，区间归因 {interval['reason_code']}/"
                        f"{interval['subreason']}"
                    )
                else:
                    attribution = "UNACCOUNTED_MISSING"
                    source_block_id = None
                    detail = "参考存在键值，但读取报告没有结果或不可读区间记录"
                source_block_id = source_block_id or (
                    interval.get("source_block_ids", [None])[0] if interval else None
                )
                diff_type = "MISSING_IN_INTERVAL_RESULT"
            elif expected_value is MISSING and actual_value is not MISSING:
                attribution = "UNEXPECTED_READ"
                source_block_id = actual_item.get("source_block_id") if actual_item else None
                detail = "全量同版本参考没有该键，但区间读取返回了值，疑似版本可见性筛选错误"
                diff_type = "EXTRA_IN_INTERVAL_RESULT"
            else:
                if interval:
                    if interval["reason_code"] == "BLOCK_CORRUPT":
                        attribution = "BLOCK_CORRUPTION"
                    elif interval["subreason"] == "TOMBSTONE_COVERED":
                        attribution = "TOMBSTONE_COVERAGE"
                    elif interval["subreason"] in {
                        "SELECTED_VERSION_GAP",
                        "NO_VERSION_RECORD",
                        "PINNED_VERSION_NOT_COVERED",
                    }:
                        attribution = "VERSION_GAP"
                    else:
                        attribution = interval["subreason"]
                    observation = {
                        "request_id": request_id,
                        "ordinal": ordinal,
                        "wavelength_key": key,
                        "attribution_code": attribution,
                        "reason_code": interval["reason_code"],
                        "subreason": interval["subreason"],
                        "interval_id": interval["interval_id"],
                        "source_block_ids": interval.get("source_block_ids", []),
                        "detail": interval["reason"],
                    }
                    coverage_observations.append(observation)
                    request_observations += 1
                    attribution_stats[attribution] += 1
                    continue
                attribution = "UNACCOUNTED_ABSENCE"
                coverage_observations.append(
                    {
                        "request_id": request_id,
                        "ordinal": ordinal,
                        "wavelength_key": key,
                        "attribution_code": attribution,
                        "detail": "参考与区间结果均缺键，但没有不可读区间归属",
                    }
                )
                request_observations += 1
                attribution_stats[attribution] += 1
                continue

            difference = {
                "request_id": request_id,
                "ordinal": ordinal,
                "wavelength_key": key,
                "diff_type": diff_type,
                "attribution_code": attribution,
                "source_block_id": source_block_id,
                "detail": detail,
            }
            if expected_value is not MISSING:
                difference["expected_value"] = expected_value
            if actual_value is not MISSING:
                difference["actual_value"] = actual_value
            differences.append(difference)
            request_differences += 1
            difference_stats[attribution] += 1
            attribution_stats[attribution] += 1

        per_request.append(
            {
                "request_id": request_id,
                "compared_keys": end_key - start_key + 1,
                "matched_keys": request_matched,
                "difference_count": request_differences,
                "coverage_observation_count": request_observations,
                "reference_source": reference_source,
            }
        )

        physical_values, _physical_notes = physical_full_reference(
            bundle, request_report["request"]
        )
        physical_interval_values = {
            key: value
            for key, value in physical_values.items()
            if start_key <= key <= end_key
        }
        for key in sorted(set(actual_items) | set(physical_interval_values)):
            actual_value = actual_items[key]["value"] if key in actual_items else MISSING
            physical_value = physical_interval_values.get(key, MISSING)
            if actual_value is not MISSING and physical_value is not MISSING:
                if actual_value == physical_value:
                    physical_check["matched_keys"] += 1
                else:
                    physical_check["differences"].append(
                        {
                            "request_id": request_id,
                            "wavelength_key": key,
                            "diff_type": "VALUE_MISMATCH_AGAINST_PHYSICAL_FULL_READ",
                            "actual_value": actual_value,
                            "full_reference_value": physical_value,
                        }
                    )
            elif actual_value is not MISSING:
                physical_check["differences"].append(
                    {
                        "request_id": request_id,
                        "wavelength_key": key,
                        "diff_type": "EXTRA_IN_INTERVAL_RESULT_AGAINST_FULL_READ",
                        "actual_value": actual_value,
                    }
                )
            else:
                physical_check["differences"].append(
                    {
                        "request_id": request_id,
                        "wavelength_key": key,
                        "diff_type": "MISSING_IN_INTERVAL_RESULT_AGAINST_FULL_READ",
                        "full_reference_value": physical_value,
                    }
                )

    physical_check["difference_count"] = len(physical_check["differences"])

    return {
        "schema": "spectral-range-comparison/v1",
        "run_id": read_report["run_id"],
        "reference_schema": SCHEMA_REFERENCE,
        "reference_loaded": reference_payload is not None,
        "totals": {
            "compared_keys": compared_keys,
            "matched_keys": matched_keys,
            "difference_count": len(differences),
            "coverage_observation_count": len(coverage_observations),
        },
        "attribution_stats": dict(sorted(attribution_stats.items())),
        "difference_attribution_stats": dict(sorted(difference_stats.items())),
        "per_request": per_request,
        "differences": differences,
        "coverage_observations": coverage_observations,
        "physical_full_reference_check": physical_check,
    }


def write_comparison_json(path: str | Path, comparison: dict[str, Any]) -> None:
    target = Path(path).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(comparison, ensure_ascii=False, sort_keys=False, indent=2) + "\n",
        encoding="utf-8",
    )
