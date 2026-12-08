#!/usr/bin/env python3
"""Negative guard test: a frame cannot change the booth bound to its TLS connection."""
from __future__ import annotations

import argparse
import json
import shutil
import socket
import ssl
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
ROOT_DIR = SCRIPT_DIR.parent
sys.path.insert(0, str(SCRIPT_DIR))

import workshop_common as wc  # noqa: E402


def wait_for_meta(path: Path) -> dict[str, Any]:
    deadline = time.time() + 10
    while time.time() < deadline:
        if path.exists():
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                time.sleep(0.02)
        time.sleep(0.02)
    raise RuntimeError("server meta timeout")


def connect_tls(port: int) -> ssl.SSLSocket:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    raw = socket.create_connection(("127.0.0.1", port), timeout=5)
    raw.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    return context.wrap_socket(raw, server_hostname="ice-old.local")


def base_event(request_id: str, booth_id: int, conn_id: str) -> dict[str, Any]:
    return {
        "request_id": request_id,
        "booth_id": booth_id,
        "conn_id": conn_id,
        "msg_type": 1,
        "shape_id": 2000 + booth_id,
        "path_seq": 1,
        "cut_feed_um_s": 24000,
        "cut_depth_um": 12000,
        "path_x_um": 10000,
        "path_y_um": -20000,
        "path_z_um": 30000,
    }


def run_test(out_dir: Path) -> int:
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    cert_dir = ROOT_DIR / "certs"
    console = (out_dir / "server.console.log").open("wb")
    server = subprocess.Popen(
        [
            str(ROOT_DIR / "build" / "workshop_server"),
            "--port",
            "0",
            "--log-dir",
            str(out_dir),
            "--run-id",
            "attribution-guard-test",
            "--seed",
            "guard",
            "--old-cert",
            str(cert_dir / "old.crt"),
            "--old-key",
            str(cert_dir / "old.key"),
            "--new-cert",
            str(cert_dir / "new.crt"),
            "--new-key",
            str(cert_dir / "new.key"),
        ],
        cwd=str(ROOT_DIR),
        stdin=subprocess.DEVNULL,
        stdout=console,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    assertions: list[dict[str, Any]] = []

    def check(name: str, condition: bool, detail: Any = None) -> None:
        assertions.append({"name": name, "passed": bool(condition), "detail": detail})
        if not condition:
            raise AssertionError(f"{name} failed: {detail!r}")

    try:
        meta = wait_for_meta(out_dir / "server_meta.json")
        port = int(meta["port"])

        attacker = connect_tls(port)
        attacker.sendall(
            wc.encode_frame(
                wc.MSG_HELLO,
                wc.encode_hello_body(1, "C-B0001-GUARD", wc.ROLE_LONG_OLD, 1),
            )
        )
        bad_event = base_event("REQ-GUARD-CROSS-000001", 2, "C-B0002-GUARD")
        bad_body = wc.encode_request_body(bad_event)
        attacker.sendall(wc.encode_frame(wc.MSG_REQUEST, bad_body))
        message_type, error_body = wc.read_frame(attacker)
        check("cross_claim_returns_error_frame", message_type == wc.MSG_ERROR, message_type)
        error_status = int.from_bytes(error_body[0:2], "big")
        check("cross_claim_status_409", error_status == 409, error_status)
        attacker.close()

        legitimate = connect_tls(port)
        legitimate.sendall(
            wc.encode_frame(
                wc.MSG_HELLO,
                wc.encode_hello_body(2, "C-B0002-GUARD", wc.ROLE_LONG_OLD, 1),
            )
        )
        good_event = base_event("REQ-GUARD-LEGIT-000001", 2, "C-B0002-GUARD")
        good_body = wc.encode_request_body(good_event)
        legitimate.sendall(wc.encode_frame(wc.MSG_REQUEST, good_body))
        response_type, response_body = wc.read_frame(legitimate)
        check("legit_response_type", response_type == wc.MSG_RESPONSE, response_type)
        response = wc.parse_response_body(response_body)
        expected_light = wc.derive_light(good_event)
        check("legit_booth_and_conn", response["booth_id"] == 2 and response["conn_id"] == "C-B0002-GUARD", response)
        check("legit_checksum", response["checksum"] == wc.fnv1a64(good_body), response["checksum"])
        check(
            "legit_light_receipt",
            all(response[key] == expected_light[key] for key in expected_light),
            {"response": response, "expected": expected_light},
        )
        legitimate.close()
        time.sleep(0.5)
    finally:
        server.terminate()
        try:
            server.wait(timeout=8)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait()
        console.close()

    request_events = wc.read_jsonl(out_dir / "requests.jsonl")
    violation_events = [row for row in request_events if row.get("event") == "attribution_violation"]
    normal_requests = [row for row in request_events if row.get("event") == "request"]
    connection_events = wc.read_jsonl(out_dir / "connections.jsonl")
    closes = {row.get("conn_id"): row for row in connection_events if row.get("event") == "close"}

    check("one_violation_logged", len(violation_events) == 1, violation_events)
    if violation_events:
        violation = violation_events[0]
        check(
            "violation_attributes_session",
            violation.get("session_booth_id") == 1
            and violation.get("session_conn_id") == "C-B0001-GUARD"
            and violation.get("frame_booth_id") == 2
            and violation.get("frame_conn_id") == "C-B0002-GUARD",
            violation,
        )
    check("legit_request_logged", len(normal_requests) == 1 and normal_requests[0]["booth_id"] == 2, normal_requests)
    check("attacker_close_reason", closes.get("C-B0001-GUARD", {}).get("close_reason") == "attribution_violation", closes)
    check("legit_close_reason", closes.get("C-B0002-GUARD", {}).get("close_reason") == "client_eof", closes)

    result = {"schema": "ice-workshop-guard-test-v1", "passed": all(item["passed"] for item in assertions), "assertions": assertions}
    (out_dir / "guard-test-result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["passed"] else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, default=ROOT_DIR / "results" / "guard-test")
    args = parser.parse_args()
    return run_test(args.out_dir)


if __name__ == "__main__":
    raise SystemExit(main())
