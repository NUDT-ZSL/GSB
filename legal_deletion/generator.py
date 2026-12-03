"""Deterministic legal citation and deletion-event sample generator."""

from __future__ import annotations

import random
from pathlib import Path
from typing import Any

from .util import sha256_json, sha256_text, write_json

DEFAULT_SEED = 20261204
DEFAULT_RETENTION = 2
DEFAULT_BATCH_SIZE = 2

_SNAPSHOT_KINDS = {
    "snapshot",
    "cross_version",
    "citation",
    "case",
    "case_association",
    "case_link",
    "case_snapshot",
}


def _decide(inbound: list[dict[str, Any]]) -> tuple[str, int, str]:
    if not inbound:
        return "deletable", 0, "none"
    has_snapshot = any(
        str(item.get("kind", "")).strip().lower() in _SNAPSHOT_KINDS for item in inbound
    )
    if has_snapshot:
        return "protected_snapshot", 1, "snapshot"
    return "protected_collaborator", 2, "collaborator"


def _build_truth(
    references: list[dict[str, Any]], requests: list[dict[str, Any]]
) -> dict[str, Any]:
    inbound_by_target: dict[str, list[dict[str, Any]]] = {}
    for reference in references:
        inbound_by_target.setdefault(reference["target_version_id"], []).append(reference)

    by_request: dict[str, Any] = {}
    snapshot_versions: set[str] = set()
    collaborator_versions: set[str] = set()
    for request in requests:
        target = request["target_version_id"]
        inbound = sorted(
            inbound_by_target.get(target, []),
            key=lambda item: item["reference_id"],
        )
        decision, code, priority = _decide(inbound)
        protected_refs = [
            {
                "reference_id": item["reference_id"],
                "source_version_id": item["source_version_id"],
                "target_version_id": item["target_version_id"],
                "kind": item["kind"],
                "category": (
                    "snapshot"
                    if item["kind"] in _SNAPSHOT_KINDS
                    else "collaborator"
                ),
                "actor_id": item.get("actor_id"),
            }
            for item in inbound
        ]
        protected_versions = [target] if inbound else []
        if priority == "snapshot":
            snapshot_versions.add(target)
        elif priority == "collaborator":
            collaborator_versions.add(target)
        by_request[request["request_id"]] = {
            "request_id": request["request_id"],
            "target_version_id": target,
            "decision": decision,
            "decision_code": code,
            "protection_priority": priority,
            "protected_refs": protected_refs,
            "protected_ref_ids": [item["reference_id"] for item in protected_refs],
            "protected_ref_sources": sorted(
                {item["source_version_id"] for item in protected_refs}
            ),
            "protected_versions": protected_versions,
        }

    return {
        "schema_version": 1,
        "calculation": "inbound-reference-direction",
        "by_request": by_request,
        "protected_version_sets": {
            "snapshot": sorted(snapshot_versions),
            "collaborator": sorted(collaborator_versions),
            "union": sorted(snapshot_versions | collaborator_versions),
        },
    }


