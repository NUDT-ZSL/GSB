#!/usr/bin/env python3
"""Exercise a running service with the deterministic video sample."""

from __future__ import annotations

import argparse
import json
import uuid
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent


def call(
    base_url: str,
    method: str,
    path: str,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, bytes, dict[str, str]]:
    request = Request(
        base_url.rstrip("/") + path,
        data=body if body is not None else b"",
        headers=headers or {},
        method=method,
    )
    with urlopen(request, timeout=30) as response:
        return (
            response.status,
            response.read(),
            {key.lower(): value for key, value in response.headers.items()},
        )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8080")
    args = parser.parse_args()

    vectors = json.loads((ROOT / "vectors.json").read_text(encoding="utf-8"))
    sample = vectors["vectors"]["video"]
    key = f"samples/demo-{uuid.uuid4().hex}.mp4"
    create_body = json.dumps(
        {
            "bucket": "pond-demo",
            "key": key,
            "content_type": sample["content_type"],
            "category": sample["category"],
            "expected_parts": sample["expected_parts"],
            "expected_merge_digest": sample["object_sha256"],
        }
    ).encode("utf-8")
    _, created_raw, _ = call(
        args.base_url,
        "POST",
        "/api/uploads",
        create_body,
        {"Content-Type": "application/json"},
    )
    created = json.loads(created_raw)
    session_id = created["session_id"]
    print(f"created {session_id} -> {created['upload_id']}")

    for part in reversed(sample["parts"]):
        data = (ROOT / part["file"]).read_bytes()
        status, response_raw, _ = call(
            args.base_url,
            "PUT",
            f"/api/uploads/{session_id}/parts/{part['part_number']}",
            data,
            {
                "Content-Type": "application/octet-stream",
                "X-Segment-Digest": part["digest"],
            },
        )
        response = json.loads(response_raw)
        print(
            f"part {part['part_number']} -> {status} "
            f"idempotent={response['idempotent']} "
            f"accepted={response['accepted_parts']}"
        )

    _, resume_raw, _ = call(
        args.base_url, "GET", f"/api/uploads/{session_id}"
    )
    resume = json.loads(resume_raw)
    print(
        f"resume accepted={resume['accepted_parts']} "
        f"missing={resume['missing_parts']}"
    )

    _, completed_raw, _ = call(
        args.base_url,
        "POST",
        f"/api/uploads/{session_id}/complete",
        b"{}",
        {"Content-Type": "application/json"},
    )
    completed = json.loads(completed_raw)
    print(
        f"completed version={completed['version_id']} "
        f"bytes={completed['size_bytes']} "
        f"digest={completed['object_sha256']}"
    )

    object_path = (
        f"/api/objects/{quote('pond-demo', safe='')}/{quote(key, safe='')}"
    )
    _, content, content_headers = call(
        args.base_url, "GET", object_path + "/content"
    )
    expected = (ROOT / sample["merged_file"]).read_bytes()
    assert content == expected, "retrieved object bytes differ from the sample"
    assert completed["object_sha256"] == sample["object_sha256"]
    print(
        f"content verified bytes={len(content)} "
        f"version={content_headers['x-object-version']}"
    )

    _, evidence_raw, _ = call(
        args.base_url, "GET", f"/api/uploads/{session_id}/evidence"
    )
    evidence = json.loads(evidence_raw)
    print(
        "evidence events="
        + ",".join(event["event_type"] for event in evidence["events"])
    )
    print("integrity=" + json.dumps(evidence["integrity"], sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

