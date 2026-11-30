"""Shared finding codes, error codes and ordering constants."""

from __future__ import annotations


SCHEMA_VERSION = "1.0"

STAGE_ORDER = [
    "signature",
    "digest",
    "provenance",
    "dependency",
    "input",
    "policy",
    "system",
]

STAGE_ZH = {
    "signature": "签名",
    "digest": "摘要",
    "provenance": "构建来源",
    "dependency": "依赖",
    "input": "输入",
    "policy": "策略",
    "system": "系统",
}

DECISION_ZH = {
    "admit": "准入",
    "manual_review": "人工复核",
    "isolate": "隔离",
}


ERROR_CODES = {
    # Input / batch structure
    "INPUT_ARTIFACT_RECORD_MISSING": "E_INPUT_001",
    "INPUT_JSON_INVALID": "E_INPUT_002",
    "INPUT_PAYLOAD_MISSING": "E_INPUT_003",
    "INPUT_FIELD_MISSING": "E_INPUT_004",
    "INPUT_ARTIFACT_ID_DUPLICATE": "E_INPUT_005",
    # Signature
    "SIG_MISSING": "E_SIG_001",
    "SIG_TRUNCATED": "E_SIG_002",
    "SIG_UNSUPPORTED_ALGORITHM": "E_SIG_003",
    "SIG_UNTRUSTED_KEY": "E_SIG_004",
    "SIG_COVERAGE_MISMATCH": "E_SIG_005",
    "SIG_INVALID": "E_SIG_006",
    "SIG_CONTENT_MISMATCH": "E_SIG_007",
    "SIG_CONTENT_MISSING": "E_SIG_008",
    # Digest
    "DIGEST_MISMATCH": "E_DIG_001",
    "SIZE_MISMATCH": "E_DIG_002",
    "DIGEST_DECLARED_MISSING": "E_DIG_003",
    # Provenance
    "PROV_FILE_MISSING": "E_PROV_001",
    "PROV_EMPTY": "E_PROV_002",
    "PROV_INVALID_JSON": "E_PROV_003",
    "PROV_FIELD_MISSING": "E_PROV_004",
    "PROV_FIELD_MISMATCH": "E_PROV_005",
    "PROV_BUILD_UNLINKED": "E_PROV_006",
    "PROV_LOG_MISSING": "E_PROV_007",
    "PROV_LOG_MISMATCH": "E_PROV_008",
    "PROV_LOG_INVALID": "E_PROV_009",
    "PROV_LOG_FIELD_MISMATCH": "E_PROV_010",
    "PROV_MATERIALS_INVALID": "E_PROV_011",
    # Dependencies
    "DEP_MANIFEST_MISSING": "E_DEP_001",
    "DEP_MANIFEST_INVALID": "E_DEP_002",
    "DEP_ENTRY_INVALID": "E_DEP_003",
    "DEP_DUPLICATE": "E_DEP_004",
    "DEP_LICENSE_MISSING": "E_DEP_005",
    "DEP_NOT_ALLOWLISTED": "E_DEP_006",
    "DEP_MATERIAL_MISMATCH": "E_DEP_007",
    "DEP_MATERIAL_LICENSE_MISSING": "E_DEP_008",
    "DEP_VERSION_CONFLICT": "E_DEP_009",
    "DEP_VERSION_MISSING": "E_DEP_010",
    "DEP_MATERIALS_UNAVAILABLE": "E_DEP_011",
    # Policy / system
    "POLICY_UNMAPPED_FINDING": "E_POL_001",
    "SYSTEM_EXCEPTION": "E_SYS_001",
}


def error_code(code: str) -> str:
    return ERROR_CODES.get(code, "E_GEN_000")
