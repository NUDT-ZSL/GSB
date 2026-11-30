#!/usr/bin/env python3
"""Build deterministic valid, tampered, expired, and replay fixtures."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from gateway.canonical import canonicalize_request, sign_request


FIXED_TIMESTAMP = 1_700_000_000
FIXED_SECRET = "fixture-shared-secret"
FIXED_KEY_ID = "fixture-key-01"
EMPTY_BODY = hashlib.sha256(b"").hexdigest()


def write_json(path: Path, value: object) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    output = root / "examples" / "generated"
    output.mkdir(parents=True, exist_ok=True)

    write_json(
        output / "fixture_config.json",
        {
            "time_window_seconds": 30,
            "clock_offset_seconds": 0,
            "keys": {FIXED_KEY_ID: FIXED_SECRET},
        },
    )
    base = sign_request(
        {
            "method": "POST",
            "path": "/v1/cross-hospital/records/query",
            "query": "ward_id=W-03&record_id=MR-1001",
            "body_sha256": EMPTY_BODY,
            "timestamp": str(FIXED_TIMESTAMP),
            "nonce": "fixture-nonce-valid-001",
            "key_id": FIXED_KEY_ID,
        },
        FIXED_SECRET,
    )
    write_json(output / "valid_request.json", base)

    tampered_query = dict(base)
    tampered_query["query"] = "ward_id=W-03&record_id=MR-9999&extra=1"
    write_json(output / "tampered_query.json", tampered_query)

    tampered_digest = dict(base)
    tampered_digest["body_sha256"] = hashlib.sha256(b"replaced").hexdigest()
    write_json(output / "tampered_body_digest.json", tampered_digest)

    expired = sign_request(
        {
            "method": "POST",
            "path": "/v1/cross-hospital/records/query",
            "query": "ward_id=W-03&record_id=MR-1001",
            "body_sha256": EMPTY_BODY,
            "timestamp": str(FIXED_TIMESTAMP - 120),
            "nonce": "fixture-nonce-expired-001",
            "key_id": FIXED_KEY_ID,
        },
        FIXED_SECRET,
    )
    write_json(output / "expired_request.json", expired)

    reused = sign_request(
        {
            "method": "POST",
            "path": "/v1/cross-hospital/records/query",
            "query": "ward_id=W-03&record_id=MR-1001",
            "body_sha256": EMPTY_BODY,
            "timestamp": str(FIXED_TIMESTAMP),
            "nonce": "fixture-nonce-reused-001",
            "key_id": FIXED_KEY_ID,
        },
        FIXED_SECRET,
    )
    write_json(output / "replay_request.json", reused)

    summary = {
        "fixture_logical_time": FIXED_TIMESTAMP,
        "window_seconds": 30,
        "key_id": FIXED_KEY_ID,
        "canonical_valid": canonicalize_request(base).canonical_string,
        "canonical_tampered": canonicalize_request(
            tampered_query
        ).canonical_string,
        "expected": {
            "valid_request": "ALLOW",
            "tampered_query": "SIGNATURE_MISMATCH",
            "tampered_body_digest": "SIGNATURE_MISMATCH",
            "expired_request": "TIMESTAMP_OUT_OF_WINDOW",
            "replay_request_first": "ALLOW",
            "replay_request_second": "DUPLICATE",
            "concurrent_same_nonce": "one ALLOW, all other requests DUPLICATE",
        },
    }
    write_json(output / "expected_results.json", summary)
    print(str(output))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
