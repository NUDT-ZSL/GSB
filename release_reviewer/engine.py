"""Batch review engine."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

from .canonical import (
    sha256_bytes,
    sha256_file,
    sha256_json,
)
from .constants import SCHEMA_VERSION
from .dependencies import check_dependencies
from .findings import make_finding, sort_findings
from .policy import evaluate
from .provenance import verify_provenance
from .signature import verify_signature


RECORD_FIELDS = [
    "artifact_id",
    "pipeline_id",
    "build_number",
    "commit",
    "build_log_sha256",
]


def _iter_artifact_dirs(root: Path) -> list[Path]:
    if (root / "artifact.json").is_file():
        return [root]
    dirs = [
        item
        for item in root.iterdir()
        if item.is_dir() and not item.name.startswith(".") and item.name != "__pycache__"
    ]
    return sorted(dirs, key=lambda item: item.name)


def build_input_manifest(
    artifacts_dir: Path, policy_path: Path, allowlist_path: Path
) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    artifact_files = sorted(
        (item for item in artifacts_dir.rglob("*") if item.is_file()),
        key=lambda item: item.relative_to(artifacts_dir).as_posix(),
    )
    for item in artifact_files:
        relative = item.relative_to(artifacts_dir).as_posix()
        entries.append(
            {
                "path": f"artifacts/{relative}",
                "sha256": sha256_file(item),
                "size": item.stat().st_size,
            }
        )
    entries.append(
        {
            "path": "@policy",
            "sha256": sha256_file(policy_path),
            "size": policy_path.stat().st_size,
        }
    )
    entries.append(
        {
            "path": "@allowlist",
            "sha256": sha256_file(allowlist_path),
            "size": allowlist_path.stat().st_size,
        }
    )
    entries.sort(key=lambda item: item["path"])
    return entries


def compute_batch_id(
    input_manifest: list[dict[str, Any]],
    policy_sha256: str,
    allowlist_sha256: str,
) -> tuple[str, str]:
    input_fingerprint = sha256_json(input_manifest)
    batch_id = sha256_json(
        {
            "schema_version": SCHEMA_VERSION,
            "input_fingerprint": input_fingerprint,
            "policy_sha256": policy_sha256,
            "allowlist_sha256": allowlist_sha256,
        }
    )[:24]
    return batch_id, input_fingerprint


def _load_artifact_record(
    artifact_dir: Path,
) -> tuple[dict[str, Any] | None, str | None, list[dict[str, Any]]]:
    record_path = artifact_dir / "artifact.json"
    findings: list[dict[str, Any]] = []
    if not record_path.is_file():
        findings.append(
            make_finding(
                "INPUT_ARTIFACT_RECORD_MISSING",
                "input",
                "artifact.json",
                expected="artifact record",
                actual=None,
                detail="制品目录缺少 artifact.json",
            )
        )
        return None, None, findings
    try:
        raw = record_path.read_bytes()
        record = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        findings.append(
            make_finding(
                "INPUT_JSON_INVALID",
                "input",
                "artifact.json",
                expected="valid JSON object",
                actual=str(exc),
                detail="制品记录无法解析",
            )
        )
        return None, sha256_file(record_path), findings
    if not isinstance(record, dict) or not record:
        findings.append(
            make_finding(
                "INPUT_JSON_INVALID",
                "input",
                "artifact.json",
                expected="non-empty JSON object",
                actual=type(record).__name__ if record is not None else None,
                detail="制品记录结构无效",
            )
        )
        return None, sha256_bytes(raw), findings
    return record, sha256_bytes(raw), findings


def _check_payload(
    artifact: dict[str, Any], artifact_dir: Path
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    findings: list[dict[str, Any]] = []
    payload_name = artifact.get("payload", "payload.bin")
    if not isinstance(payload_name, str) or not payload_name:
        payload_name = "payload.bin"
    payload_path = artifact_dir / payload_name

    facts: dict[str, Any] = {
        "path": payload_name,
        "present": payload_path.is_file(),
        "declared_sha256": artifact.get("declared_sha256"),
        "actual_sha256": None,
        "declared_size": artifact.get("declared_size"),
        "actual_size": None,
        "digest_match": False,
        "size_match": False,
    }

    if not payload_path.is_file():
        findings.append(
            make_finding(
                "INPUT_PAYLOAD_MISSING",
                "input",
                "payload",
                expected=payload_name,
                actual=None,
                detail="制品内容文件不存在",
            )
        )
        return facts, findings

    facts["actual_sha256"] = sha256_file(payload_path)
    facts["actual_size"] = payload_path.stat().st_size
    declared_sha = artifact.get("declared_sha256")
    declared_size = artifact.get("declared_size")

    if not isinstance(declared_sha, str) or not declared_sha:
        findings.append(
            make_finding(
                "DIGEST_DECLARED_MISSING",
                "digest",
                "declared_sha256",
                expected="64 hexadecimal characters",
                actual=declared_sha,
                detail="制品记录缺少声明摘要",
            )
        )
    elif facts["actual_sha256"] != declared_sha:
        findings.append(
            make_finding(
                "DIGEST_MISMATCH",
                "digest",
                "declared_sha256",
                expected=declared_sha,
                actual=facts["actual_sha256"],
                detail="重新计算的制品内容摘要偏离声明值",
            )
        )
    else:
        facts["digest_match"] = True

    if declared_size is None:
        findings.append(
            make_finding(
                "INPUT_FIELD_MISSING",
                "input",
                "declared_size",
                expected="integer byte size",
                actual=None,
                detail="制品记录缺少声明大小",
            )
        )
    elif facts["actual_size"] != declared_size:
        findings.append(
            make_finding(
                "SIZE_MISMATCH",
                "digest",
                "declared_size",
                expected=declared_size,
                actual=facts["actual_size"],
                detail="制品内容大小偏离声明值",
            )
        )
    else:
        facts["size_match"] = True

    return facts, findings


def _finalize_artifact(
    artifact: dict[str, Any],
    findings: list[dict[str, Any]],
    policy: dict[str, Any],
) -> dict[str, Any]:
    facts = artifact["facts"]
    ordered_findings = sort_findings(findings)
    facts_digest = sha256_json(facts)
    decision = evaluate(
        policy,
        ordered_findings,
        {
            "artifact_id": facts["artifact_id"],
            "artifact_class": facts.get("artifact_class", "unknown"),
        },
    )
    result_digest = sha256_json(
        {
            "artifact_id": facts["artifact_id"],
            "facts_digest": facts_digest,
            "findings": ordered_findings,
            "decision": decision["decision"],
            "decision_rank": decision["decision_rank"],
            "clauses": decision["clauses"],
            "conflict": decision["conflict"],
            "resolution": decision["resolution"],
        }
    )
    artifact.update(
        {
            "artifact_id": facts["artifact_id"],
            "findings": ordered_findings,
            "facts_digest": facts_digest,
            "decision": decision["decision"],
            "decision_rank": decision["decision_rank"],
            "clauses": decision["clauses"],
            "conflict": decision["conflict"],
            "resolution": decision["resolution"],
            "per_finding_rules": decision["per_finding_rules"],
            "result_digest": result_digest,
        }
    )
    return artifact


def review_artifact(
    artifact_dir: Path,
    policy: dict[str, Any],
    allowlist: dict[str, Any],
) -> dict[str, Any]:
    findings: list[dict[str, Any]] = []
    record, record_sha256, record_findings = _load_artifact_record(artifact_dir)
    findings.extend(record_findings)

    artifact = record or {}
    artifact_id = artifact.get("artifact_id")
    if not isinstance(artifact_id, str) or not artifact_id:
        artifact_id = artifact_dir.name
        if record is not None:
            findings.append(
                make_finding(
                    "INPUT_FIELD_MISSING",
                    "input",
                    "artifact_id",
                    expected="non-empty artifact identifier",
                    actual=artifact_id,
                    detail="制品记录缺少制品编号，使用目录名代替",
                )
            )

    facts: dict[str, Any] = {
        "artifact_id": artifact_id,
        "artifact_class": artifact.get("artifact_class", "unknown"),
        "directory": artifact_dir.name,
        "record_present": record is not None,
        "record_sha256": record_sha256,
        "payload": None,
        "signature": None,
        "provenance": None,
        "dependencies": None,
    }

    if record is not None:
        for field in RECORD_FIELDS:
            value = artifact.get(field)
            if value is None or (isinstance(value, str) and not value.strip()):
                if field == "artifact_id":
                    continue
                findings.append(
                    make_finding(
                        "INPUT_FIELD_MISSING",
                        "input",
                        field,
                        expected="non-empty value",
                        actual=value,
                        detail=f"制品记录缺少字段: {field}",
                    )
                )

        payload_facts, payload_findings = _check_payload(artifact, artifact_dir)
        facts["payload"] = payload_facts
        findings.extend(payload_findings)

        signature_facts, signature_findings = verify_signature(
            artifact, policy["signature"]
        )
        facts["signature"] = signature_facts
        findings.extend(signature_findings)

        provenance_facts, provenance_findings = verify_provenance(
            artifact, artifact_dir
        )
        facts["provenance"] = provenance_facts
        findings.extend(provenance_findings)

        try:
            dependency_facts, dependency_findings = check_dependencies(
                artifact, artifact_dir, provenance_facts, allowlist
            )
        except Exception as exc:  # noqa: BLE001 - incomplete input must not abort batch
            dependency_facts = {
                "present": False,
                "path": artifact.get("dependencies_file", "dependencies.json"),
                "error": f"{type(exc).__name__}: {exc}",
            }
            dependency_findings = [
                make_finding(
                    "SYSTEM_EXCEPTION",
                    "system",
                    "dependencies",
                    expected="dependency check completes",
                    actual=f"{type(exc).__name__}: {exc}",
                    detail="依赖检查异常，已隔离该制品",
                )
            ]
        facts["dependencies"] = dependency_facts
        findings.extend(dependency_findings)

    return _finalize_artifact(
        {
            "artifact_id": artifact_id,
            "directory": artifact_dir.name,
            "facts": facts,
        },
        findings,
        policy,
    )


def review_batch(
    artifacts_dir: Path,
    policy: dict[str, Any],
    allowlist: dict[str, Any],
    policy_path: Path,
    allowlist_path: Path,
) -> dict[str, Any]:
    if not artifacts_dir.is_dir():
        raise FileNotFoundError(f"制品目录不存在: {artifacts_dir}")

    input_manifest = build_input_manifest(artifacts_dir, policy_path, allowlist_path)
    policy_sha256 = sha256_file(policy_path)
    allowlist_sha256 = sha256_file(allowlist_path)
    batch_id, input_fingerprint = compute_batch_id(
        input_manifest, policy_sha256, allowlist_sha256
    )

    artifacts: list[dict[str, Any]] = []
    for artifact_dir in _iter_artifact_dirs(artifacts_dir):
        try:
            artifacts.append(review_artifact(artifact_dir, policy, allowlist))
        except Exception as exc:  # noqa: BLE001 - isolate one artifact, keep the batch
            artifact_id = artifact_dir.name
            facts = {
                "artifact_id": artifact_id,
                "artifact_class": "unknown",
                "directory": artifact_dir.name,
                "record_present": False,
                "record_sha256": None,
                "error": f"{type(exc).__name__}: {exc}",
            }
            findings = [
                make_finding(
                    "SYSTEM_EXCEPTION",
                    "system",
                    "artifact",
                    expected="artifact review completes",
                    actual=f"{type(exc).__name__}: {exc}",
                    detail="制品审核异常，已隔离该制品",
                )
            ]
            artifacts.append(
                _finalize_artifact(
                    {
                        "artifact_id": artifact_id,
                        "directory": artifact_dir.name,
                        "facts": facts,
                    },
                    findings,
                    policy,
                )
            )

    counts = Counter(item["artifact_id"] for item in artifacts)
    duplicates = {artifact_id for artifact_id, count in counts.items() if count > 1}
    if duplicates:
        for artifact in artifacts:
            original_id = artifact["artifact_id"]
            if original_id not in duplicates:
                continue
            new_id = f"{original_id}#{artifact['directory']}"
            artifact["facts"]["artifact_id"] = new_id
            artifact["facts"]["original_artifact_id"] = original_id
            findings = list(artifact["findings"])
            findings.append(
                make_finding(
                    "INPUT_ARTIFACT_ID_DUPLICATE",
                    "input",
                    "artifact_id",
                    expected="unique artifact_id within batch",
                    actual=original_id,
                    detail="制品编号在本批次重复，账本使用 编号#目录 作为唯一键并隔离",
                )
            )
            _finalize_artifact(artifact, findings, policy)

    artifacts.sort(key=lambda item: item["artifact_id"])
    summary = {
        "total": len(artifacts),
        "admit": sum(1 for item in artifacts if item["decision"] == "admit"),
        "manual_review": sum(
            1 for item in artifacts if item["decision"] == "manual_review"
        ),
        "isolate": sum(1 for item in artifacts if item["decision"] == "isolate"),
    }
    return {
        "schema_version": SCHEMA_VERSION,
        "batch_id": batch_id,
        "input_fingerprint": input_fingerprint,
        "policy_sha256": policy_sha256,
        "allowlist_sha256": allowlist_sha256,
        "input_manifest": input_manifest,
        "policy": policy,
        "allowlist": allowlist,
        "artifacts": artifacts,
        "summary": summary,
    }
