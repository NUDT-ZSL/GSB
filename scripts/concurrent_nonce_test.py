#!/usr/bin/env python3
"""Concurrently submit one signed request and verify single-use nonce semantics."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
from typing import Any
import urllib.error
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from gateway.canonical import sign_request
from gateway.http_api import create_server


def post_json(url: str, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        return response.status, json.loads(response.read().decode("utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--requests", type=int, default=12)
    parser.add_argument("--url", help="existing gateway base URL")
    parser.add_argument("--config", default="config/gateway.json")
    parser.add_argument("--key-id", default="hospital-gateway-demo-01")
    args = parser.parse_args()
    if args.requests < 2:
        parser.error("--requests must be at least 2")

    own_server = None
    temporary: tempfile.TemporaryDirectory[str] | None = None
    try:
        if args.url:
            base_url = args.url.rstrip("/")
            config = json.loads(Path(args.config).read_text(encoding="utf-8"))
            entry = config["keys"][args.key_id]
            secret = entry if isinstance(entry, str) else entry["secret"]
        else:
            temporary = tempfile.TemporaryDirectory(
                prefix="gateway-concurrency-"
            )
            root = Path(temporary.name)
            config_path = root / "gateway.json"
            secret = "concurrency-fixture-secret"
            key_id = "concurrency-demo-key"
            config_path.write_text(
                json.dumps(
                    {
                        "time_window_seconds": 30,
                        "keys": {key_id: secret},
                    }
                ),
                encoding="utf-8",
            )
            own_server = create_server(
                str(config_path),
                str(root / "gateway.sqlite3"),
                port=0,
                quiet=True,
            )
            thread = threading.Thread(
                target=own_server.serve_forever, daemon=True
            )
            thread.start()
            host, port = own_server.server_address
            base_url = f"http://{host}:{port}"
            args.key_id = key_id

        timestamp = str(int(time.time()))
        nonce = f"concurrent-{time.time_ns()}"
        envelope = sign_request(
            {
                "method": "POST",
                "path": "/v1/cross-hospital/records/status",
                "query": "record_id=MR-CONCURRENT&status=ACK",
                "body_sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
                "timestamp": timestamp,
                "nonce": nonce,
                "key_id": args.key_id,
            },
            secret,
        )

        barrier = threading.Barrier(args.requests)

        def submit() -> dict[str, Any]:
            barrier.wait()
            status, response = post_json(
                base_url + "/v1/adjudicate", envelope
            )
            return {"http_status": status, **response}

        with ThreadPoolExecutor(max_workers=args.requests) as executor:
            results = list(executor.map(lambda _: submit(), range(args.requests)))

        decisions = [item.get("decision") for item in results]
        allow_count = decisions.count("ALLOW")
        duplicate_count = decisions.count("DUPLICATE")
        audit_ids = {
            item.get("audit_id")
            for item in results
            if item.get("audit_id")
        }
        good_http = all(item["http_status"] == 200 for item in results)
        audit_ok = len(audit_ids) == args.requests
        ledger = own_server.core.verify_ledger() if own_server else None
        passed = (
            good_http
            and allow_count == 1
            and duplicate_count == args.requests - 1
            and audit_ok
            and (ledger is None or ledger.get("consistent") is True)
        )
        print(
            json.dumps(
                {
                    "passed": passed,
                    "requests": args.requests,
                    "allow_count": allow_count,
                    "duplicate_count": duplicate_count,
                    "distinct_audits": len(audit_ids),
                    "ledger": ledger,
                    "decisions": [
                        {
                            "decision": item.get("decision"),
                            "reason_code": item.get("reason_code"),
                            "audit_id": item.get("audit_id"),
                            "competition_result": item.get("checks", {}).get(
                                "competition_result"
                            ),
                        }
                        for item in results
                    ],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0 if passed else 1
    except (urllib.error.URLError, OSError, ValueError) as exc:
        print(json.dumps({"passed": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    finally:
        if own_server is not None:
            own_server.shutdown()
            own_server.server_close()
        if temporary is not None:
            temporary.cleanup()


if __name__ == "__main__":
    raise SystemExit(main())
