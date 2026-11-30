"""Command-line entry points for local and UDP-backed execution."""

from __future__ import annotations

import argparse
import base64
import json
import secrets
import socket
import sys
import zlib
from typing import Any, Dict, Optional

from .engine import run_workload


SAFE_DATAGRAM = 1000
COMPRESSED_MAGIC = b"QPKGZ1\0"


def _load_json(path: str) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as handle:
        value = json.load(handle)
    if not isinstance(value, dict):
        raise ValueError("top-level JSON value must be an object")
    return value


def _dump(value: Any, output: Optional[str], compact: bool) -> None:
    if output:
        with open(output, "w", encoding="utf-8") as handle:
            json.dump(
                value,
                handle,
                ensure_ascii=False,
                indent=None if compact else 2,
                sort_keys=bool(compact),
            )
            handle.write("\n")
        return
    json.dump(
        value,
        sys.stdout,
        ensure_ascii=False,
        indent=None if compact else 2,
        sort_keys=bool(compact),
    )
    sys.stdout.write("\n")


def _decode_datagram(payload: bytes) -> Dict[str, Any]:
    if payload.startswith(COMPRESSED_MAGIC):
        payload = zlib.decompress(payload[len(COMPRESSED_MAGIC) :])
    value = json.loads(payload.decode("utf-8"))
    if not isinstance(value, dict):
        raise ValueError("UDP response is not a JSON object")
    return value


def _receive_response(sock: socket.socket) -> Dict[str, Any]:
    while True:
        payload, _ = sock.recvfrom(65507)
        response = _decode_datagram(payload)
        if response.get("code") == "CHUNK_ACK":
            continue
        if response.get("code") != "CHUNK":
            return response
        transfer_id = response["transfer_id"]
        count = int(response["count"])
        chunks = {int(response["index"]): response["data"]}
        while len(chunks) < count:
            item_payload, _ = sock.recvfrom(65507)
            item = _decode_datagram(item_payload)
            if (
                item.get("code") == "CHUNK"
                and item.get("transfer_id") == transfer_id
            ):
                chunks[int(item["index"])] = item["data"]
        assembled = b"".join(
            base64.b64decode(chunks[index]) for index in range(count)
        )
        return _decode_datagram(assembled)


def _send_request(
    sock: socket.socket,
    address: tuple,
    request: Dict[str, Any],
) -> None:
    encoded = json.dumps(request, ensure_ascii=False).encode("utf-8")
    if len(encoded) <= SAFE_DATAGRAM:
        sock.sendto(encoded, address)
        return
    transfer_id = secrets.token_hex(8)
    chunks = [
        encoded[start : start + 600]
        for start in range(0, len(encoded), 600)
    ]
    for index, chunk in enumerate(chunks):
        envelope = {
            "op": "upload_chunk",
            "transfer_id": transfer_id,
            "index": index,
            "count": len(chunks),
            "data": base64.b64encode(chunk).decode("ascii"),
        }
        sock.sendto(
            json.dumps(envelope, separators=(",", ":")).encode("utf-8"),
            address,
        )


def local_main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Replay a gateway JSON workload without networking"
    )
    parser.add_argument("workload", help="input workload JSON file")
    parser.add_argument("-o", "--output", help="write report to this file")
    parser.add_argument(
        "--compact", action="store_true", help="emit compact sorted JSON"
    )
    args = parser.parse_args(argv)
    try:
        workload = _load_json(args.workload)
        result = run_workload(workload)
    except Exception as exc:
        result = {
            "ok": False,
            "code": "E_BAD_BLOCK",
            "message": str(exc),
        }
    _dump(result, args.output, args.compact)
    return 0 if result.get("ok") else 2


def client_main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Submit a gateway workload to the local UDP echo service"
    )
    parser.add_argument("workload", help="input workload JSON file")
    parser.add_argument("--host", default="127.0.0.1")
    port_group = parser.add_mutually_exclusive_group(required=True)
    port_group.add_argument("--port", type=int)
    port_group.add_argument("--port-file")
    parser.add_argument("--timeout", type=float, default=3.0)
    parser.add_argument("--session-id", default="cli-session")
    parser.add_argument("-o", "--output", help="write response to this file")
    parser.add_argument(
        "--compact", action="store_true", help="emit compact sorted JSON"
    )
    args = parser.parse_args(argv)
    try:
        workload = _load_json(args.workload)
        host = args.host
        port = args.port
        if args.port_file:
            endpoint = _load_json(args.port_file)
            host = str(endpoint.get("host", host))
            port = int(endpoint["port"])
        assert port is not None
        request = {
            "op": "run",
            "session_id": args.session_id,
            "workload": workload,
        }
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(args.timeout)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 20)
        try:
            _send_request(sock, (host, port), request)
            response = _receive_response(sock)
        finally:
            sock.close()
    except Exception as exc:
        response = {
            "ok": False,
            "code": "E_UDP",
            "message": str(exc),
        }
    _dump(response, args.output, args.compact)
    return 0 if response.get("ok") else 2
