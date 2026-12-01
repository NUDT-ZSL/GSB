#!/usr/bin/env python3
"""Local HTTP diagnostics for the durable session-recovery kernel."""

from __future__ import annotations

import json
import re
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import unquote, urlparse

try:
    from .kernel import PersistentSessionKernel, SessionNotFoundError
    from .reporting import build_recovery_report
except ImportError:
    from kernel import PersistentSessionKernel, SessionNotFoundError
    from reporting import build_recovery_report


SESSION_PATH = re.compile(r"^/sessions/([^/]+)$")
SESSION_QUEUE_PATH = re.compile(r"^/sessions/([^/]+)/queue$")
SESSION_REPORT_PATH = re.compile(r"^/sessions/([^/]+)/report$")
SESSION_DISCONNECT_PATH = re.compile(r"^/sessions/([^/]+)/disconnect$")
SESSION_RECONNECT_PATH = re.compile(r"^/sessions/([^/]+)/reconnect$")


class DiagnosticHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        kernel: PersistentSessionKernel,
    ):
        self.kernel = kernel
        super().__init__(server_address, DiagnosticRequestHandler)


class DiagnosticRequestHandler(BaseHTTPRequestHandler):
    server: DiagnosticHTTPServer

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _send_json(self, status: int, value: Any) -> None:
        payload = (
            json.dumps(value, ensure_ascii=False, sort_keys=True) + "\n"
        ).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(payload)

    def _error(self, status: int, message: str) -> None:
        self._send_json(status, {"ok": False, "error": message})

    def _read_json_body(self) -> dict[str, Any]:
        length_text = self.headers.get("Content-Length", "0")
        try:
            length = int(length_text)
        except ValueError as exc:
            raise ValueError("invalid Content-Length") from exc
        if length < 0 or length > 65536:
            raise ValueError("request body is too large")
        if length == 0:
            return {}
        raw = self.rfile.read(length)
        try:
            value = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("request body must be valid JSON") from exc
        if not isinstance(value, dict):
            raise ValueError("request body must be a JSON object")
        return value

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            if path == "/health":
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "ok": True,
                        "database": str(self.server.kernel.db_path),
                        "last_stream_index": (
                            self.server.kernel.last_stream_index()
                        ),
                    },
                )
                return

            if path == "/sessions":
                sessions = [
                    {
                        "session_id": session["session_id"],
                        "device_id": session["device_id"],
                        "connected": session["connected"],
                        "recovery_point": session["recovery_point"],
                        "pending_event_count": session[
                            "pending_event_count"
                        ],
                    }
                    for session in self.server.kernel.list_sessions()
                ]
                self._send_json(HTTPStatus.OK, {"sessions": sessions})
                return

            if path == "/reports":
                self._send_json(
                    HTTPStatus.OK,
                    build_recovery_report(self.server.kernel),
                )
                return

            match = SESSION_QUEUE_PATH.match(path)
            if match:
                session_id = unquote(match.group(1))
                self._send_json(
                    HTTPStatus.OK,
                    self.server.kernel.get_queue(session_id),
                )
                return

            match = SESSION_REPORT_PATH.match(path)
            if match:
                session_id = unquote(match.group(1))
                report = build_recovery_report(self.server.kernel)
                session_report = next(
                    (
                        item
                        for item in report["sessions"]
                        if item["session_id"] == session_id
                    ),
                    None,
                )
                if session_report is None:
                    self._error(HTTPStatus.NOT_FOUND, "session not found")
                    return
                self._send_json(HTTPStatus.OK, session_report)
                return

            match = SESSION_PATH.match(path)
            if match:
                session_id = unquote(match.group(1))
                self._send_json(
                    HTTPStatus.OK,
                    self.server.kernel.get_session(session_id),
                )
                return

            self._error(HTTPStatus.NOT_FOUND, "route not found")
        except SessionNotFoundError:
            self._error(HTTPStatus.NOT_FOUND, "session not found")
        except Exception as exc:
            self._error(HTTPStatus.INTERNAL_SERVER_ERROR, str(exc))

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            body = self._read_json_body()

            match = SESSION_DISCONNECT_PATH.match(path)
            if match:
                session_id = unquote(match.group(1))
                reason = str(body.get("reason", "http_diagnostic_disconnect"))
                result = self.server.kernel.disconnect(session_id, reason=reason)
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "ok": True,
                        "operation": "disconnect",
                        "result": result,
                        "session": self.server.kernel.get_session(
                            session_id
                        ),
                    },
                )
                return

            match = SESSION_RECONNECT_PATH.match(path)
            if match:
                session_id = unquote(match.group(1))
                result = self.server.kernel.reconnect(session_id)
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "ok": True,
                        "operation": "reconnect",
                        "result": result,
                        "session": self.server.kernel.get_session(
                            session_id
                        ),
                    },
                )
                return

            self._error(HTTPStatus.NOT_FOUND, "route not found")
        except SessionNotFoundError:
            self._error(HTTPStatus.NOT_FOUND, "session not found")
        except ValueError as exc:
            self._error(HTTPStatus.BAD_REQUEST, str(exc))
        except Exception as exc:
            self._error(HTTPStatus.INTERNAL_SERVER_ERROR, str(exc))


def create_diagnostic_server(
    db_path: str,
    host: str = "127.0.0.1",
    port: int = 8765,
) -> DiagnosticHTTPServer:
    kernel = PersistentSessionKernel(db_path)
    return DiagnosticHTTPServer((host, port), kernel)


def serve(
    db_path: str,
    host: str = "127.0.0.1",
    port: int = 8765,
) -> None:
    server = create_diagnostic_server(db_path, host=host, port=port)
    try:
        print(
            json.dumps(
                {
                    "http_server": f"http://{host}:{server.server_port}",
                    "database": str(server.kernel.db_path),
                },
                ensure_ascii=False,
            ),
            flush=True,
        )
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
