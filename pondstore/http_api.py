"""Standard-library HTTP front end for the multipart upload store."""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import sys
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import parse_qs, unquote, urlsplit

from .digests import StreamingDigests
from .errors import ApiError, business_error
from .store import UploadStore

JSON_LIMIT = 16 * 1024 * 1024


class PondHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 128

    def __init__(
        self,
        server_address: tuple[str, int],
        store: UploadStore,
        access_log: bool = False,
    ) -> None:
        self.store = store
        self.access_log = access_log
        super().__init__(server_address, PondRequestHandler)


class PondRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "PondMultipart/1.0"
    sys_version = ""

    @property
    def store(self) -> UploadStore:
        return self.server.store  # type: ignore[attr-defined]

    def log_message(self, format: str, *args: Any) -> None:
        if getattr(self.server, "access_log", False):
            super().log_message(format, *args)

    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_HEAD(self) -> None:
        self._dispatch("HEAD")

    def do_POST(self) -> None:
        self._dispatch("POST")

    def do_PUT(self) -> None:
        self._dispatch("PUT")

    def do_DELETE(self) -> None:
        self._dispatch("DELETE")

    # ------------------------------------------------------------------
    # Response helpers
    # ------------------------------------------------------------------
    def _send_json(
        self,
        status: int,
        payload: dict[str, Any],
        *,
        close: bool = False,
    ) -> None:
        body = json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if close:
            self.close_connection = True
            self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def _send_business_error(self, error: ApiError) -> None:
        self._send_json(
            error.http_status,
            error.as_dict(),
            close=True,
        )

    # ------------------------------------------------------------------
    # Request body parsing
    # ------------------------------------------------------------------
    @staticmethod
    def _content_length_failure() -> ApiError:
        return business_error(
            "E_INVALID_REQUEST",
            "Content-Length or chunked transfer encoding is required",
        )

    def _iter_request_body(self) -> Iterator[bytes]:
        transfer_encoding = self.headers.get("Transfer-Encoding", "").lower()
        if "chunked" in transfer_encoding:
            while True:
                line = self.rfile.readline(4096)
                if not line:
                    raise ConnectionError("client disconnected during chunk framing")
                size_text = line.split(b";", 1)[0].strip()
                try:
                    chunk_size = int(size_text, 16)
                except ValueError as exc:
                    raise business_error(
                        "E_INVALID_REQUEST", "invalid chunk size"
                    ) from exc
                if chunk_size == 0:
                    while True:
                        trailer = self.rfile.readline(4096)
                        if trailer in (b"\r\n", b"\n", b""):
                            break
                    break
                remaining = chunk_size
                while remaining > 0:
                    chunk = self.rfile.read(min(1024 * 1024, remaining))
                    if not chunk:
                        raise ConnectionError(
                            "client disconnected during chunked upload"
                        )
                    remaining -= len(chunk)
                    yield chunk
                if self.rfile.read(2) != b"\r\n":
                    raise business_error(
                        "E_INVALID_REQUEST", "chunk is not terminated by CRLF"
                    )
            return

        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            raise self._content_length_failure()
        try:
            remaining = int(raw_length)
        except ValueError as exc:
            raise business_error(
                "E_INVALID_REQUEST", "Content-Length must be an integer"
            ) from exc
        if remaining < 0:
            raise business_error(
                "E_INVALID_REQUEST", "Content-Length must be non-negative"
            )
        while remaining > 0:
            chunk = self.rfile.read(min(1024 * 1024, remaining))
            if not chunk:
                raise ConnectionError("client disconnected during upload")
            remaining -= len(chunk)
            yield chunk

    def _read_body_bytes(self, limit: int = JSON_LIMIT) -> bytes:
        chunks: list[bytes] = []
        total = 0
        for chunk in self._iter_request_body():
            total += len(chunk)
            if total > limit:
                raise business_error(
                    "E_INVALID_REQUEST",
                    f"request body exceeds {limit} bytes",
                )
            chunks.append(chunk)
        return b"".join(chunks)

    def _read_json(self) -> dict[str, Any]:
        raw = self._read_body_bytes()
        if not raw:
            return {}
        try:
            decoded = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise business_error(
                "E_INVALID_REQUEST", "request body must be valid UTF-8 JSON"
            ) from exc
        if not isinstance(decoded, dict):
            raise business_error(
                "E_INVALID_REQUEST", "request JSON must be an object"
            )
        return decoded

    @staticmethod
    def _first(mapping: dict[str, list[str]], name: str) -> str | None:
        values = mapping.get(name)
        return values[0] if values else None

    # ------------------------------------------------------------------
    # Routing
    # ------------------------------------------------------------------
    def _dispatch(self, method: str) -> None:
        parsed = urlsplit(self.path)
        raw_parts = [part for part in parsed.path.split("/") if part]
        if raw_parts and raw_parts[0] == "api":
            raw_parts = raw_parts[1:]
        parts = [unquote(part) for part in raw_parts]
        query = parse_qs(parsed.query, keep_blank_values=True)

        try:
            self._route(method, parts, query)
        except ApiError as error:
            self._send_business_error(error)
        except ConnectionError:
            self.close_connection = True
        except Exception:
            traceback.print_exc(file=sys.stderr)
            try:
                self._send_json(
                    500,
                    {
                        "code": "E_INTERNAL",
                        "message": "unexpected internal service error",
                    },
                    close=True,
                )
            except ConnectionError:
                self.close_connection = True

    def _route(
        self,
        method: str,
        parts: list[str],
        query: dict[str, list[str]],
    ) -> None:
        if not parts:
            self._send_json(
                200,
                {
                    "code": "OK",
                    "service": "pond-multipart-archive",
                    "endpoints": [
                        "POST /api/uploads",
                        "POST|PUT /api/uploads/{session_id}/parts/{part_number}",
                        "GET /api/uploads/{session_id}",
                        "POST /api/uploads/{session_id}/complete",
                        "POST|DELETE /api/uploads/{session_id}/cancel",
                        "GET /api/uploads/{session_id}/evidence",
                        "POST /api/maintenance/cleanup",
                        "GET /api/objects/{bucket}/{urlencoded-key}",
                    ],
                },
            )
            return

        if parts[0] in {"health", "healthz"} and method == "GET":
            self._send_json(
                200,
                {
                    "code": "OK",
                    "status": "healthy",
                    "logical_time": self.store.get_clock(),
                },
            )
            return

        if parts[0] == "clock" and method == "GET":
            self._send_json(
                200, {"code": "OK", "logical_time": self.store.get_clock()}
            )
            return

        if parts[0] == "digest-policy" and method == "GET":
            category = self._first(query, "category") or "video"
            part_text = self._first(query, "part_number") or self._first(
                query, "partNumber"
            )
            try:
                part_number = int(part_text) if part_text is not None else 1
            except ValueError as exc:
                raise business_error(
                    "E_INVALID_PART", "part_number must be an integer"
                ) from exc
            self._send_json(
                200,
                {
                    "code": "OK",
                    **self.store.digest_policy(category, part_number),
                },
            )
            return

        if parts[0] in {"uploads", "upload"}:
            self._route_uploads(method, parts[1:], query)
            return

        if parts[0] == "maintenance":
            if parts[1:] == ["cleanup"] and method == "POST":
                logical_time: int | None = None
                if self.headers.get("Content-Length", "0") not in {"", "0"}:
                    payload = self._read_json()
                    value = payload.get(
                        "logical_time", payload.get("now", payload.get("at"))
                    )
                    if value is not None:
                        logical_time = value
                query_time = self._first(query, "logical_time")
                if query_time is not None:
                    try:
                        logical_time = int(query_time)
                    except ValueError as exc:
                        raise business_error(
                            "E_INVALID_REQUEST",
                            "logical_time must be an integer",
                        ) from exc
                result = self.store.cleanup_expired(logical_time)
                result["code"] = "OK"
                self._send_json(200, result)
                return
            raise ApiError(
                "E_NOT_FOUND", "unknown maintenance route", http_status=404
            )

        if parts[0] in {"object", "objects"}:
            self._route_objects(method, parts, query)
            return

        raise ApiError(
            "E_NOT_FOUND",
            f"unknown route: {method} {urlsplit(self.path).path}",
            http_status=404,
        )

    def _route_uploads(
        self,
        method: str,
        parts: list[str],
        query: dict[str, list[str]],
    ) -> None:
        if not parts:
            if method != "POST":
                raise ApiError(
                    "E_NOT_FOUND",
                    "use POST to create an upload session",
                    http_status=404,
                )
            payload = self._read_json()
            result = self.store.create_session(payload)
            result["code"] = "OK"
            self._send_json(201, result)
            return

        if parts == ["create"] and method == "POST":
            payload = self._read_json()
            result = self.store.create_session(payload)
            result["code"] = "OK"
            self._send_json(201, result)
            return

        session_id = parts[0]

        if len(parts) == 1:
            if method == "GET":
                result = self.store.get_session(session_id)
                result["code"] = "OK"
                self._send_json(200, result)
                return
            if method == "DELETE":
                result = self.store.cancel_session(session_id)
                result["code"] = "OK"
                self._send_json(200, result)
                return
            raise ApiError(
                "E_NOT_FOUND", "unsupported upload-session method", http_status=404
            )

        action = parts[1]
        if action == "parts" and method in {"POST", "PUT"}:
            self._route_part_upload(session_id, parts[2:], query)
            return

        if action == "parts" and method == "GET":
            result = self.store.get_session(session_id)
            result["code"] = "OK"
            self._send_json(200, result)
            return

        if action in {"complete", "finalize", "merge"} and method == "POST":
            payload = self._read_json()
            merge_digest = payload.get(
                "expected_merge_digest",
                payload.get(
                    "expected_object_digest",
                    payload.get("expected_object_sha256"),
                ),
            )
            manifest_digest = payload.get("expected_manifest_digest")
            if merge_digest in (None, ""):
                merge_digest = self._first(
                    query, "expected_merge_digest"
                )
            if manifest_digest in (None, ""):
                manifest_digest = self._first(
                    query, "expected_manifest_digest"
                )
            result = self.store.complete_session(
                session_id,
                request_expected_merge_digest=merge_digest,
                request_expected_manifest_digest=manifest_digest,
            )
            result["code"] = "OK"
            self._send_json(200, result)
            return

        if action in {"cancel", "abort"} and method in {"POST", "DELETE"}:
            if self.headers.get("Content-Length", "0") not in {"", "0"}:
                self._read_body_bytes()
            result = self.store.cancel_session(session_id)
            result["code"] = "OK"
            self._send_json(200, result)
            return

        if action in {"evidence", "audit"} and method == "GET":
            self._send_json(200, self.store.get_evidence(session_id))
            return

        if action in {"status", "resume"} and method == "GET":
            result = self.store.get_session(session_id)
            result["code"] = "OK"
            self._send_json(200, result)
            return

        raise ApiError(
            "E_NOT_FOUND", "unknown upload-session action", http_status=404
        )

    def _route_part_upload(
        self,
        session_id: str,
        tail: list[str],
        query: dict[str, list[str]],
    ) -> None:
        content_type = self.headers.get("Content-Type", "").lower()
        is_json = "application/json" in content_type

        json_payload: dict[str, Any] = {}
        query_part = self._first(query, "part_number") or self._first(
            query, "partNumber"
        )
        if not tail:
            if query_part is not None:
                try:
                    raw_part = int(query_part)
                except ValueError as exc:
                    raise business_error(
                        "E_INVALID_PART", "part_number must be an integer"
                    ) from exc
                if is_json:
                    json_payload = self._read_json()
            elif not is_json:
                raise business_error(
                    "E_INVALID_PART",
                    "part_number is required in the URL, query, or JSON body",
                )
            else:
                json_payload = self._read_json()
                raw_part = json_payload.get(
                    "part_number", json_payload.get("partNumber")
                )
        else:
            try:
                raw_part = int(tail[0])
            except ValueError as exc:
                raise business_error(
                    "E_INVALID_PART", "part_number must be an integer"
                ) from exc
            if len(tail) > 1:
                raise ApiError(
                    "E_NOT_FOUND", "unknown part route", http_status=404
                )
            if is_json:
                json_payload = self._read_json()

        if not isinstance(raw_part, int) or isinstance(raw_part, bool):
            raise business_error(
                "E_INVALID_PART", "part_number must be an integer"
            )
        part_number = raw_part
        if part_number < 1:
            raise business_error(
                "E_INVALID_PART", "part_number must be greater than zero"
            )

        if is_json:
            data = self._decode_json_segment(json_payload)
            declared_digest = self._json_digest(json_payload)
            if not declared_digest:
                raise business_error(
                    "E_INVALID_REQUEST",
                    "a client-declared segment digest is required",
                )
            prepared = self.store.prepare_part(session_id, part_number)
            staging = Path(prepared["staging_path"])
            try:
                staging.write_bytes(data)
                digests = StreamingDigests(need_crc32c=True)
                digests.update(data)
                result = self.store.commit_part(
                    session_id,
                    part_number,
                    staging,
                    declared_digest,
                    digests.digest(str(prepared["algorithm"])),
                    digests.sha256_hex,
                    digests.size,
                )
            except BaseException:
                self.store.discard_staging(staging)
                raise
        else:
            declared_digest = self._raw_digest(query)
            if not declared_digest:
                raise business_error(
                    "E_INVALID_REQUEST",
                    "a client-declared segment digest header is required",
                )
            prepared = self.store.prepare_part(session_id, part_number)
            staging = Path(prepared["staging_path"])
            digests = StreamingDigests(need_crc32c=True)
            try:
                with staging.open("wb") as output:
                    for chunk in self._iter_request_body():
                        output.write(chunk)
                        digests.update(chunk)
                result = self.store.commit_part(
                    session_id,
                    part_number,
                    staging,
                    declared_digest,
                    digests.digest(str(prepared["algorithm"])),
                    digests.sha256_hex,
                    digests.size,
                )
            except ConnectionError:
                self.store.discard_staging(staging)
                self.close_connection = True
                return
            except BaseException:
                self.store.discard_staging(staging)
                raise

        result["code"] = "OK"
        status = 200 if result.get("idempotent") else 201
        self._send_json(status, result)

    def _raw_digest(self, query: dict[str, list[str]]) -> str | None:
        for header in (
            "X-Segment-Digest",
            "X-Part-Digest",
            "X-Checksum",
            "X-Digest",
            "X-Checksum-Crc32c",
            "X-Checksum-Sha256",
            "X-Amz-Checksum-Crc32c",
            "X-Amz-Checksum-Sha256",
        ):
            value = self.headers.get(header)
            if value:
                return value
        return self._first(query, "digest") or self._first(query, "checksum")

    @staticmethod
    def _json_digest(payload: dict[str, Any]) -> str | None:
        for key in (
            "digest",
            "segment_digest",
            "part_digest",
            "declared_digest",
            "checksum",
            "crc32c",
            "sha256",
        ):
            value = payload.get(key)
            if value:
                if key in {"crc32c", "sha256"}:
                    return f"{key}:{value}"
                return str(value)
        return None

    @staticmethod
    def _decode_json_segment(payload: dict[str, Any]) -> bytes:
        for key in (
            "data_base64",
            "segment_base64",
            "content_base64",
            "segment",
            "data",
        ):
            value = payload.get(key)
            if value is not None:
                if not isinstance(value, str):
                    raise business_error(
                        "E_INVALID_REQUEST", f"{key} must be a base64 string"
                    )
                try:
                    return base64.b64decode(value, validate=True)
                except (binascii.Error, ValueError) as exc:
                    raise business_error(
                        "E_INVALID_REQUEST", f"{key} is not valid base64"
                    ) from exc
        if payload.get("data_hex") is not None:
            try:
                return bytes.fromhex(str(payload["data_hex"]))
            except ValueError as exc:
                raise business_error(
                    "E_INVALID_REQUEST", "data_hex is not valid hexadecimal"
                ) from exc
        raise business_error(
            "E_INVALID_REQUEST",
            "JSON segment upload requires data_base64 or data_hex",
        )

    # ------------------------------------------------------------------
    # Object metadata and content
    # ------------------------------------------------------------------
    def _route_objects(
        self,
        method: str,
        parts: list[str],
        query: dict[str, list[str]],
    ) -> None:
        if method not in {"GET", "HEAD"}:
            raise ApiError(
                "E_NOT_FOUND", "object routes are read-only", http_status=404
            )

        if (
            parts[0] == "objects"
            and len(parts) >= 2
            and parts[1] in {"metadata", "versions", "content"}
            and query.get("bucket")
        ):
            parts = ["object", *parts[1:]]

        if len(parts) == 1 and query.get("bucket") and (
            query.get("key") or query.get("object_key")
        ):
            bucket = self._first(query, "bucket") or ""
            object_key = (
                self._first(query, "key")
                or self._first(query, "object_key")
                or ""
            )
            metadata = self.store.get_current_object(bucket, object_key)
            metadata["code"] = "OK"
            self._send_json(200, metadata)
            return

        if parts[0] == "object":
            bucket = self._first(query, "bucket")
            object_key = self._first(query, "key") or self._first(query, "object_key")
            if not bucket or not object_key:
                raise business_error(
                    "E_INVALID_REQUEST", "bucket and key query parameters are required"
                )
            action = parts[1] if len(parts) > 1 else "metadata"
            if action == "metadata":
                metadata = self.store.get_current_object(bucket, object_key)
                metadata["code"] = "OK"
                self._send_json(200, metadata)
                return
            if action == "versions":
                versions = self.store.list_object_versions(bucket, object_key)
                self._send_json(
                    200,
                    {
                        "code": "OK",
                        "bucket": bucket,
                        "key": object_key,
                        "versions": versions,
                    },
                )
                return
            if action == "content":
                version_id = self._first(query, "version") or self._first(
                    query, "version_id"
                )
                self._stream_object(bucket, object_key, version_id)
                return
            raise ApiError(
                "E_NOT_FOUND", "unknown object action", http_status=404
            )

        if len(parts) < 3:
            raise ApiError(
                "E_NOT_FOUND",
                "object route requires bucket and key",
                http_status=404,
            )
        bucket = parts[1]

        if len(parts) == 3:
            object_key = parts[2]
            metadata = self.store.get_current_object(bucket, object_key)
            metadata["code"] = "OK"
            self._send_json(200, metadata)
            return

        if parts[-1] == "versions":
            object_key = "/".join(parts[2:-1])
            versions = self.store.list_object_versions(bucket, object_key)
            self._send_json(
                200,
                {
                    "code": "OK",
                    "bucket": bucket,
                    "key": object_key,
                    "versions": versions,
                },
            )
            return

        if parts[-1] == "content":
            if len(parts) >= 5 and parts[-3] == "versions":
                object_key = "/".join(parts[2:-3])
                version_id = parts[-2]
            else:
                object_key = "/".join(parts[2:-1])
                version_id = None
            self._stream_object(bucket, object_key, version_id)
            return

        if len(parts) >= 5 and parts[-2] == "versions":
            object_key = "/".join(parts[2:-2])
            version_id = parts[-1]
            metadata = self.store.get_object_version(
                bucket, object_key, version_id
            )
            metadata["code"] = "OK"
            self._send_json(200, metadata)
            return

        object_key = "/".join(parts[2:])
        metadata = self.store.get_current_object(bucket, object_key)
        metadata["code"] = "OK"
        self._send_json(200, metadata)

    def _stream_object(
        self,
        bucket: str,
        object_key: str,
        version_id: str | None,
    ) -> None:
        path, metadata = self.store.object_content_path(
            bucket, object_key, version_id
        )
        size = path.stat().st_size
        if size != int(metadata["size_bytes"]):
            raise business_error(
                "E_INTERNAL", "object payload size does not match its metadata"
            )
        self.send_response(200)
        self.send_header("Content-Type", str(metadata["content_type"]))
        self.send_header("Content-Length", str(size))
        object_hex = str(metadata["object_sha256"]).split(":", 1)[-1]
        self.send_header("ETag", f'"{object_hex}"')
        self.send_header("X-Object-Version", str(metadata["version_id"]))
        self.send_header("X-Object-Digest", str(metadata["object_sha256"]))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command == "HEAD":
            return
        try:
            with path.open("rb") as payload:
                while True:
                    chunk = payload.read(1024 * 1024)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
        except ConnectionError:
            self.close_connection = True


def make_server(
    host: str,
    port: int,
    data_dir: str | os.PathLike[str],
    *,
    access_log: bool | None = None,
) -> PondHTTPServer:
    if access_log is None:
        access_log = os.environ.get("PONDSTORE_ACCESS_LOG", "") not in {
            "",
            "0",
            "false",
            "no",
        }
    store = UploadStore(data_dir)
    return PondHTTPServer((host, port), store, access_log=access_log)