def generate(seed: int = DEFAULT_SEED) -> dict[str, Any]:
    rng = random.Random(seed)
    statutes = [f"LAW-{number:03d}" for number in range(1, 7)]
    cases = ["CASE-001", "CASE-002"]

    document_objects: list[dict[str, Any]] = []
    versions_by_id: dict[str, dict[str, Any]] = {}
    for object_index, object_id in enumerate(statutes, start=1):
        title = f"法律条文对象 {object_index:02d}"
        versions = []
        for version_no in range(1, 5):
            version_id = f"VER-{object_id}-V{version_no}"
            content = (
                f"{title}｜第 {version_no} 版｜"
                f"修订批次 {rng.randrange(1000, 9999)}｜"
                f"条款编号 {object_id}-{version_no}"
            )
            version = {
                "version_id": version_id,
                "version_no": version_no,
                "content": content,
                "checksum": sha256_text(content),
                "published_at": version_no,
                "title": f"{title}（第{version_no}版）",
            }
            versions.append(version)
            versions_by_id[version_id] = {**version, "object_id": object_id}
        document_objects.append(
            {
                "object_id": object_id,
                "title": title,
                "kind": "statute",
                "current_version_id": f"VER-{object_id}-V4",
                "versions": versions,
            }
        )

    for case_index, case_id in enumerate(cases, start=1):
        title = f"判例关联对象 {case_index:02d}"
        versions = []
        for version_no in range(1, 3):
            version_id = f"VER-{case_id}-V{version_no}"
            content = (
                f"{title}｜裁判要旨第 {version_no} 版｜"
                f"案号 {2026000 + case_index * 10 + version_no}"
            )
            version = {
                "version_id": version_id,
                "version_no": version_no,
                "content": content,
                "checksum": sha256_text(content),
                "published_at": 10 + case_index * 2 + version_no,
                "title": f"{title}（第{version_no}版）",
            }
            versions.append(version)
            versions_by_id[version_id] = {**version, "object_id": case_id}
        document_objects.append(
            {
                "object_id": case_id,
                "title": title,
                "kind": "case",
                "current_version_id": f"VER-{case_id}-V2",
                "versions": versions,
            }
        )

    edge_specs: list[tuple[str, str, str, str | None, str]] = [
        ("VER-LAW-001-V3", "VER-LAW-001-V1", "cross_version", None, "后续条文保留旧版快照"),
        ("VER-LAW-001-V4", "VER-LAW-001-V1", "collaborator", "COL-001", "同事收藏旧版"),
        ("VER-LAW-002-V4", "VER-LAW-002-V1", "favorite", "COL-002", "协作者书签"),
        ("VER-CASE-001-V1", "VER-LAW-003-V1", "case_association", None, "判例援引旧条文"),
        ("VER-LAW-004-V4", "VER-LAW-004-V1", "collection", "COL-003", "研究组收藏"),
        ("VER-LAW-004-V4", "VER-LAW-004-V1", "snapshot", None, "版本快照引用"),
        ("VER-LAW-005-V3", "VER-LAW-005-V2", "citation", None, "后续条文逐版引用"),
        ("VER-CASE-002-V2", "VER-LAW-005-V2", "case_link", None, "判例关联"),
        ("VER-LAW-006-V2", "VER-LAW-003-V2", "bookmark", "COL-004", "协作者书签"),
        ("VER-LAW-006-V4", "VER-LAW-006-V1", "collaborator", "COL-005", "同事收藏"),
        ("VER-LAW-001-V4", "VER-LAW-002-V3", "snapshot", None, "跨对象版本快照"),
        ("VER-LAW-002-V4", "VER-LAW-003-V3", "citation", None, "跨对象引用"),
        ("VER-LAW-003-V4", "VER-LAW-005-V3", "case_snapshot", None, "案例快照"),
        ("VER-LAW-004-V4", "VER-LAW-006-V3", "collaborator", "COL-006", "协作收藏"),
        ("VER-LAW-006-V4", "VER-LAW-004-V3", "snapshot", None, "跨版本快照"),
        ("VER-CASE-001-V2", "VER-LAW-006-V3", "case_association", None, "判例关联"),
    ]
    references = []
    for index, (source, target, kind, actor, context) in enumerate(edge_specs, start=1):
        references.append(
            {
                "reference_id": f"REF-{index:06d}",
                "source_version_id": source,
                "target_version_id": target,
                "kind": kind,
                "actor_id": actor,
                "context": context,
            }
        )

    request_specs = [
        ("LAW-001", 1),
        ("LAW-002", 1),
        ("LAW-003", 1),
        ("LAW-004", 1),
        ("LAW-005", 1),
        ("LAW-006", 1),
        ("LAW-001", 2),
        ("LAW-002", 2),
        ("LAW-003", 2),
        ("LAW-005", 2),
        ("LAW-004", 2),
        ("LAW-006", 2),
    ]
    requests = []
    for index, (object_id, version_no) in enumerate(request_specs, start=1):
        requests.append(
            {
                "request_id": f"DEL-{index:06d}",
                "target_version_id": f"VER-{object_id}-V{version_no}",
                "requested_at": 10 + index,
                "requested_by": f"EDITOR-{((index - 1) % 3) + 1:02d}",
                "reason": "新版本发布后的历史版本清理请求",
            }
        )

    truth = _build_truth(references, requests)
    version_objects = {
        "schema_version": 1,
        "seed": seed,
        "objects": document_objects,
    }
    reference_adjacency = {
        "schema_version": 1,
        "direction": "source_version_id -> target_version_id",
        "references": references,
    }
    deletion_requests = {
        "schema_version": 1,
        "seed": seed,
        "logical_time_unit": "tick",
        "retention_period": DEFAULT_RETENTION,
        "batch_size_max": DEFAULT_BATCH_SIZE,
        "requests": requests,
    }
    return {
        "version_objects": version_objects,
        "reference_adjacency": reference_adjacency,
        "deletion_requests": deletion_requests,
        "protected_truth": truth,
        "versions_by_id": versions_by_id,
    }


def _input_digests(files: dict[str, Any]) -> dict[str, str]:
    return {name: sha256_json(value) for name, value in sorted(files.items())}


def generate_to_directory(out_dir: str | Path, seed: int = DEFAULT_SEED) -> dict[str, Any]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    generated = generate(seed)
    files = {
        "version_objects.json": generated["version_objects"],
        "reference_adjacency.json": generated["reference_adjacency"],
        "deletion_requests.json": generated["deletion_requests"],
        "protected_truth.json": generated["protected_truth"],
    }
    for filename, value in files.items():
        write_json(out / filename, value)

    manifest = {
        "schema_version": 1,
        "generator": "legal_deletion.generator",
        "seed": seed,
        "files": sorted(files),
        "sha256": _input_digests(files),
        "sample_sha256": sha256_json(files),
    }
    write_json(out / "manifest.json", manifest)
    return {
        "out_dir": str(out),
        "seed": seed,
        "files": sorted([*files, "manifest.json"]),
        "manifest_sha256": manifest["sample_sha256"],
    }

