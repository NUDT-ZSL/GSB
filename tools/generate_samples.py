#!/usr/bin/env python3
"""Generate deterministic sample artifacts and expected decisions.

This script writes the checked-in sample bundle under ``samples/``.  It is kept
in the repository so reviewers can regenerate every byte and compare the
resulting ledger digest.
"""

from __future__ import annotations

import copy
import hashlib
import json
import shutil
import sys
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from release_reviewer.canonical import pretty_json, sha256_bytes, sha256_json  # noqa: E402
from release_reviewer.signature import compute_signature  # noqa: E402


POLICY_PATH = ROOT / "samples" / "policy" / "admission_policy.json"
ARTIFACTS_ROOT = ROOT / "samples" / "artifacts"
EXPECTED_PATH = ROOT / "samples" / "expected-decisions.json"


MATERIALS = [
    {
        "name": "openssl",
        "version": "3.0.2",
        "license": "Apache-2.0",
        "supplier": "approved",
        "material_id": "MAT-OPENSSL-3.0.2",
    },
    {
        "name": "zlib",
        "version": "1.3.1",
        "license": "Zlib",
        "supplier": "approved",
        "material_id": "MAT-ZLIB-1.3.1",
    },
    {
        "name": "sqlite",
        "version": "3.45.1",
        "license": "Public-Domain",
        "supplier": "approved",
        "material_id": "MAT-SQLITE-3.45.1",
    },
    {
        "name": "tomli",
        "version": "2.0.1",
        "license": "MIT",
        "supplier": "approved",
        "material_id": "MAT-TOMLI-2.0.1",
    },
    {
        "name": "cryptography",
        "version": "42.0.5",
        "license": "Apache-2.0",
        "supplier": "approved",
        "material_id": "MAT-CRYPTOGRAPHY-42.0.5",
    },
]

DEPENDENCIES = [
    {"name": "openssl", "version": "3.0.2", "license": "Apache-2.0"},
    {"name": "zlib", "version": "1.3.1", "license": "Zlib"},
    {"name": "sqlite", "version": "3.45.1", "license": "Public-Domain"},
    {"name": "tomli", "version": "2.0.1", "license": "MIT"},
    {"name": "cryptography", "version": "42.0.5", "license": "Apache-2.0"},
]

PIPELINES = {
    "engine-borescope": "pipe-borescope-release-v3",
    "workcard-signature": "pipe-workcard-signer-v2",
    "material-acceptance": "pipe-material-gateway-v4",
}


