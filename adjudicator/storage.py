"""Persisted artifact manifests, checksums and replay lookup."""

from __future__ import annotations

import hashlib
import os
import shutil
from typing import Dict, List

from .config import AggregationSpec, DetectionConfig, SPEC_ID_PATTERN
from .errors import NotFoundError
from .io_utils import (
    canonical_json_bytes,
    ensure_directory,
    read_json,
    write_json,
)
from .model import GroupKey, GroupValue, group_results_payload


ARTIFACT_PATHS = {
    "truth": "truth.json",
    "sort_run_ledger": "sort/run_ledger.json",
    "sort_merge_ledger": "sort/merge_ledger.json",
    "sort_groups": "sort/groups.json",
    "sort_landing": "sort/landing.json",
    "hash_segment_manifest": "hash/segment_manifest.json",
    "hash_partition_ledger": "hash/partition_ledger.json",
    "hash_groups": "hash/groups.json",
    "hash_landing": "hash/landing.json",
}


def config_fingerprint(
    detection: DetectionConfig, spec: AggregationSpec
) -> str:
    payload = {
        "detection": detection.as_dict(),
        "aggregation": spec.as_dict(),
    }
    return hashlib.sha256(canonical_json_bytes(payload)).hexdigest()


def sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def prepare_spec_storage(storage_dir: str, spec_id: str) -> str:
    ensure_directory(storage_dir)
    root = os.path.join(storage_dir, spec_id)
    if os.path.exists(root):
        shutil.rmtree(root)
    ensure_directory(root)
    return root


def _artifact_manifest(root: str) -> Dict[str, dict]:
    result: Dict[str, dict] = {}
    for name, relative in ARTIFACT_PATHS.items():
        path = os.path.join(root, relative)
        if os.path.exists(path):
            result[name] = {
                "relative_path": relative,
                "sha256": sha256_file(path),
                "size_bytes": os.path.getsize(path),
            }
    return result


def finalize_storage(
    root: str,
    storage_dir: str,
    detection: DetectionConfig,
    spec: AggregationSpec,
    truth: Dict[GroupKey, GroupValue],
    summary: dict,
    report: dict,
) -> dict:
    truth_payload = group_results_payload(truth, spec.group_key_mode)
    write_json(os.path.join(root, ARTIFACT_PATHS["truth"]), truth_payload)

    storage_info = {
        "spec_id": spec.spec_id,
        "directory": os.path.join(storage_dir, spec.spec_id)
        .replace(os.sep, "/"),
        "manifest": os.path.join(
            storage_dir, spec.spec_id, "manifest.json"
        ).replace(os.sep, "/"),
    }
    report_with_storage = dict(report)
    report_with_storage["storage"] = storage_info
    write_json(os.path.join(root, "report.json"), report_with_storage)

    artifacts = _artifact_manifest(root)
    manifest = {
        "format_version": 1,
        "spec_id": spec.spec_id,
        "dataset_id": detection.dataset_id,
        "config_fingerprint": config_fingerprint(detection, spec),
        "record_count": summary["record_count"],
        "group_key_cardinality": summary["group_key_cardinality"],
        "aggregation_spec": spec.as_dict(),
        "detection_config": detection.as_dict(),
        "artifacts": artifacts,
        "report": {
            "relative_path": "report.json",
            "sha256": sha256_file(os.path.join(root, "report.json")),
        },
    }
    write_json(os.path.join(root, "manifest.json"), manifest)
    return manifest


def replay_spec(storage_dir: str, spec_id: str) -> dict:
    if not SPEC_ID_PATTERN.fullmatch(spec_id):
        raise NotFoundError(
            f"aggregation specification not found: {spec_id}", "spec_id"
        )
    root = os.path.join(storage_dir, spec_id)
    manifest_path = os.path.join(root, "manifest.json")
    if not os.path.isfile(manifest_path):
        raise NotFoundError(
            f"aggregation specification not found: {spec_id}", "spec_id"
        )

    manifest = read_json(manifest_path)
    if manifest.get("spec_id") != spec_id:
        raise NotFoundError(
            f"aggregation specification not found: {spec_id}", "spec_id"
        )

    verified = True
    mismatches: List[dict] = []
    loaded: Dict[str, object] = {}
    for name, meta in manifest.get("artifacts", {}).items():
        path = os.path.join(root, meta["relative_path"])
        if not os.path.isfile(path):
            verified = False
            mismatches.append(
                {
                    "artifact": name,
                    "relative_path": meta["relative_path"],
                    "reason": "missing",
                }
            )
            continue
        actual_sha = sha256_file(path)
        if actual_sha != meta["sha256"]:
            verified = False
            mismatches.append(
                {
                    "artifact": name,
                    "relative_path": meta["relative_path"],
                    "reason": "checksum",
                    "expected_sha256": meta["sha256"],
                    "actual_sha256": actual_sha,
                }
            )
        try:
            loaded[name] = read_json(path)
        except Exception as exc:  # pragma: no cover - defensive for corrupt files
            verified = False
            mismatches.append(
                {
                    "artifact": name,
                    "relative_path": meta["relative_path"],
                    "reason": f"json: {exc}",
                }
            )

    report_meta = manifest.get("report", {})
    report_path = os.path.join(root, report_meta.get("relative_path", "report.json"))
    report = None
    if os.path.isfile(report_path):
        if sha256_file(report_path) != report_meta.get("sha256"):
            verified = False
            mismatches.append(
                {
                    "artifact": "report",
                    "relative_path": report_meta.get("relative_path"),
                    "reason": "checksum",
                }
            )
        report = read_json(report_path)

    return {
        "ok": True,
        "code": "OK",
        "spec_id": spec_id,
        "manifest": manifest,
        "verified_checksums": verified,
        "checksum_mismatches": mismatches,
        "artifacts": loaded,
        "report": report,
    }
