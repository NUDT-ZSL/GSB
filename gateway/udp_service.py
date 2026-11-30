"""UDP JSON echo service for the local scheduling-gateway kernel."""

from __future__ import annotations

import argparse
import base64
import json
import os
import secrets
import signal
import socket
import threading
import time
import zlib
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from .engine import GatewayEngine, GatewayError


MAX_DATAGRAM = 65507
SAFE_DATAGRAM = 1000
COMPRESSED_MAGIC = b"QPKGZ1\0"


@dataclass
class Session:
    session_id: str
    engine: GatewayEngine
    updated_at: float = field(default_factory=time.time)


class EchoGatewayServer:
    def __init__(self, host: str = "127.0.0.1", port: int = 0) -> None:
        self.host = host
        self.port = port
        self.sessions: Dict[str, Session] = {}
        self.uploads: Dict[str, Dict[str, Any]] = {}
        self._lock = threading.Lock()
        self._socket: Optional[socket.socket] = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()

    def start(self) -> Tuple[str, int]:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 20)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 1 << 20)
        sock.bind((self.host, self.port))
        sock.settimeout(0.25)
        self._socket = sock
        self.port = sock.getsockname()[1]
        return self.host, self.port

    def serve_forever(self) -> None:
        if self._socket is None:
            self.start()
        assert self._socket is not None
        while not self._stop.is_set():
            try:
                payload, address = self._socket.recvfrom(MAX_DATAGRAM)
            except socket.timeout:
                continue
            except OSError:
                if self._stop.is_set():
                    break
                raise
            response = self.handle_datagram(payload)
            if response is not None:
                self.send_response(address, response)

    def serve_in_thread(self) -> threading.Thread:
        if self._socket is None:
            self.start()
        self._thread = threading.Thread(
            target=self.serve_forever, name="gateway-udp", daemon=True
        )
        self._thread.start()
        return self._thread

    def stop(self) -> None:
        self._stop.set()
        if self._socket is not None:
            try:
                self._socket.close()
            except OSError:
                pass
        if (
            self._thread is not None
            and self._thread.is_alive()
            and threading.current_thread() is not self._thread
        ):
            self._thread.join(timeout=2)

    def send_response(
        self, address: Tuple[str, int], response: Dict[str, Any]
    ) -> None:
        assert self._socket is not None
        for datagram in response_datagrams(response):
            self._socket.sendto(datagram, address)

    def handle_datagram(
        self, payload: bytes
    ) -> Optional[Dict[str, Any]]:
        try:
            request = json.loads(payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            return {
                "ok": False,
                "code": "E_BAD_BLOCK",
                "message": f"invalid JSON datagram: {exc}",
                "state_preserved": True,
            }
        if not isinstance(request, dict):
            return {
                "ok": False,
                "code": "E_BAD_BLOCK",
                "message": "request must be a JSON object",
                "state_preserved": True,
            }
        with self._lock:
            try:
                if request.get("op") == "upload_chunk":
                    return self._handle_upload_chunk(request)
                return self._handle_request(request)
            except Exception as exc:
                return {
                    "ok": False,
                    "code": "E_INTERNAL",
                    "message": str(exc),
                    "state_preserved": True,
                }

    def _handle_upload_chunk(
        self, request: Dict[str, Any]
    ) -> Optional[Dict[str, Any]]:
        transfer_id = str(request.get("transfer_id", ""))
        if not transfer_id:
            return {
                "ok": False,
                "code": "E_BAD_BLOCK",
                "message": "upload_chunk requires transfer_id",
                "state_preserved": True,
            }
        try:
            index = int(request["index"])
            count = int(request["count"])
            data = base64.b64decode(request["data"], validate=True)
        except (KeyError, TypeError, ValueError) as exc:
            return {
                "ok": False,
                "code": "E_BAD_BLOCK",
                "message": f"invalid upload chunk: {exc}",
                "state_preserved": True,
            }
        if index < 0 or count <= 0 or index >= count:
            return {
                "ok": False,
                "code": "E_BAD_BLOCK",
                "message": "upload chunk index outside declared count",
                "state_preserved": True,
            }
        transfer = self.uploads.setdefault(
            transfer_id,
            {"count": count, "chunks": {}, "updated": time.time()},
        )
        if transfer["count"] != count:
            del self.uploads[transfer_id]
            return {
                "ok": False,
                "code": "E_BAD_BLOCK",
                "message": "upload chunk count changed mid-transfer",
                "state_preserved": True,
            }
        transfer["chunks"][index] = data
        transfer["updated"] = time.time()
        if len(transfer["chunks"]) != count:
            return {
                "ok": True,
                "code": "CHUNK_ACK",
                "transfer_id": transfer_id,
                "received": len(transfer["chunks"]),
                "count": count,
            }
        assembled = b"".join(
            transfer["chunks"][idx] for idx in range(count)
        )
        del self.uploads[transfer_id]
        try:
            inner = json.loads(assembled.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            return {
                "ok": False,
                "code": "E_BAD_BLOCK",
                "message": f"assembled request is not JSON: {exc}",
                "state_preserved": True,
            }
        if not isinstance(inner, dict):
            return {
                "ok": False,
                "code": "E_BAD_BLOCK",
                "message": "assembled request must be an object",
                "state_preserved": True,
            }
        return self._handle_request(inner)

    def _handle_request(self, request: Dict[str, Any]) -> Dict[str, Any]:
        op = str(request.get("op", request.get("operation", "run")))
        if op in ("ping", "health"):
            return {
                "ok": True,
                "code": "OK",
                "service": "qpack-scheduling-gateway",
                "sessions": len(self.sessions),
            }
        if op in ("run", "submit_workload", "submit_project"):
            workload = request.get("workload", request.get("project"))
            if not isinstance(workload, dict):
                return {
                    "ok": False,
                    "code": "E_BAD_BLOCK",
                    "message": "run requires a workload object",
                    "state_preserved": True,
                }
            session_id = str(
                request.get(
                    "session_id",
                    f"session-{len(self.sessions) + 1}",
                )
            )
            try:
                engine = GatewayEngine(workload)
            except GatewayError as exc:
                return {
                    **exc.to_dict(),
                    "ok": False,
                    "state_preserved": True,
                }
            except (KeyError, TypeError, ValueError) as exc:
                return {
                    "ok": False,
                    "code": "E_BAD_BLOCK",
                    "message": str(exc),
                    "state_preserved": True,
                }
            events = workload.get(
                "events",
                workload.get("header_blocks", workload.get("timeline", [])),
            )
            if not isinstance(events, list):
                return {
                    "ok": False,
                    "code": "E_BAD_BLOCK",
                    "message": "workload events must be a list",
                    "state_preserved": True,
                }
            result = engine.submit(events, atomic=True)
            if not result.get("ok"):
                return {**result, "session_id": session_id}
            created = Session(session_id=session_id, engine=engine)
            self.sessions[session_id] = created
            return {
                "ok": True,
                "code": "OK",
                "session_id": session_id,
                "result": result["result"],
            }
        if op in ("create_session", "create"):
            workload = request.get("workload", {})
            if not isinstance(workload, dict):
                workload = {}
            session_id = str(
                request.get(
                    "session_id",
                    f"session-{len(self.sessions) + 1}",
                )
            )
            try:
                engine = GatewayEngine(workload)
            except GatewayError as exc:
                return {**exc.to_dict(), "ok": False, "state_preserved": True}
            except (KeyError, TypeError, ValueError) as exc:
                return {
                    "ok": False,
                    "code": "E_BAD_BLOCK",
                    "message": str(exc),
                    "state_preserved": True,
                }
            self.sessions[session_id] = Session(session_id, engine)
            return {
                "ok": True,
                "code": "OK",
                "session_id": session_id,
                "result": engine.report(),
            }
        session_id = str(request.get("session_id", ""))
        session = self.sessions.get(session_id)
        if session is None:
            return {
                "ok": False,
                "code": "E_SESSION_NOT_FOUND",
                "message": f"unknown session {session_id!r}",
                "state_preserved": True,
            }
        session.updated_at = time.time()
        if op in ("snapshot", "report", "get"):
            return {
                "ok": True,
                "code": "OK",
                "session_id": session_id,
                "result": session.engine.report(),
            }
        if op in ("reset", "clear"):
            session.engine = GatewayEngine(
                session.engine.initial_workload
            )
            return {
                "ok": True,
                "code": "OK",
                "session_id": session_id,
                "result": session.engine.report(),
            }
        if op in ("event", "submit_event"):
            event = request.get("event")
            if not isinstance(event, dict):
                return {
                    "ok": False,
                    "code": "E_BAD_BLOCK",
                    "message": "event must be an object",
                    "state_preserved": True,
                }
            result = session.engine.submit([event], atomic=True)
            return {
                **result,
                "session_id": session_id,
            }
        if op in ("submit", "append_events", "events"):
            events = request.get(
                "events",
                request.get("header_blocks", request.get("timeline")),
            )
            if not isinstance(events, list):
                return {
                    "ok": False,
                    "code": "E_BAD_BLOCK",
                    "message": "events must be a list",
                    "state_preserved": True,
                }
            result = session.engine.submit(events, atomic=True)
            return {
                **result,
                "session_id": session_id,
            }
        if op in ("reconfigure", "config"):
            event = {
                "event_id": request.get(
                    "event_id",
                    max(session.engine.event_ids, default=-1) + 1,
                ),
                "logical_time": request.get(
                    "logical_time", session.engine._last_time + 1
                ),
                "type": "config",
                "capacity": request.get(
                    "capacity",
                    request.get("dynamic_table_capacity"),
                ),
                "max_blocked_streams": request.get(
                    "max_blocked_streams"
                ),
            }
            event = {
                key: value
                for key, value in event.items()
                if value is not None
            }
            result = session.engine.submit([event], atomic=True)
            return {
                **result,
                "session_id": session_id,
            }
        return {
            "ok": False,
            "code": "E_BAD_OP",
            "message": f"unsupported operation {op!r}",
            "state_preserved": True,
        }


def _write_port_file(path: str, host: str, port: int) -> None:
    temporary = f"{path}.tmp"
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump({"host": host, "port": port}, handle)
    os.replace(temporary, path)


def encode_response(response: Dict[str, Any]) -> bytes:
    encoded = json.dumps(
        response, ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")
    if len(encoded) > 4096:
        encoded = COMPRESSED_MAGIC + zlib.compress(encoded, 6)
    if len(encoded) <= MAX_DATAGRAM:
        return encoded
    compressed = zlib.compress(encoded, 9)
    candidate = COMPRESSED_MAGIC + compressed
    if len(candidate) <= MAX_DATAGRAM:
        return candidate
    return json.dumps(
        {
            "ok": False,
            "code": "E_RESPONSE_TOO_LARGE",
            "message": (
                "response exceeds one UDP datagram even after compression; "
                "use the local CLI for this workload"
            ),
        },
        ensure_ascii=False,
    ).encode("utf-8")


def response_datagrams(response: Dict[str, Any]) -> List[bytes]:
    encoded = encode_response(response)
    if len(encoded) <= SAFE_DATAGRAM:
        return [encoded]
    transfer_id = secrets.token_hex(8)
    chunks = [
        encoded[start : start + 600]
        for start in range(0, len(encoded), 600)
    ]
    return [
        json.dumps(
            {
                "ok": True,
                "code": "CHUNK",
                "transfer_id": transfer_id,
                "index": index,
                "count": len(chunks),
                "data": base64.b64encode(chunk).decode("ascii"),
            },
            separators=(",", ":"),
        ).encode("utf-8")
        for index, chunk in enumerate(chunks)
    ]


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Local UDP echo service for QPACK gateway workloads"
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--port-file")
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args(argv)

    server = EchoGatewayServer(args.host, args.port)
    host, port = server.start()
    if args.port_file:
        _write_port_file(args.port_file, host, port)
    print(
        json.dumps(
            {
                "ok": True,
                "service": "qpack-scheduling-gateway",
                "host": host,
                "port": port,
            },
            ensure_ascii=False,
        ),
        flush=True,
    )

    def _stop(_signum: int, _frame: Any) -> None:
        server.stop()

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    try:
        if args.once:
            assert server._socket is not None
            payload, address = server._socket.recvfrom(MAX_DATAGRAM)
            response = server.handle_datagram(payload)
            if response is not None:
                server.send_response(address, response)
        else:
            server.serve_forever()
    finally:
        server.stop()
        if args.port_file:
            try:
                os.unlink(args.port_file)
            except FileNotFoundError:
                pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
