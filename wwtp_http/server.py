from __future__ import annotations

import json
import sys
from datetime import datetime, time, timedelta, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from .config import DEFAULT_DATA_DIR
from .dataset import Dataset, load_dataset, parse_utc, utc_iso
from .negotiation import NegotiationResult, negotiate
from .range_utils import RangeError, etag_opaque, if_range_matches, parse_range_header
from .representations import (
    compute_etag,
    encode_representation,
    serialize_csv,
    serialize_json,
)


def _json_bytes(document: dict[str, Any]) -> bytes:
    return (
        json.dumps(
            document,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        )
        + "\n"
    ).encode("utf-8")


def _join_header_values(handler: BaseHTTPRequestHandler, name: str) -> str | None:
    values = handler.headers.get_all(name)
    if not values:
        return None
    return ", ".join(values)


def _if_none_match_matches(value: str, current_etag: str) -> bool:
    if value.strip() == "*":
        return True
    current = etag_opaque(current_etag)
    for candidate in value.split(","):
        if etag_opaque(candidate.strip()) == current:
            return True
    return False


class MonitoringHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        dataset: Dataset,
        *,
        verbose: bool = True,
    ):
        self.dataset = dataset
        self.verbose = verbose
        super().__init__(server_address, MonitoringRequestHandler)


class MonitoringRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "WWTPMonitoringHTTP/1.0"
    sys_version = ""

    @property
    def dataset(self) -> Dataset:
        return self.server.dataset  # type: ignore[attr-defined]

    def log_message(self, format: str, *args: Any) -> None:
        if self.server.verbose:  # type: ignore[attr-defined]
            super().log_message(format, *args)

    def do_GET(self) -> None:
        self._dispatch(head=False)

    def do_HEAD(self) -> None:
        self._dispatch(head=True)

    def do_POST(self) -> None:
        self._method_not_allowed()

    def do_PUT(self) -> None:
        self._method_not_allowed()

    def do_DELETE(self) -> None:
        self._method_not_allowed()

    def do_PATCH(self) -> None:
        self._method_not_allowed()

    def do_OPTIONS(self) -> None:
        self._method_not_allowed()

    def _method_not_allowed(self) -> None:
        self._send_json_error(
            HTTPStatus.METHOD_NOT_ALLOWED,
            "method_not_allowed",
            f"Method {self.command} is not supported.",
            extra_headers={"Allow": "GET, HEAD"},
        )

    def _dispatch(self, *, head: bool) -> None:
        try:
            split = urlsplit(self.path)
            path = unquote(split.path)
            if path in ("/api/monitoring", "/api/export"):
                self._serve_dynamic_query(split.query, head=head)
            elif path.startswith("/api/files/") or path.startswith("/exports/"):
                prefix = "/api/files/" if path.startswith("/api/files/") else "/exports/"
                self._serve_manifest_file(path[len(prefix) :], head=head)
            elif path == "/api/negotiate":
                self._serve_negotiation_diagnostic(head=head)
            elif path == "/health":
                self._serve_health(head=head)
            elif path == "/":
                self._serve_index(head=head)
            else:
                self._send_json_error(
                    HTTPStatus.NOT_FOUND,
                    "not_found",
                    f"No route for {path}.",
                )
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as exc:
            self._send_json_error(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                "internal_error",
                f"Unhandled server error: {type(exc).__name__}: {exc}",
            )

    def _query_values(
        self, query: str, *names: str
    ) -> tuple[str | None, str | None]:
        parsed = parse_qs(query, keep_blank_values=True, strict_parsing=False)
        selected_name: str | None = None
        selected_values: list[str] = []
        for name in names:
            if name in parsed:
                selected_name = name
                selected_values = parsed[name]
                break
        if selected_name is None:
            return None, None
        if len(selected_values) != 1:
            return None, f"Query parameter {selected_name!r} must appear once."
        return selected_values[0], None

    def _serve_dynamic_query(self, query: str, *, head: bool) -> None:
        station_id, station_error = self._query_values(
            query, "station", "station_id", "site"
        )
        if station_error:
            self._send_json_error(HTTPStatus.BAD_REQUEST, "invalid_query", station_error)
            return
        if station_id == "":
            self._send_json_error(
                HTTPStatus.BAD_REQUEST,
                "invalid_query",
                "station must not be empty.",
            )
            return

        start_text, start_error = self._query_values(query, "start")
        end_text, end_error = self._query_values(query, "end")
        if start_error or end_error:
            self._send_json_error(
                HTTPStatus.BAD_REQUEST,
                "invalid_query",
                start_error or end_error or "Invalid time query.",
            )
            return

        period_start = parse_utc(self.dataset.period["start"], default=datetime.min)
        period_end = parse_utc(self.dataset.period["end"], default=datetime.max)
        try:
            start = parse_utc(start_text, default=period_start)
            end = parse_utc(end_text, default=period_end)
            if end_text is not None and len(end_text.strip()) == 10:
                end = end + timedelta(days=1) - timedelta(microseconds=1)
        except ValueError as exc:
            self._send_json_error(
                HTTPStatus.BAD_REQUEST,
                "invalid_time",
                f"start/end must be ISO-8601 dates or date-times: {exc}",
            )
            return
        if start > end:
            self._send_json_error(
                HTTPStatus.BAD_REQUEST,
                "invalid_time_range",
                "start must be earlier than or equal to end.",
            )
            return

        try:
            records = self.dataset.filter_records(
                station_id=station_id,
                start=start,
                end=end,
            )
        except KeyError:
            self._send_json_error(
                HTTPStatus.NOT_FOUND,
                "unknown_station",
                f"Unknown station {station_id!r}.",
                extra={"known_stations": self.dataset.stations},
            )
            return

        negotiation = self._negotiate_request(range_aware=True)
        if not negotiation.acceptable:
            self._send_not_acceptable(negotiation, head=head)
            return

        query_document = {
            "station_id": station_id,
            "start": utc_iso(start),
            "end": utc_iso(end),
        }
        if negotiation.media_type == "application/json":
            identity_body = serialize_json(records, query=query_document)
        else:
            identity_body = serialize_csv(records)

        body = encode_representation(identity_body, negotiation.content_encoding or "identity")
        etag = compute_etag(
            body,
            media_type=negotiation.media_type or "application/json",
            content_encoding=negotiation.content_encoding or "identity",
            version=self.dataset.version,
        )
        self._serve_representation(
            body=body,
            media_type=negotiation.media_type or "application/json",
            content_encoding=negotiation.content_encoding or "identity",
            etag=etag,
            last_modified=self.dataset.last_modified,
            negotiation=negotiation,
            head=head,
        )

    def _serve_manifest_file(self, name: str, *, head: bool) -> None:
        if not name or "/" in name or "\\" in name:
            self._send_json_error(
                HTTPStatus.NOT_FOUND,
                "not_found",
                "Unknown manifest file.",
            )
            return
        try:
            entry, body = self.dataset.read_file(name)
        except KeyError:
            self._send_json_error(
                HTTPStatus.NOT_FOUND,
                "not_found",
                f"Unknown manifest file {name!r}.",
                extra={"available_files": sorted(self.dataset.files)},
            )
            return
        except ValueError as exc:
            self._send_json_error(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                "manifest_mismatch",
                str(exc),
            )
            return

        negotiation = negotiate(
            entry["media_type"],
            entry["content_encoding"],
        )
        self._serve_representation(
            body=body,
            media_type=entry["media_type"],
            content_encoding=entry["content_encoding"],
            etag=entry["etag"],
            last_modified=entry["last_modified"],
            negotiation=negotiation,
            head=head,
        )

    def _negotiate_request(self, *, range_aware: bool = False) -> NegotiationResult:
        accept = _join_header_values(self, "Accept")
        accept_encoding = _join_header_values(self, "Accept-Encoding")
        negotiation = negotiate(accept, accept_encoding)
        if range_aware and self.headers.get("Range") is not None:
            # Range offsets are defined over the selected representation. Prefer
            # identity when it is acceptable so offsets address raw export bytes.
            identity = next(
                (
                    candidate
                    for candidate in negotiation.encoding_candidates
                    if candidate.content_encoding == "identity" and candidate.acceptable
                ),
                None,
            )
            if identity is not None and negotiation.selected is not None:
                for candidate in negotiation.representation_candidates:
                    if (
                        candidate.media_type == negotiation.selected.media_type
                        and candidate.content_encoding == "identity"
                    ):
                        negotiation.selected = candidate
                        negotiation.reason += (
                            "; Range request selected identity so byte offsets "
                            "address the uncompressed representation"
                        )
                        break
        return negotiation

    def _serve_representation(
        self,
        *,
        body: bytes,
        media_type: str,
        content_encoding: str,
        etag: str,
        last_modified: str,
        negotiation: NegotiationResult,
        head: bool,
    ) -> None:
        total_length = len(body)
        if_none_match = self.headers.get("If-None-Match")
        if if_none_match and _if_none_match_matches(if_none_match, etag):
            headers = self._representation_headers(
                media_type=media_type,
                content_encoding=content_encoding,
                etag=etag,
                last_modified=last_modified,
                negotiation=negotiation,
            )
            self._write_response(HTTPStatus.NOT_MODIFIED, headers, None, head=head)
            return

        range_header = self.headers.get("Range")
        if_range = self.headers.get("If-Range")
        if_range_reason: str | None = None
        if range_header is not None and if_range is not None:
            matched, if_range_reason = if_range_matches(
                if_range,
                current_etag=etag,
                current_last_modified=last_modified,
            )
            if not matched:
                range_header = None

        byte_range = None
        if range_header is not None:
            try:
                byte_range = parse_range_header(range_header, total_length)
            except RangeError as exc:
                self._send_range_error(
                    exc,
                    range_header=range_header,
                    total_length=total_length,
                    etag=etag,
                    last_modified=last_modified,
                    negotiation=negotiation,
                    head=head,
                )
                return

        headers = self._representation_headers(
            media_type=media_type,
            content_encoding=content_encoding,
            etag=etag,
            last_modified=last_modified,
            negotiation=negotiation,
        )
        headers["Accept-Ranges"] = "bytes"
        if if_range_reason:
            headers["X-If-Range-Evaluation"] = if_range_reason

        if byte_range is None:
            headers["Content-Length"] = str(total_length)
            self._write_response(HTTPStatus.OK, headers, body, head=head)
            return

        partial = body[byte_range.start : byte_range.end + 1]
        headers["Content-Range"] = (
            f"bytes {byte_range.start}-{byte_range.end}/{total_length}"
        )
        headers["Content-Length"] = str(len(partial))
        self._write_response(HTTPStatus.PARTIAL_CONTENT, headers, partial, head=head)

    def _representation_headers(
        self,
        *,
        media_type: str,
        content_encoding: str,
        etag: str,
        last_modified: str,
        negotiation: NegotiationResult,
    ) -> dict[str, str]:
        headers = {
            "Content-Type": f"{media_type}; charset=utf-8",
            "ETag": etag,
            "Last-Modified": last_modified,
            "Vary": "Accept, Accept-Encoding",
            "X-Negotiation": json.dumps(
                negotiation.to_dict(),
                ensure_ascii=True,
                separators=(",", ":"),
            ),
        }
        if content_encoding != "identity":
            headers["Content-Encoding"] = content_encoding
        return headers

    def _send_range_error(
        self,
        error: RangeError,
        *,
        range_header: str,
        total_length: int,
        etag: str,
        last_modified: str,
        negotiation: NegotiationResult,
        head: bool,
    ) -> None:
        document = {
            "error": {
                "code": error.code,
                "message": error.message,
                "range": range_header,
            },
            "resource": {
                "total_length": total_length,
                "etag": etag,
                "last_modified": last_modified,
            },
            "range_interpretation": "selected representation bytes",
        }
        self._send_json_document(
            HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE,
            document,
            extra_headers={
                "Content-Range": f"bytes */{total_length}",
                "Accept-Ranges": "bytes",
                "Last-Modified": last_modified,
                "Vary": "Accept, Accept-Encoding",
                "X-Negotiation": json.dumps(
                    negotiation.to_dict(),
                    ensure_ascii=True,
                    separators=(",", ":"),
                ),
            },
            head=head,
        )

    def _send_not_acceptable(
        self, negotiation: NegotiationResult, *, head: bool
    ) -> None:
        representations: list[dict[str, Any]] = []
        for media in negotiation.media_candidates:
            for encoding in negotiation.encoding_candidates:
                representations.append(
                    {
                        "media_type": media.media_type,
                        "content_encoding": encoding.content_encoding,
                        "q": media.q * encoding.q,
                        "media_q": media.q,
                        "encoding_q": encoding.q,
                        "media_q_source": media.source,
                        "encoding_q_source": encoding.source,
                        "acceptable": media.q > 0 and encoding.q > 0,
                    }
                )

        document = {
            "error": {
                "code": "not_acceptable",
                "message": "No supported media type and content-coding combination is acceptable.",
            },
            "supported_media_types": ["application/json", "text/csv"],
            "supported_content_encodings": ["identity", "gzip"],
            "supported_representations": representations,
            "media_type_candidates": [
                candidate.to_dict() for candidate in negotiation.media_candidates
            ],
            "encoding_candidates": [
                candidate.to_dict() for candidate in negotiation.encoding_candidates
            ],
        }
        self._send_json_document(
            HTTPStatus.NOT_ACCEPTABLE,
            document,
            extra_headers={
                "Vary": "Accept, Accept-Encoding",
                "X-Negotiation": json.dumps(
                    negotiation.to_dict(),
                    ensure_ascii=True,
                    separators=(",", ":"),
                ),
                "Last-Modified": self.dataset.last_modified,
            },
            head=head,
        )

    def _serve_negotiation_diagnostic(self, *, head: bool) -> None:
        negotiation = self._negotiate_request()
        document = {
            "selection": negotiation.selected.to_dict()
            if negotiation.selected
            else None,
            "acceptable": negotiation.acceptable,
            "reason": negotiation.reason,
            "negotiation": negotiation.to_dict(),
        }
        self._send_json_document(
            HTTPStatus.OK,
            document,
            extra_headers={
                "Vary": "Accept, Accept-Encoding",
                "X-Negotiation": json.dumps(
                    negotiation.to_dict(),
                    ensure_ascii=True,
                    separators=(",", ":"),
                ),
            },
            head=head,
        )

    def _serve_health(self, *, head: bool) -> None:
        document = {
            "status": "ok",
            "dataset_version": self.dataset.version,
            "record_count": len(self.dataset.records),
            "stations": self.dataset.stations,
            "period": self.dataset.period,
            "last_modified": self.dataset.last_modified,
        }
        self._send_json_document(HTTPStatus.OK, document, head=head)

    def _serve_index(self, *, head: bool) -> None:
        document = {
            "service": "wastewater monitoring HTTP export",
            "endpoints": {
                "data": "/api/monitoring?station=WWTP-A1&start=2026-11-01T00:00:00Z&end=2026-11-01T06:00:00Z",
                "files": "/api/files/monitoring.csv",
                "negotiate": "/api/negotiate",
                "health": "/health",
            },
            "manifest_files": sorted(self.dataset.files),
        }
        self._send_json_document(HTTPStatus.OK, document, head=head)

    def _send_json_error(
        self,
        status: HTTPStatus,
        code: str,
        message: str,
        *,
        extra: dict[str, Any] | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        document: dict[str, Any] = {"error": {"code": code, "message": message}}
        if extra:
            document.update(extra)
        self._send_json_document(
            status,
            document,
            extra_headers=extra_headers,
            head=self.command == "HEAD",
        )

    def _send_json_document(
        self,
        status: HTTPStatus,
        document: dict[str, Any],
        *,
        extra_headers: dict[str, str] | None = None,
        head: bool,
    ) -> None:
        body = _json_bytes(document)
        etag = compute_etag(
            body,
            media_type="application/json",
            content_encoding="identity",
            version=self.dataset.version,
        )
        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "Content-Length": str(len(body)),
            "ETag": etag,
            "Cache-Control": "no-store",
        }
        if extra_headers:
            headers.update(extra_headers)
        self._write_response(status, headers, body, head=head)

    def _write_response(
        self,
        status: HTTPStatus,
        headers: dict[str, str],
        body: bytes | None,
        *,
        head: bool,
    ) -> None:
        self.send_response(int(status))
        for name, value in headers.items():
            self.send_header(name, value)
        self.end_headers()
        if body and not head:
            self.wfile.write(body)


def create_server(
    host: str = "127.0.0.1",
    port: int = 8000,
    *,
    data_dir: Path = DEFAULT_DATA_DIR,
    verbose: bool = True,
) -> MonitoringHTTPServer:
    dataset = load_dataset(data_dir)
    return MonitoringHTTPServer((host, port), dataset, verbose=verbose)


def run_server(
    host: str = "127.0.0.1",
    port: int = 8000,
    *,
    data_dir: Path = DEFAULT_DATA_DIR,
    verbose: bool = True,
) -> None:
    server = create_server(host, port, data_dir=data_dir, verbose=verbose)
    actual_host, actual_port = server.server_address[:2]
    print(
        f"Wastewater monitoring server listening on http://{actual_host}:{actual_port}",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    run_server()
