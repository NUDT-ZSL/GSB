"""Standard HMAC-SHA256 signature vector self-test."""

from __future__ import annotations

import hashlib
import hmac
from pathlib import Path
from typing import Any

from .canonical import read_json


def verify_signature_vectors(path: Path) -> list[dict[str, Any]]:
    document = read_json(path)
    if not isinstance(document, dict) or not isinstance(document.get("vectors"), list):
        raise ValueError("签名向量文件缺少 vectors 列表")
    results: list[dict[str, Any]] = []
    for index, vector in enumerate(document["vectors"]):
        if not isinstance(vector, dict):
            raise ValueError(f"vectors[{index}] 必须是对象")
        vector_id = vector.get("id", f"vector-{index}")
        key_hex = vector.get("key_hex")
        message_hex = vector.get("message_hex")
        expected = vector.get("expected_hex")
        if not isinstance(key_hex, str) or not isinstance(message_hex, str):
            raise ValueError(f"签名向量 {vector_id} 缺少 key_hex/message_hex")
        if not isinstance(expected, str):
            raise ValueError(f"签名向量 {vector_id} 缺少 expected_hex")
        actual = hmac.new(
            bytes.fromhex(key_hex), bytes.fromhex(message_hex), hashlib.sha256
        ).hexdigest()
        results.append(
            {
                "id": vector_id,
                "expected_hex": expected.lower(),
                "actual_hex": actual,
                "match": hmac.compare_digest(expected.lower(), actual),
            }
        )
    return results
