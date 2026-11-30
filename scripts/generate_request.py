#!/usr/bin/env python3
"""Generate a locally signed adjudication request envelope."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys
import time
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from gateway.canonical import canonicalize_request, sign_request


def load_secret(config_path: Path, key_id: str) -> str:
    config = json.loads(config_path.read_text(encoding="utf-8"))
    entry = (config.get("keys") or {}).get(key_id)
    if isinstance(entry, str):
        secret = entry
    elif isinstance(entry, dict):
        secret = entry.get("secret")
    else:
        secret = None
    if not isinstance(secret, str) or not secret:
        raise ValueError(f"key identifier {key_id!r} has no configured secret")
    return secret


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build and sign a canonical gateway request."
    )
    parser.add_argument("--config", default="config/gateway.json")
    parser.add_argument("--key-id", default="hospital-gateway-demo-01")
    parser.add_argument(
        "--secret",
        help="override the configured secret (never printed or persisted)",
    )
    parser.add_argument("--method", default="POST")
    parser.add_argument(
        "--path", default="/v1/cross-hospital/records/query"
    )
    parser.add_argument("--query", default="ward_id=W-03&record_id=MR-1001")
    parser.add_argument("--body", default="")
    parser.add_argument("--body-sha256")
    parser.add_argument(
        "--timestamp",
        help="epoch seconds; default is current local clock",
    )
    parser.add_argument("--nonce")
    parser.add_argument("--output")
    parser.add_argument("--pretty", action="store_true")
    parser.add_argument(
        "--show-canonical",
        action="store_true",
        help="write canonical string and digest to stderr",
    )
    args = parser.parse_args()

    config_path = Path(args.config)
    try:
        secret = (
            args.secret
            if args.secret is not None
            else load_secret(config_path, args.key_id)
        )
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    timestamp = args.timestamp or str(int(time.time()))
    nonce = args.nonce or f"nonce-{timestamp}-{uuid.uuid4().hex}"
    body_digest = (
        args.body_sha256
        if args.body_sha256 is not None
        else hashlib.sha256(args.body.encode("utf-8")).hexdigest()
    )
    envelope = {
        "method": args.method,
        "path": args.path,
        "query": args.query,
        "body_sha256": body_digest,
        "timestamp": timestamp,
        "nonce": nonce,
        "key_id": args.key_id,
    }
    try:
        canonical = canonicalize_request(
            envelope, require_signature=False
        ).canonical_string
        envelope = sign_request(envelope, secret)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.show_canonical:
        print(canonical, file=sys.stderr)
        print(
            "canonical_sha256="
            + hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
            file=sys.stderr,
        )

    text = json.dumps(
        envelope,
        ensure_ascii=False,
        indent=2 if args.pretty else None,
        separators=None if args.pretty else (",", ":"),
    )
    if args.output:
        output_path = Path(args.output)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(text + "\n", encoding="utf-8")
        print(str(output_path))
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
