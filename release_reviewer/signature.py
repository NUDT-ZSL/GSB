"""Detached HMAC-SHA256 signature verification.

The local deterministic profile uses HMAC-SHA256 because the exercise must run
with Python's standard library only.  The signed message, covered field list,
key identifier and signature value are all recorded so the verification can be
replayed independently.
"""

from __future__ import annotations

import hashlib
import hmac
from typing import Any

from .canonical import canonical_bytes, sha256_bytes
from .findings import make_finding


SIGNED_RECORD_FIELDS = {
    "artifact_id": "artifact_id",
    "sha256": "declared_sha256",
    "size": "declared_size",
    "pipeline_id": "pipeline_id",
    "build_number": "build_number",
    "commit": "commit",
}


def build_signing_message(
    signed: dict[str, Any], covered_fields: list[str]
) -> dict[str, Any]:
    return {field: signed.get(field) for field in covered_fields}


def compute_signature(
    key_hex: str, signed: dict[str, Any], covered_fields: list[str]
) -> str:
    message = canonical_bytes(build_signing_message(signed, covered_fields))
    return hmac.new(bytes.fromhex(key_hex), message, hashlib.sha256).hexdigest()


def verify_signature(
    artifact: dict[str, Any], signature_policy: dict[str, Any]
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    findings: list[dict[str, Any]] = []
    required_fields = sorted(
        str(item) for item in signature_policy.get("required_covered_fields", [])
    )
    expected_bytes = int(signature_policy.get("value_bytes", 32))
    expected_algorithm = str(signature_policy.get("algorithm", "HMAC-SHA256"))
    trusted_keys = signature_policy.get("trusted_keys", {})

    facts: dict[str, Any] = {
        "present": False,
        "algorithm": None,
        "key_id": None,
        "required_covered_fields": required_fields,
        "covered_fields": [],
        "value_hex_length": 0,
        "value_bytes": None,
        "value_sha256": None,
        "message_sha256": None,
        "verified": False,
        "signed": None,
        "content_mismatches": [],
    }

    signature = artifact.get("signature")
    if not isinstance(signature, dict):
        findings.append(
            make_finding(
                "SIG_MISSING",
                "signature",
                "signature",
                expected="detached signature object",
                actual=type(signature).__name__ if signature is not None else None,
                detail="制品记录中没有可核验的签名字节",
            )
        )
        return facts, findings

    facts["present"] = True
    algorithm = signature.get("algorithm")
    key_id = signature.get("key_id")
    value = signature.get("value")
    covered_fields = signature.get("covered_fields")
    signed = signature.get("signed")
    facts["algorithm"] = algorithm
    facts["key_id"] = key_id
    facts["signed"] = signed if isinstance(signed, dict) else None

    if not isinstance(covered_fields, list):
        covered_fields = []
    else:
        covered_fields = [item for item in covered_fields if isinstance(item, str)]
    facts["covered_fields"] = covered_fields

    if not isinstance(value, str) or not value.strip():
        facts["value_hex_length"] = 0
        findings.append(
            make_finding(
                "SIG_MISSING",
                "signature",
                "signature.value",
                expected=f"{expected_bytes * 2} hexadecimal characters",
                actual=value,
                detail="签名字节缺失或为空",
            )
        )
        return facts, findings

    value_clean = value.strip()
    facts["value_hex_length"] = len(value_clean)
    try:
        raw_signature = bytes.fromhex(value_clean)
    except ValueError:
        findings.append(
            make_finding(
                "SIG_TRUNCATED",
                "signature",
                "signature.value",
                expected=f"{expected_bytes * 2} hexadecimal characters",
                actual=f"{len(value_clean)} characters, non-hexadecimal",
                detail="签名字节不是合法十六进制，无法完成签名核验",
            )
        )
        return facts, findings

    facts["value_bytes"] = len(raw_signature)
    facts["value_sha256"] = sha256_bytes(raw_signature)
    if len(raw_signature) != expected_bytes:
        findings.append(
            make_finding(
                "SIG_TRUNCATED",
                "signature",
                "signature.value",
                expected=f"{expected_bytes} bytes / {expected_bytes * 2} hexadecimal characters",
                actual=f"{len(raw_signature)} bytes / {len(value_clean)} hexadecimal characters",
                detail="签名被截断或长度与签名策略不一致",
            )
        )
        return facts, findings

    if algorithm != expected_algorithm:
        findings.append(
            make_finding(
                "SIG_UNSUPPORTED_ALGORITHM",
                "signature",
                "signature.algorithm",
                expected=expected_algorithm,
                actual=algorithm,
                detail="签名算法不在准入策略允许范围内",
            )
        )
        return facts, findings

    if not isinstance(key_id, str) or key_id not in trusted_keys:
        findings.append(
            make_finding(
                "SIG_UNTRUSTED_KEY",
                "signature",
                "signature.key_id",
                expected=sorted(trusted_keys),
                actual=key_id,
                detail="签名密钥标识不在受信密钥表中",
            )
        )
        return facts, findings

    if not covered_fields:
        findings.append(
            make_finding(
                "SIG_COVERAGE_MISMATCH",
                "signature",
                "signature.covered_fields",
                expected=required_fields,
                actual=[],
                detail="签名未声明覆盖字段",
            )
        )
        return facts, findings

    if sorted(set(covered_fields)) != required_fields or len(set(covered_fields)) != len(
        covered_fields
    ):
        findings.append(
            make_finding(
                "SIG_COVERAGE_MISMATCH",
                "signature",
                "signature.covered_fields",
                expected=required_fields,
                actual=covered_fields,
                detail="签名覆盖字段集合与策略要求不一致",
            )
        )

    if not isinstance(signed, dict):
        findings.append(
            make_finding(
                "SIG_CONTENT_MISSING",
                "signature",
                "signature.signed",
                expected="object containing covered field values",
                actual=type(signed).__name__ if signed is not None else None,
                detail="签名覆盖内容缺失",
            )
        )
        return facts, findings

    missing_signed = [field for field in covered_fields if field not in signed]
    if missing_signed:
        findings.append(
            make_finding(
                "SIG_CONTENT_MISSING",
                "signature",
                "signature.signed",
                expected=covered_fields,
                actual=sorted(signed),
                detail=f"签名覆盖内容缺少字段: {', '.join(sorted(missing_signed))}",
            )
        )
        return facts, findings

    message = canonical_bytes(build_signing_message(signed, covered_fields))
    facts["message_sha256"] = sha256_bytes(message)
    expected_value = hmac.new(
        bytes.fromhex(str(trusted_keys[key_id])), message, hashlib.sha256
    ).digest()
    verified = hmac.compare_digest(expected_value, raw_signature)
    facts["verified"] = verified
    if not verified:
        findings.append(
            make_finding(
                "SIG_INVALID",
                "signature",
                "signature.value",
                expected="HMAC-SHA256 over canonical covered content",
                actual=f"value sha256={facts['value_sha256']}",
                detail="签名字节与覆盖内容不匹配",
            )
        )

    for field in covered_fields:
        record_field = SIGNED_RECORD_FIELDS.get(field)
        if record_field is None:
            continue
        record_value = artifact.get(record_field)
        signed_value = signed.get(field)
        if signed_value != record_value:
            facts["content_mismatches"].append(
                {
                    "field": field,
                    "record_value": record_value,
                    "signed_value": signed_value,
                }
            )
            findings.append(
                make_finding(
                    "SIG_CONTENT_MISMATCH",
                    "signature",
                    f"signature.signed.{field}",
                    expected=record_value,
                    actual=signed_value,
                    detail="签名覆盖内容与制品记录声明不一致",
                )
            )

    return facts, findings