SAMPLE_SPECS: list[dict[str, Any]] = [
    {
        "artifact_id": "ENG-BORE-001",
        "name": "发动机孔探辅助软件",
        "artifact_class": "engine-borescope",
        "build_number": "B-ENG-2026-0001",
        "scenario": "clean",
        "expected_decision": "admit",
        "expected_findings": [],
    },
    {
        "artifact_id": "ENG-BORE-002",
        "name": "发动机孔探辅助软件-内容替换样本",
        "artifact_class": "engine-borescope",
        "build_number": "B-ENG-2026-0002",
        "scenario": "payload_tampered",
        "expected_decision": "isolate",
        "expected_findings": ["DIGEST_MISMATCH"],
    },
    {
        "artifact_id": "ENG-BORE-003",
        "name": "发动机孔探辅助软件-签名截断样本",
        "artifact_class": "engine-borescope",
        "build_number": "B-ENG-2026-0003",
        "scenario": "signature_truncated",
        "expected_decision": "isolate",
        "expected_findings": ["SIG_TRUNCATED"],
    },
    {
        "artifact_id": "ENG-BORE-004",
        "name": "发动机孔探辅助软件-签名覆盖范围样本",
        "artifact_class": "engine-borescope",
        "build_number": "B-ENG-2026-0004",
        "scenario": "signature_coverage_mismatch",
        "expected_decision": "isolate",
        "expected_findings": ["SIG_COVERAGE_MISMATCH"],
    },
    {
        "artifact_id": "TASK-SIGN-001",
        "name": "工卡电子签署服务",
        "artifact_class": "workcard-signature",
        "build_number": "B-TASK-2026-0001",
        "scenario": "clean",
        "expected_decision": "admit",
        "expected_findings": [],
    },
    {
        "artifact_id": "TASK-SIGN-002",
        "name": "工卡电子签署服务-来源流水线不一致样本",
        "artifact_class": "workcard-signature",
        "build_number": "B-TASK-2026-0002",
        "scenario": "provenance_pipeline_mismatch",
        "expected_decision": "manual_review",
        "expected_findings": ["PROV_FIELD_MISMATCH"],
    },
    {
        "artifact_id": "TASK-SIGN-003",
        "name": "工卡电子签署服务-越界依赖样本",
        "artifact_class": "workcard-signature",
        "build_number": "B-TASK-2026-0003",
        "scenario": "dependency_not_allowlisted",
        "expected_decision": "isolate",
        "expected_findings": ["DEP_NOT_ALLOWLISTED"],
    },
    {
        "artifact_id": "TASK-SIGN-004",
        "name": "工卡电子签署服务-签署内容偏离样本",
        "artifact_class": "workcard-signature",
        "build_number": "B-TASK-2026-0004",
        "scenario": "signature_content_mismatch",
        "expected_decision": "isolate",
        "expected_findings": ["SIG_CONTENT_MISMATCH"],
    },
    {
        "artifact_id": "MAT-ACCEPT-001",
        "name": "航材验收接口",
        "artifact_class": "material-acceptance",
        "build_number": "B-MAT-2026-0001",
        "scenario": "clean",
        "expected_decision": "admit",
        "expected_findings": [],
    },
    {
        "artifact_id": "MAT-ACCEPT-002",
        "name": "航材验收接口-许可标识缺失样本",
        "artifact_class": "material-acceptance",
        "build_number": "B-MAT-2026-0002",
        "scenario": "dependency_license_missing",
        "expected_decision": "isolate",
        "expected_findings": ["DEP_LICENSE_MISSING"],
    },
    {
        "artifact_id": "MAT-ACCEPT-003",
        "name": "航材验收接口-空来源证明样本",
        "artifact_class": "material-acceptance",
        "build_number": "B-MAT-2026-0003",
        "scenario": "provenance_empty",
        "expected_decision": "isolate",
        "expected_findings": ["PROV_EMPTY", "DEP_MATERIALS_UNAVAILABLE"],
    },
    {
        "artifact_id": "MAT-ACCEPT-004",
        "name": "航材验收接口-签名字节缺失样本",
        "artifact_class": "material-acceptance",
        "build_number": "B-MAT-2026-0004",
        "scenario": "signature_missing",
        "expected_decision": "isolate",
        "expected_findings": ["SIG_MISSING"],
    },
    {
        "artifact_id": "MAT-ACCEPT-005",
        "name": "航材验收接口-重复依赖与空白许可样本",
        "artifact_class": "material-acceptance",
        "build_number": "B-MAT-2026-0005",
        "scenario": "dependency_duplicate_and_blank_license",
        "expected_decision": "isolate",
        "expected_findings": ["DEP_DUPLICATE", "DEP_LICENSE_MISSING"],
    },
    {
        "artifact_id": "MAT-ACCEPT-006",
        "name": "航材验收接口-依赖未出现在物料段样本",
        "artifact_class": "material-acceptance",
        "build_number": "B-MAT-2026-0006",
        "scenario": "dependency_missing_from_materials",
        "expected_decision": "manual_review",
        "expected_findings": ["DEP_MATERIAL_MISMATCH"],
    },
    {
        "artifact_id": "MAT-ACCEPT-007",
        "name": "航材验收接口-构建编号无法回指样本",
        "artifact_class": "material-acceptance",
        "build_number": "B-MAT-2026-0007",
        "scenario": "provenance_build_unlinked",
        "expected_decision": "manual_review",
        "expected_findings": ["PROV_BUILD_UNLINKED", "PROV_FIELD_MISMATCH"],
    },
    {
        "artifact_id": "MAT-ACCEPT-008",
        "name": "航材验收接口-来源制品摘要不一致样本",
        "artifact_class": "material-acceptance",
        "build_number": "B-MAT-2026-0008",
        "scenario": "provenance_artifact_digest_mismatch",
        "expected_decision": "isolate",
        "expected_findings": ["PROV_FIELD_MISMATCH"],
    },
]


def _commit_for(artifact_id: str) -> str:
    return hashlib.sha256(f"commit:{artifact_id}".encode("utf-8")).hexdigest()[:40]


def _payload_for(artifact_id: str) -> bytes:
    return (
        b"AV-MAINT-ARTIFACT\x00"
        + artifact_id.encode("ascii")
        + b"\x00version=1.0.0\x00"
        + bytes(range(256))
    )


def _build_log(
    artifact_id: str, pipeline_id: str, build_number: str, commit: str
) -> dict[str, Any]:
    return {
        "artifact_id": artifact_id,
        "build_number": build_number,
        "commit": commit,
        "events": [
            {"step": "checkout", "status": "ok"},
            {"step": "build", "status": "ok"},
            {"step": "unit-test", "status": "ok"},
            {"step": "sign", "status": "ok"},
        ],
        "log_format": "canonical-json-v1",
        "pipeline_id": pipeline_id,
    }


def _write_json(path: Path, value: Any) -> str:
    text = pretty_json(value)
    path.write_text(text, encoding="utf-8")
    return sha256_bytes(text.encode("utf-8"))


