from __future__ import annotations

import base64
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from .jsonschema_utils import validation_errors
from .samples import _generate_value, _set_raw_path
from .util import canonical_json


class ProviderStub:
    def __init__(self, provider: dict[str, Any]):
        self.provider = provider
        self.routes: list[dict[str, Any]] = []
        for operation in provider.get("operations", []):
            pattern, param_names = _path_pattern(operation["path"])
            self.routes.append(
                {
                    "operation": operation,
                    "param_names": param_names,
                    "pattern": re.compile(pattern),
                }
            )
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.base_url: str | None = None

    def start(self, host: str = "127.0.0.1", port: int = 0) -> str:
        stub = self

        class Handler(_StubHandler):
            pass

        Handler.stub = stub
        self._server = ThreadingHTTPServer((host, port), Handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            name="admission-provider-stub",
            daemon=True,
        )
        self._thread.start()
        self.base_url = f"http://{host}:{self._server.server_port}"
        return self.base_url

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread is not None:
            self._thread.join(timeout=2)
            self._thread = None

    def dispatch(
        self,
        method: str,
        raw_path: str,
        query: dict[str, list[str]],
        headers: dict[str, str],
        body_bytes: bytes,
    ) -> tuple[int, dict[str, str], bytes]:
        split = urlsplit(raw_path)
        path = unquote(split.path or "/")
        if not query:
            query = parse_qs(split.query, keep_blank_values=True)
        candidates: list[tuple[dict[str, Any], dict[str, str]]] = []
        for route in self.routes:
            match = route["pattern"].match(path)
            if match:
                path_values = {
                    name: match.group(f"p{index}")
                    for index, name in enumerate(route["param_names"])
                }
                candidates.append((route["operation"], path_values))
        if not candidates:
            return _json_response(
                404,
                {
                    "error": "route_not_found",
                    "field_errors": [{"field_path": "", "message": "no provider route"}],
                },
            )
        selected = next(
            (
                item
                for item in candidates
                if item[0]["method"] == method.upper()
            ),
            None,
        )
        if selected is None:
            return _json_response(
                405,
                {
                    "error": "method_not_allowed",
                    "field_errors": [
                        {"field_path": "", "message": "method is not declared"}
                    ],
                },
            )
        operation, path_values = selected
        request_errors = self._validate_request(
            operation,
            path_values,
            query,
            headers,
            body_bytes,
        )
        if request_errors:
            return _json_response(
                400,
                {
                    "error": "request_contract_violation",
                    "field_errors": request_errors,
                },
            )

        status, response_schema = self._select_response(operation)
        body: Any = {}
        if isinstance(response_schema, dict) and response_schema:
            body = _generate_value(response_schema, include_optional=False)
        probes = _decode_probes(headers.get("x-contract-probe"))
        if probes:
            for pointer, value in probes.items():
                body = _set_raw_path(body, pointer, value)
        if isinstance(response_schema, dict) and response_schema:
            errors = validation_errors(response_schema, body)
            if errors:
                return _json_response(
                    422,
                    {
                        "error": "response_probe_not_representable",
                        "field_errors": errors,
                    },
                )
        return _json_response(status, body)

    def _validate_request(
        self,
        operation: dict[str, Any],
        path_values: dict[str, str],
        query: dict[str, list[str]],
        headers: dict[str, str],
        body_bytes: bytes,
    ) -> list[dict[str, Any]]:
        errors: list[dict[str, Any]] = []
        for field in operation.get("parameters", []):
            location = field["location"]
            name = field["raw_name"]
            value: Any = None
            found = False
            if location == "request.path":
                value = path_values.get(name)
                found = value is not None
            elif location == "request.query":
                values = query.get(name)
                if values:
                    value = values[-1]
                    found = True
            elif location == "request.header":
                header_value = _header_value(headers, name)
                if header_value is not None:
                    value = header_value
                    found = True
            elif location == "request.cookie":
                cookie_value = _cookie_value(headers, name)
                if cookie_value is not None:
                    value = cookie_value
                    found = True
            if not found:
                if field.get("required"):
                    errors.append(
                        {
                            "field_path": field["raw_path"],
                            "message": f"required {location.split('.')[-1]} parameter is missing",
                        }
                    )
                continue
            coerced = _coerce_parameter(value, field.get("schema", {}))
            for error in validation_errors(field.get("schema", {}), coerced):
                errors.append(
                    {
                        "field_path": field["raw_path"],
                        "message": error["message"],
                    }
                )

        schema = operation.get("_request_body_schema")
        required_body = bool(operation.get("_request_body_required", False))
        if not body_bytes:
            if required_body:
                errors.append(
                    {
                        "field_path": "",
                        "message": "request body is required",
                    }
                )
            return _deduplicate_errors(errors)
        try:
            body = json.loads(body_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            errors.append(
                {
                    "field_path": "",
                    "message": "request body is not valid JSON",
                }
            )
            return _deduplicate_errors(errors)
        if isinstance(schema, dict) and schema:
            for error in validation_errors(schema, body):
                errors.append(
                    {
                        "field_path": error["field_path"],
                        "message": error["message"],
                    }
                )
        return _deduplicate_errors(errors)

    @staticmethod
    def _select_response(
        operation: dict[str, Any],
    ) -> tuple[int, Any]:
        schemas = operation.get("_response_schemas", {})
        statuses = sorted(
            str(status) for status in schemas
        )
        preferred = "200" if "200" in statuses else next(
            (status for status in statuses if status.startswith("2")),
            statuses[0] if statuses else "200",
        )
        status = int(preferred) if preferred.isdigit() else 200
        return status, schemas.get(preferred)


class _StubHandler(BaseHTTPRequestHandler):
    stub: ProviderStub

    def do_GET(self) -> None:
        self._handle()

    def do_POST(self) -> None:
        self._handle()

    def do_PUT(self) -> None:
        self._handle()

    def do_DELETE(self) -> None:
        self._handle()

    def do_PATCH(self) -> None:
        self._handle()

    def do_OPTIONS(self) -> None:
        self._handle()

    def do_HEAD(self) -> None:
        self._handle()

    def _handle(self) -> None:
        length = int(self.headers.get("Content-Length", "0") or "0")
        body = self.rfile.read(length) if length else b""
        headers = {key: value for key, value in self.headers.items()}
        split = urlsplit(self.path)
        query = parse_qs(split.query, keep_blank_values=True)
        status, response_headers, payload = self.stub.dispatch(
            self.command,
            self.path,
            query,
            headers,
            body,
        )
        self.send_response(status)
        for key, value in response_headers.items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(payload)

    def log_message(self, format: str, *args: Any) -> None:
        return


def _path_pattern(path: str) -> tuple[str, list[str]]:
    parts: list[str] = []
    param_names: list[str] = []
    cursor = 0
    for match in re.finditer(r"\{([^{}]+)\}", path):
        parts.append(__import__("re").escape(path[cursor : match.start()]))
        index = len(param_names)
        param_names.append(match.group(1))
        parts.append(f"(?P<p{index}>[^/]+)")
        cursor = match.end()
    parts.append(__import__("re").escape(path[cursor:]))
    return "^" + "".join(parts) + "$", param_names


def _header_value(headers: dict[str, str], name: str) -> str | None:
    lowered = name.lower()
    for key, value in headers.items():
        if key.lower() == lowered:
            return value
    return None


def _cookie_value(headers: dict[str, str], name: str) -> str | None:
    raw = _header_value(headers, "Cookie")
    if raw is None:
        return None
    for part in raw.split(";"):
        key, separator, value = part.strip().partition("=")
        if separator and key == name:
            return value
    return None


def _coerce_parameter(value: str, schema: dict[str, Any]) -> Any:
    raw_type = schema.get("type")
    types = set(raw_type) if isinstance(raw_type, list) else {raw_type}
    if "integer" in types:
        try:
            return int(value)
        except (TypeError, ValueError):
            return value
    if "number" in types:
        try:
            return float(value)
        except (TypeError, ValueError):
            return value
    if "boolean" in types:
        if str(value).lower() in {"true", "1", "yes"}:
            return True
        if str(value).lower() in {"false", "0", "no"}:
            return False
    if "object" in types or "array" in types:
        try:
            return json.loads(value)
        except (TypeError, ValueError):
            return value
    return value


def _decode_probes(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        decoded = base64.urlsafe_b64decode(raw.encode("ascii")).decode("utf-8")
        value = json.loads(decoded)
    except (ValueError, UnicodeDecodeError, json.JSONDecodeError):
        return {}
    if not isinstance(value, dict):
        return {}
    result: dict[str, Any] = {}
    for pointer, item in value.items():
        if isinstance(pointer, str) and pointer.startswith("/"):
            result[pointer] = item
    return result


def _deduplicate_errors(errors: list[dict[str, Any]]) -> list[dict[str, Any]]:
    unique: dict[tuple[str, str], dict[str, Any]] = {}
    for error in errors:
        key = (str(error.get("field_path", "")), str(error.get("message", "")))
        unique[key] = {
            "field_path": key[0],
            "message": key[1],
        }
    return [unique[key] for key in sorted(unique)]


def _json_response(
    status: int,
    body: Any,
) -> tuple[int, dict[str, str], bytes]:
    payload = canonical_json(body).encode("utf-8")
    return status, {"Content-Type": "application/json"}, payload
