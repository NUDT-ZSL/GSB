#!/usr/bin/env python3
"""Generate deterministic offline build-retry fixtures."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any, Optional


SEED = 20261202
WINDOW_ORIGIN_MS = 1_796_083_200_000


def digest_for(request_id: str, size: int) -> str:
    payload = f"{SEED}:{request_id}:{size}".encode("utf-8")
    return "sha256:" + hashlib.sha256(payload).hexdigest()


def generate_sample() -> dict[str, Any]:
    requests: list[dict[str, Any]] = []
    logs: list[dict[str, Any]] = []
    events: list[dict[str, Any]] = []
    log_counter = 0
    event_counter = 0

    def add_request(
        request_id: str,
        sequence: int,
        method: str,
        artifact_name: str,
        size: int = 0,
        *,
        with_digest: bool = False,
        with_key: bool = False,
        key_matches: bool = True,
        semantics: Optional[bool] = None,
    ) -> None:
        record: dict[str, Any] = {
            "request_id": request_id,
            "sequence": sequence,
            "method": method,
            "artifact_url": f"https://repo.example/{artifact_name}",
            "body_total_bytes": size,
        }
        digest = digest_for(request_id, size) if with_digest else ""
        if digest:
            record["body_sha256"] = digest
        if with_key:
            record["idempotency_key"] = (
                digest if key_matches else digest_for(request_id + ":wrong", size)
            )
        if semantics is not None:
            record["method_semantics_allowed"] = semantics
        requests.append(record)

    def add_attempt(
        request_id: str,
        attempt: int,
        timestamp_offset_ms: int,
        outcome: str,
        *,
        status_code: Optional[int] = None,
        sent_bytes: int = 0,
        body_total_bytes: Optional[int] = None,
        headers_complete: bool = True,
        header_bytes: int = 0,
        interrupted: bool = False,
        event_type: Optional[str] = None,
    ) -> None:
        nonlocal log_counter, event_counter
        log_counter += 1
        log_id = f"log-{log_counter:03d}"
        event_id = None
        if event_type is not None:
            event_counter += 1
            event_id = f"evt-{event_counter:03d}"
        record: dict[str, Any] = {
            "log_id": log_id,
            "request_id": request_id,
            "attempt": attempt,
            "timestamp_ms": WINDOW_ORIGIN_MS + timestamp_offset_ms,
            "sent_bytes": sent_bytes,
            "status_code": status_code,
            "outcome": outcome,
            "response_headers_complete": headers_complete,
            "response_header_bytes": header_bytes,
            "connection_interrupted": interrupted,
        }
        if body_total_bytes is not None:
            record["body_total_bytes"] = body_total_bytes
        if event_id is not None:
            record["event_id"] = event_id
            record["error_type"] = event_type
        logs.append(record)
        if event_id is not None:
            events.append(
                {
                    "event_id": event_id,
                    "request_id": request_id,
                    "attempt": attempt,
                    "timestamp_ms": WINDOW_ORIGIN_MS + timestamp_offset_ms,
                    "event_type": event_type,
                    "status_code": status_code,
                }
            )

    add_request("req-001", 1, "GET", "artifacts/checksums.txt")
    add_attempt(
        "req-001",
        0,
        1_000,
        "success",
        status_code=200,
        headers_complete=True,
        header_bytes=180,
    )

    add_request("req-002", 2, "GET", "artifacts/lib-core-2.4.1.tgz")
    add_attempt(
        "req-002",
        0,
        10_000,
        "failure",
        headers_complete=False,
        interrupted=True,
        event_type="connection_reset",
    )
    add_attempt("req-002", 1, 10_500, "success", status_code=200, header_bytes=180)

    add_request(
        "req-003",
        3,
        "PATCH",
        "artifacts/app-metadata.json",
        4_096,
        with_digest=True,
        with_key=True,
        key_matches=False,
    )
    add_attempt(
        "req-003",
        0,
        11_000,
        "failure",
        sent_bytes=1_024,
        body_total_bytes=4_096,
        headers_complete=False,
        header_bytes=12,
        interrupted=True,
        event_type="connection_reset",
    )

    add_request(
        "req-004",
        4,
        "PATCH",
        "artifacts/config-bundle.json",
        8_192,
        with_digest=True,
        with_key=True,
    )
    add_attempt(
        "req-004",
        0,
        14_000,
        "failure",
        sent_bytes=2_048,
        body_total_bytes=8_192,
        headers_complete=False,
        header_bytes=48,
        interrupted=True,
        event_type="connection_reset",
    )

    add_request(
        "req-005",
        5,
        "PUT",
        "artifacts/toolchain.tar.zst",
        16_384,
        with_digest=True,
        semantics=True,
    )
    add_attempt(
        "req-005",
        0,
        13_000,
        "failure",
        status_code=503,
        sent_bytes=16_384,
        body_total_bytes=16_384,
        headers_complete=True,
        header_bytes=260,
        event_type="http_503",
    )
    add_attempt(
        "req-005",
        1,
        13_500,
        "failure",
        sent_bytes=16_384,
        body_total_bytes=16_384,
        headers_complete=False,
        interrupted=True,
        event_type="read_timeout",
    )
    add_attempt(
        "req-005",
        2,
        14_000,
        "success",
        status_code=201,
        sent_bytes=16_384,
        body_total_bytes=16_384,
        headers_complete=True,
        header_bytes=210,
    )

    add_request(
        "req-006",
        6,
        "DELETE",
        "artifacts/release-index.json",
        1_024,
        with_digest=True,
        semantics=True,
    )
    add_attempt(
        "req-006",
        0,
        12_000,
        "failure",
        sent_bytes=1_024,
        body_total_bytes=1_024,
        headers_complete=False,
        interrupted=True,
        event_type="read_timeout",
    )
    add_attempt(
        "req-006",
        1,
        12_500,
        "failure",
        sent_bytes=1_024,
        body_total_bytes=1_024,
        headers_complete=False,
        interrupted=True,
        event_type="connection_reset",
    )
    add_attempt(
        "req-006",
        2,
        13_000,
        "failure",
        status_code=503,
        sent_bytes=1_024,
        body_total_bytes=1_024,
        headers_complete=True,
        header_bytes=180,
        event_type="http_503",
    )
    add_attempt(
        "req-006",
        3,
        13_500,
        "failure",
        sent_bytes=1_024,
        body_total_bytes=1_024,
        headers_complete=False,
        interrupted=True,
        event_type="read_timeout",
    )

    add_request(
        "req-007",
        7,
        "POST",
        "artifacts/app-metadata.json",
        4_096,
        with_digest=True,
        with_key=True,
    )
    add_attempt(
        "req-007",
        0,
        15_000,
        "failure",
        sent_bytes=4_096,
        body_total_bytes=4_096,
        headers_complete=False,
        header_bytes=18,
        interrupted=True,
        event_type="connection_reset",
    )

    add_request("req-008", 8, "HEAD", "artifacts/lib-core-2.4.1.tgz")
    add_attempt(
        "req-008",
        0,
        20_000,
        "failure",
        status_code=502,
        headers_complete=True,
        header_bytes=170,
        event_type="http_502",
    )
    add_attempt(
        "req-008",
        1,
        20_500,
        "failure",
        status_code=503,
        headers_complete=True,
        header_bytes=180,
        event_type="http_503",
    )
    add_attempt("req-008", 2, 21_000, "success", status_code=200, header_bytes=160)

    add_request("req-009", 9, "GET", "artifacts/lib-core-2.4.1.tgz")
    add_attempt(
        "req-009",
        0,
        30_000,
        "failure",
        status_code=503,
        headers_complete=True,
        header_bytes=175,
        event_type="http_503",
    )

    add_request(
        "req-011",
        10,
        "PATCH",
        "artifacts/release-index.json",
        2_048,
        with_digest=True,
        with_key=True,
    )
    add_attempt(
        "req-011",
        0,
        22_000,
        "failure",
        sent_bytes=2_048,
        body_total_bytes=2_048,
        headers_complete=False,
        interrupted=True,
        event_type="connection_reset",
    )
    add_attempt(
        "req-011",
        1,
        22_500,
        "failure",
        sent_bytes=2_048,
        body_total_bytes=2_048,
        headers_complete=False,
        interrupted=True,
        event_type="read_timeout",
    )
    add_attempt(
        "req-011",
        2,
        23_000,
        "success",
        status_code=200,
        sent_bytes=2_048,
        body_total_bytes=2_048,
        headers_complete=True,
        header_bytes=190,
    )

    add_request(
        "req-012",
        11,
        "DELETE",
        "artifacts/toolchain.tar.zst",
        4_096,
        with_digest=True,
        semantics=False,
    )
    add_attempt(
        "req-012",
        0,
        14_500,
        "failure",
        status_code=502,
        sent_bytes=4_096,
        body_total_bytes=4_096,
        headers_complete=True,
        header_bytes=165,
        event_type="http_502",
    )

    add_request("req-013", 12, "GET", "artifacts/window-boundary.json")
    add_attempt(
        "req-013",
        0,
        299_999,
        "failure",
        headers_complete=False,
        interrupted=True,
        event_type="connection_reset",
    )
    add_attempt("req-013", 1, 299_999, "success", status_code=200, header_bytes=180)

    add_request("req-014", 13, "GET", "artifacts/window-boundary.json")
    add_attempt(
        "req-014",
        0,
        300_000,
        "failure",
        status_code=502,
        headers_complete=True,
        header_bytes=170,
        event_type="http_502",
    )
    add_attempt("req-014", 1, 300_100, "success", status_code=200, header_bytes=180)

    add_request("req-015", 14, "GET", "artifacts/window-boundary.json")
    add_attempt(
        "req-015",
        0,
        300_001,
        "failure",
        status_code=503,
        headers_complete=True,
        header_bytes=175,
        event_type="http_503",
    )
    add_attempt("req-015", 1, 300_100, "success", status_code=200, header_bytes=180)

    add_request("req-016", 15, "GET", "artifacts/window-boundary.json")
    add_attempt(
        "req-016",
        0,
        300_002,
        "failure",
        headers_complete=False,
        interrupted=True,
        event_type="read_timeout",
    )

    policy = {
        "seed": SEED,
        "max_retries": 3,
        "failure_window_seconds": 300,
        "persistent_failure_threshold": 3,
        "window_origin_epoch_ms": WINDOW_ORIGIN_MS,
        "transient_event_types": [
            "connection_reset",
            "read_timeout",
            "http_502",
            "http_503",
        ],
        "method_semantics": {"PUT": True, "DELETE": True},
    }
    return {
        "requests": requests,
        "proxy_logs": logs,
        "failure_events": events,
        "retry_policy": policy,
    }


def _jsonl(records: list[dict[str, Any]]) -> str:
    return (
        "\n".join(
            json.dumps(record, ensure_ascii=False, separators=(",", ":"))
            for record in records
        )
        + "\n"
    )


def write_sample(directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    sample = generate_sample()
    (directory / "requests.jsonl").write_bytes(
        _jsonl(sample["requests"]).encode("utf-8")
    )
    (directory / "proxy_logs.jsonl").write_bytes(
        _jsonl(sample["proxy_logs"]).encode("utf-8")
    )
    (directory / "failure_events.jsonl").write_bytes(
        _jsonl(sample["failure_events"]).encode("utf-8")
    )
    (directory / "retry_policy.json").write_bytes(
        json.dumps(
            sample["retry_policy"],
            ensure_ascii=False,
            indent=2,
        )
        .encode("utf-8")
        + b"\n"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate deterministic sample data")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path(__file__).resolve().parent / "sample_data",
    )
    args = parser.parse_args()
    write_sample(args.output_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
