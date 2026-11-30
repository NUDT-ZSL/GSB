"""Build provenance and build-log verification."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .canonical import sha256_file, sha256_json
from .findings import make_finding


PROVENANCE_FIELDS = [
    "pipeline_id",
    "build_number",
    "commit",
    "build_log_sha256",
    "artifact",
    "artifact.artifact_id",
    "artifact.sha256",
    "artifact.size",
    "artifact.build_number",
    "materials",
]


def _record_expectation(artifact: dict[str, Any], field: str) -> Any:
    mapping = {
        "pipeline_id": "pipeline_id",
        "build_number": "build_number",
        "commit": "commit",
        "build_log_sha256": "build_log_sha256",
        "artifact.artifact_id": "artifact_id",
        "artifact.sha256": "declared_sha256",
        "artifact.size": "declared_size",
        "artifact.build_number": "build_number",
    }
    key = mapping.get(field)
    return artifact.get(key) if key is not None else None


def _get_path(value: Any, path: str) -> tuple[bool, Any]:
    current = value
    for part in path.split("."):
        if not isinstance(current, dict) or part not in current:
            return False, None
        current = current[part]
    return True, current


def verify_provenance(
    artifact: dict[str, Any], artifact_dir: Path
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    findings: list[dict[str, Any]] = []
    provenance_name = artifact.get("provenance_file", "provenance.json")
    if not isinstance(provenance_name, str) or not provenance_name:
        provenance_name = "provenance.json"
    provenance_path = artifact_dir / provenance_name

    facts: dict[str, Any] = {
        "present": False,
        "path": provenance_name,
        "sha256": None,
        "comparisons": [],
        "build_log": {
            "present": False,
            "path": None,
            "sha256": None,
            "record_sha256": artifact.get("build_log_sha256"),
            "provenance_sha256": None,
            "json_valid": False,
        },
        "materials": None,
    }

    if not provenance_path.is_file():
        findings.append(
            make_finding(
                "PROV_FILE_MISSING",
                "provenance",
                "provenance_file",
                expected=provenance_name,
                actual=None,
                detail="构建来源证明文件不存在",
            )
        )
        return facts, findings

    raw = provenance_path.read_bytes()
    facts["present"] = True
    facts["sha256"] = sha256_file(provenance_path)
    if not raw.strip():
        findings.append(
            make_finding(
                "PROV_EMPTY",
                "provenance",
                "provenance",
                expected="non-empty provenance document",
                actual="empty file",
                detail="构建来源证明为空文件",
            )
        )
        return facts, findings

    try:
        provenance = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        findings.append(
            make_finding(
                "PROV_INVALID_JSON",
                "provenance",
                "provenance",
                expected="valid JSON object",
                actual=str(exc),
                detail="构建来源证明无法解析",
            )
        )
        return facts, findings

    if not isinstance(provenance, dict) or not provenance:
        findings.append(
            make_finding(
                "PROV_EMPTY",
                "provenance",
                "provenance",
                expected="non-empty provenance object",
                actual=type(provenance).__name__ if provenance is not None else None,
                detail="构建来源证明为空或不含字段",
            )
        )
        return facts, findings

    artifact_block_present, artifact_block = _get_path(provenance, "artifact")
    artifact_block_ok = artifact_block_present and isinstance(artifact_block, dict)
    comparisons: list[dict[str, Any]] = []

    for field in PROVENANCE_FIELDS:
        present, value = _get_path(provenance, field)
        expected = _record_expectation(artifact, field)
        if field == "artifact":
            record_descriptor: Any = "object"
            match = bool(present and isinstance(value, dict))
        elif field == "materials":
            record_descriptor = "array"
            match = bool(present and isinstance(value, list))
        else:
            record_descriptor = expected
            match = bool(present and expected is not None and value == expected)
        comparison = {
            "field": field,
            "present": present,
            "record": record_descriptor,
            "provenance": value,
            "match": match,
        }
        comparisons.append(comparison)

        suppress_missing = field.startswith("artifact.") and not artifact_block_ok
        if not present and not suppress_missing and field != "materials":
            findings.append(
                make_finding(
                    "PROV_FIELD_MISSING",
                    "provenance",
                    field,
                    expected="required provenance field",
                    actual=None,
                    detail=f"构建来源证明缺少字段: {field}",
                )
            )
        elif field == "artifact" and not isinstance(value, dict):
            findings.append(
                make_finding(
                    "PROV_FIELD_MISMATCH",
                    "provenance",
                    field,
                    expected="object",
                    actual=type(value).__name__,
                    detail="构建来源证明制品段不是对象",
                )
            )
        elif present and expected is not None and value != expected:
            findings.append(
                make_finding(
                    "PROV_FIELD_MISMATCH",
                    "provenance",
                    field,
                    expected=expected,
                    actual=value,
                    detail=f"构建来源证明字段与制品记录不一致: {field}",
                )
            )

    facts["comparisons"] = comparisons

    build_number = provenance.get("build_number")
    nested_build_number = artifact_block.get("build_number") if artifact_block_ok else None
    record_build_number = artifact.get("build_number")
    if (
        isinstance(nested_build_number, str)
        and record_build_number is not None
        and nested_build_number != record_build_number
    ):
        findings.append(
            make_finding(
                "PROV_BUILD_UNLINKED",
                "provenance",
                "artifact.build_number",
                expected=record_build_number,
                actual=nested_build_number,
                detail="来源证明制品段的构建编号不能回指制品记录",
            )
        )
    elif (
        isinstance(build_number, str)
        and isinstance(nested_build_number, str)
        and build_number != nested_build_number
    ):
        findings.append(
            make_finding(
                "PROV_BUILD_UNLINKED",
                "provenance",
                "artifact.build_number",
                expected=build_number,
                actual=nested_build_number,
                detail="来源证明中的构建编号不能回指同一个制品",
            )
        )

    materials = provenance.get("materials")
    if isinstance(materials, list):
        normalized_materials = [item for item in materials if isinstance(item, dict)]
        facts["materials"] = sorted(
            normalized_materials, key=lambda item: sha256_json(item)
        )
    else:
        facts["materials"] = None
        if "materials" not in provenance:
            findings.append(
                make_finding(
                    "PROV_MATERIALS_INVALID",
                    "provenance",
                    "materials",
                    expected="list of material entries",
                    actual=None,
                    detail="构建来源证明缺少物料段",
                )
            )
        else:
            findings.append(
                make_finding(
                    "PROV_MATERIALS_INVALID",
                    "provenance",
                    "materials",
                    expected="list of material entries",
                    actual=type(materials).__name__,
                    detail="构建来源证明物料段不是列表",
                )
            )

    log_name = artifact.get("build_log_file", "build-log.json")
    if not isinstance(log_name, str) or not log_name:
        log_name = "build-log.json"
    log_path = artifact_dir / log_name
    facts["build_log"]["path"] = log_name
    facts["build_log"]["provenance_sha256"] = provenance.get("build_log_sha256")

    if not log_path.is_file():
        findings.append(
            make_finding(
                "PROV_LOG_MISSING",
                "provenance",
                "build_log_file",
                expected=log_name,
                actual=None,
                detail="构建日志文件不存在，无法核对日志摘要",
            )
        )
        return facts, findings

    raw_log = log_path.read_bytes()
    if not raw_log.strip():
        findings.append(
            make_finding(
                "PROV_LOG_INVALID",
                "provenance",
                "build_log",
                expected="non-empty build log JSON",
                actual="empty file",
                detail="构建日志为空",
            )
        )
        return facts, findings

    actual_log_sha = sha256_file(log_path)
    facts["build_log"]["present"] = True
    facts["build_log"]["sha256"] = actual_log_sha

    record_log_sha = artifact.get("build_log_sha256")
    provenance_log_sha = provenance.get("build_log_sha256")
    if record_log_sha != actual_log_sha:
        findings.append(
            make_finding(
                "PROV_LOG_MISMATCH",
                "provenance",
                "record.build_log_sha256",
                expected=record_log_sha,
                actual=actual_log_sha,
                detail="制品记录声明的构建日志摘要与实际日志不一致",
            )
        )
    if provenance_log_sha != actual_log_sha:
        findings.append(
            make_finding(
                "PROV_LOG_MISMATCH",
                "provenance",
                "provenance.build_log_sha256",
                expected=provenance_log_sha,
                actual=actual_log_sha,
                detail="构建来源证明声明的日志摘要与实际日志不一致",
            )
        )

    try:
        build_log = json.loads(raw_log.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        findings.append(
            make_finding(
                "PROV_LOG_INVALID",
                "provenance",
                "build_log",
                expected="valid JSON object",
                actual=str(exc),
                detail="构建日志 JSON 无法解析",
            )
        )
        return facts, findings

    if not isinstance(build_log, dict) or not build_log:
        findings.append(
            make_finding(
                "PROV_LOG_INVALID",
                "provenance",
                "build_log",
                expected="non-empty JSON object",
                actual=type(build_log).__name__ if build_log is not None else None,
                detail="构建日志结构无效",
            )
        )
        return facts, findings

    facts["build_log"]["json_valid"] = True
    log_expectations = {
        "artifact_id": artifact.get("artifact_id"),
        "pipeline_id": artifact.get("pipeline_id"),
        "build_number": artifact.get("build_number"),
        "commit": artifact.get("commit"),
    }
    for field, expected in log_expectations.items():
        actual = build_log.get(field)
        if actual != expected:
            findings.append(
                make_finding(
                    "PROV_LOG_FIELD_MISMATCH",
                    "provenance",
                    f"build_log.{field}",
                    expected=expected,
                    actual=actual,
                    detail=f"构建日志字段与制品记录不一致: {field}",
                )
            )

    return facts, findings