def generate_artifact(spec: dict[str, Any], signing_key: str) -> dict[str, Any]:
    artifact_id = spec["artifact_id"]
    artifact_dir = ARTIFACTS_ROOT / artifact_id
    artifact_dir.mkdir(parents=True, exist_ok=True)

    pipeline_id = PIPELINES[spec["artifact_class"]]
    build_number = spec["build_number"]
    commit = _commit_for(artifact_id)
    payload = _payload_for(artifact_id)
    dependencies = copy.deepcopy(DEPENDENCIES)
    materials = copy.deepcopy(MATERIALS)

    scenario = spec["scenario"]
    if scenario == "dependency_not_allowlisted":
        dependencies.append(
            {"name": "libunsafe", "version": "0.9.1", "license": "GPL-3.0-only"}
        )
        materials.append(
            {
                "name": "libunsafe",
                "version": "0.9.1",
                "license": "GPL-3.0-only",
                "supplier": "unapproved",
                "material_id": "MAT-LIBUNSAFE-0.9.1",
            }
        )
    elif scenario == "dependency_license_missing":
        for item in dependencies:
            if item["name"] == "zlib":
                item["license"] = ""
    elif scenario == "dependency_duplicate_and_blank_license":
        dependencies.append({"name": "zlib", "version": "1.3.1", "license": ""})
    elif scenario == "dependency_missing_from_materials":
        materials = [item for item in materials if item["name"] != "tomli"]

    build_log = _build_log(artifact_id, pipeline_id, build_number, commit)
    build_log_sha = _write_json(artifact_dir / "build-log.json", build_log)

    provenance: dict[str, Any] = {
        "schema_version": "1.0",
        "provenance_type": "local-in-toto-like-v1",
        "pipeline_id": pipeline_id,
        "build_number": build_number,
        "commit": commit,
        "build_log_sha256": build_log_sha,
        "artifact": {
            "artifact_id": artifact_id,
            "sha256": sha256_bytes(payload),
            "size": len(payload),
            "build_number": build_number,
        },
        "materials": materials,
    }
    if scenario == "provenance_pipeline_mismatch":
        provenance["pipeline_id"] = "pipe-unapproved-shadow-v1"
    elif scenario == "provenance_empty":
        provenance = {}
    elif scenario == "provenance_artifact_digest_mismatch":
        provenance["artifact"]["sha256"] = sha256_bytes(b"shadow-payload")
    elif scenario == "provenance_build_unlinked":
        provenance["artifact"]["build_number"] = "B-MAT-2026-9999"
    _write_json(artifact_dir / "provenance.json", provenance)

    _write_json(
        artifact_dir / "dependencies.json",
        {
            "schema_version": "1.0",
            "manifest_type": "local-dependency-list-v1",
            "dependencies": dependencies,
        },
    )

    signed = {
        "artifact_id": artifact_id,
        "sha256": sha256_bytes(payload),
        "size": len(payload),
        "pipeline_id": pipeline_id,
        "build_number": build_number,
        "commit": commit,
    }
    covered_fields = [
        "artifact_id",
        "sha256",
        "size",
        "pipeline_id",
        "build_number",
        "commit",
    ]
    if scenario == "signature_coverage_mismatch":
        covered_fields = ["artifact_id", "sha256", "size"]
    elif scenario == "signature_content_mismatch":
        signed["sha256"] = sha256_bytes(b"alternate-signed-payload")
    signature_value = compute_signature(signing_key, signed, covered_fields)
    if scenario == "signature_truncated":
        signature_value = signature_value[:20]
    elif scenario == "signature_missing":
        signature_value = ""

    record = {
        "schema_version": "1.0",
        "artifact_id": artifact_id,
        "name": spec["name"],
        "artifact_class": spec["artifact_class"],
        "version": "1.0.0",
        "payload": "payload.bin",
        "declared_sha256": sha256_bytes(payload),
        "declared_size": len(payload),
        "pipeline_id": pipeline_id,
        "build_number": build_number,
        "commit": commit,
        "build_log_sha256": build_log_sha,
        "provenance_file": "provenance.json",
        "build_log_file": "build-log.json",
        "dependencies_file": "dependencies.json",
        "signature": {
            "algorithm": "HMAC-SHA256",
            "key_id": "av-release-hmac-v1",
            "covered_fields": covered_fields,
            "signed": signed,
            "value": signature_value,
        },
    }
    _write_json(artifact_dir / "artifact.json", record)

    if scenario == "payload_tampered":
        tampered = bytearray(payload)
        tampered[-1] ^= 0xFF
        (artifact_dir / "payload.bin").write_bytes(bytes(tampered))
    else:
        (artifact_dir / "payload.bin").write_bytes(payload)

    return {
        "artifact_id": artifact_id,
        "scenario": scenario,
        "expected_decision": spec["expected_decision"],
        "expected_findings": spec["expected_findings"],
        "record_sha256": sha256_json(record),
    }


def main() -> int:
    policy = json.loads(POLICY_PATH.read_text(encoding="utf-8"))
    signing_key = policy["signature"]["trusted_keys"]["av-release-hmac-v1"]
    if ARTIFACTS_ROOT.exists():
        shutil.rmtree(ARTIFACTS_ROOT)
    ARTIFACTS_ROOT.mkdir(parents=True)

    expected = []
    for spec in SAMPLE_SPECS:
        expected.append(generate_artifact(spec, signing_key))
    EXPECTED_PATH.write_text(
        pretty_json(
            {
                "schema_version": "1.0",
                "batch_profile": "aviation-maintenance-release-samples",
                "artifacts": expected,
            }
        ),
        encoding="utf-8",
    )
    print(f"generated {len(expected)} artifacts under {ARTIFACTS_ROOT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
