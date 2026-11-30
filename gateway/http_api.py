"""Standard-library HTTP endpoint for the adjudication kernel."""

from __future__ import annotations

from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from .core import AdjudicationCore


MAX_REQUEST_BYTES = 1_048_576


class GatewayHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        core: AdjudicationCore,
        *,
        quiet: bool = False,
    ) -> None:
        self.core = core
        self.quiet = quiet
        super().__init__(server_address, GatewayRequestHandler)


class GatewayRequestHandler(BaseHTTPRequestHandler):
    server: GatewayHTTPServer
    protocol_version = "HTTP/1.1"

    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_POST(self) -> None:
        self._dispatch("POST")

    def do_PUT(self) -> None:
        self._method_not_allowed()

    def do_DELETE(self) -> None:
        self._method_not_allowed()

    def _dispatch(self, method: str) -> None:
        try:
            parsed = urlsplit(self.path)
            path = parsed.path
            if method == "GET" and path == "/health":
                self._send_json(HTTPStatus.OK, self.server.core.health())
                return
            if method == "GET" and path == "/":
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "service": "cross-hospital-hmac-adjudication-gateway",
                        "endpoints": {
                            "adjudicate": "POST /v1/adjudicate",
                            "health": "GET /health",
                            "audit": "GET /v1/audit/{audit_id}",
                            "audits": "GET /v1/audit?limit=100&offset=0",
                            "review": "POST /v1/audit/{audit_id}/review",
                            "verify_ledger": "GET /v1/audit/verify",
                        },
                    },
                )
                return
            if method == "POST" and path == "/v1/adjudicate":
                payload = self._read_json_body()
                if payload is _INVALID_JSON:
                    self._send_json(
                        HTTPStatus.BAD_REQUEST,
                        {
                            "decision": "REJECT",
                            "allowed": False,
                            "reason_code": "INVALID_JSON",
                            "detail": "request body must be a UTF-8 JSON object",
                        },
                    )
                    return
                self._send_json(
                    HTTPStatus.OK,
                    self.server.core.adjudicate(payload),
                )
                return
            if path == "/v1/audit" and method == "GET":
                query = parse_qs(parsed.query)
                try:
                    limit = int(query.get("limit", ["100"])[0])
                    offset = int(query.get("offset", ["0"])[0])
                except (TypeError, ValueError):
                    self._send_json(
                        HTTPStatus.BAD_REQUEST,
                        {
                            "status": "INVALID_REQUEST",
                            "detail": "limit and offset must be integers",
                        },
                    )
                    return
                audits = self.server.core.list_audits(
                    limit=limit, offset=offset
                )
                self._send_json(
                    HTTPStatus.OK,
                    {"count": len(audits), "audits": audits},
                )
                return
            if path == "/v1/audit/verify":
                if method not in {"GET", "POST"}:
                    self._method_not_allowed()
                    return
                self._send_json(
                    HTTPStatus.OK, self.server.core.verify_ledger()
                )
                return
            if method == "POST" and path == "/v1/audit/review":
                payload = self._read_json_body()
                if payload is _INVALID_JSON or not isinstance(payload, dict):
                    self._send_json(
                        HTTPStatus.BAD_REQUEST,
                        {
                            "status": "INVALID_REQUEST",
                            "consistent": False,
                            "detail": "expected JSON object with audit_id",
                        },
                    )
                    return
                audit_id = payload.get("audit_id")
                if not isinstance(audit_id, str) or not audit_id:
                    self._send_json(
                        HTTPStatus.BAD_REQUEST,
                        {
                            "status": "INVALID_REQUEST",
                            "consistent": False,
                            "detail": "audit_id is required",
                        },
                    )
                    return
                result = self.server.core.review_audit(audit_id)
                status = (
                    HTTPStatus.OK
                    if result.get("status") != "NOT_FOUND"
                    else HTTPStatus.NOT_FOUND
                )
                self._send_json(status, result)
                return

            audit_route = re.fullmatch(
                r"/v1/audit/([^/]+)(/review)?", path
            )
            if audit_route:
                audit_id = unquote(audit_route.group(1))
                wants_review = audit_route.group(2) is not None
                if wants_review and method not in {"GET", "POST"}:
                    self._method_not_allowed()
                    return
                if not wants_review and method != "GET":
                    self._method_not_allowed()
                    return
                if wants_review:
                    result = self.server.core.review_audit(audit_id)
                    status = (
                        HTTPStatus.OK
                        if result.get("status") != "NOT_FOUND"
                        else HTTPStatus.NOT_FOUND
                    )
                    self._send_json(status, result)
                else:
                    audit = self.server.core.get_audit(audit_id)
                    if audit is None:
                        self._send_json(
                            HTTPStatus.NOT_FOUND,
                            {
                                "status": "NOT_FOUND",
                                "audit_id": audit_id,
                            },
                        )
                    else:
                        self._send_json(HTTPStatus.OK, {"audit": audit})
                return

            self._send_json(
                HTTPStatus.NOT_FOUND,
                {
                    "status": "NOT_FOUND",
                    "detail": f"no route for {method} {path}",
                },
            )
        except Exception as exc:
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {
                    "status": "INTERNAL_ERROR",
                    "detail": (
                        "the gateway converted an unexpected failure into a "
                        f"JSON response ({type(exc).__name__})"
                    ),
                },
            )

    def _read_json_body(self) -> Any:
        length_text = self.headers.get("Content-Length")
        if length_text is None:
            return _INVALID_JSON
        try:
            length = int(length_text)
        except ValueError:
            return _INVALID_JSON
        if length <= 0 or length > MAX_REQUEST_BYTES:
            return _INVALID_JSON
        raw = self.rfile.read(length)
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return _INVALID_JSON

    def _send_json(self, status: HTTPStatus, payload: Any) -> None:
        body = json.dumps(
            payload, ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
        try:
            self.send_response(int(status))
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
            self.wfile.flush()
            self.close_connection = True
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _method_not_allowed(self) -> None:
        self._send_json(
            HTTPStatus.METHOD_NOT_ALLOWED,
            {"status": "METHOD_NOT_ALLOWED"},
        )

    def log_message(self, format: str, *args: Any) -> None:
        if not getattr(self.server, "quiet", False):
            super().log_message(format, *args)


_INVALID_JSON = object()


def create_server(
    config_path: str,
    db_path: str,
    host: str = "127.0.0.1",
    port: int = 8080,
    *,
    clock_offset: int = 0,
    busy_timeout_seconds: float = 0.5,
    retry_seconds: float = 2.0,
    quiet: bool = False,
) -> GatewayHTTPServer:
    core = AdjudicationCore(
        config_path,
        db_path,
        clock_offset_override=clock_offset,
        busy_timeout_seconds=busy_timeout_seconds,
        retry_seconds=retry_seconds,
    )
    return GatewayHTTPServer((host, port), core, quiet=quiet)
