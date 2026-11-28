#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import http.client
import io
import json
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

from wwtp_http.config import DEFAULT_DATA_DIR, DEFAULT_REPORT_PATH
from wwtp_http.dataset import Dataset, generate_dataset, load_dataset, validate_dataset
from wwtp_http.server import create_server

SUITE_VERSION = "wwtp-http-validation-v1"
QUERY_PATH = (
    "/api/monitoring?station=WWTP-A1"
    "&start=2026-11-01T00:00:00Z"
    "&end=2026-11-01T23:59:59Z"
)


@dataclass
class Response:
    status: int
    headers: dict[str, str]
    body: bytes

    def header(self, name: str, default: str | None = None) -> str | None:
        return self.headers.get(name.lower(), default)

    @property
    def content_encoding(self) -> str:
        return self.header("content-encoding") or "identity"

    def decoded_body(self) -> bytes:
        if self.content_encoding == "gzip":
            return gzip.decompress(self.body)
        return self.body


class HTTPClient:
    def __init__(self, host: str, port: int, timeout: float = 10.0):
        self.host = host
        self.port = port
        self.timeout = timeout

    def request(
        self,
        method: str,
        path: str,
        headers: dict[str, str] | None = None,
    ) -> Response:
        connection = http.client.HTTPConnection(
            self.host, self.port, timeout=self.timeout
        )
        try:
            connection.request(method, path, headers=headers or {})
            raw = connection.getresponse()
            body = raw.read()
            response_headers = {
                name.lower(): value for name, value in raw.getheaders()
            }
            return Response(raw.status, response_headers, body)
        finally:
            connection.close()


def expected_etag(
    body: bytes,
    *,
    media_type: str,
    content_encoding: str,
    version: str,
) -> str:
    digest = hashlib.sha256()
    digest.update(b"wwtp-representation-etag-v1\0")
    digest.update(version.encode("utf-8"))
    digest.update(b"\0")
    digest.update(media_type.encode("ascii"))
    digest.update(b"\0")
    digest.update(content_encoding.encode("ascii"))
    digest.update(b"\0")
    digest.update(body)
    return f'"{digest.hexdigest()}"'


def parse_negotiation(response: Response) -> dict[str, Any]:
    value = response.header("x-negotiation")
    if not value:
        raise ValueError("X-Negotiation response header is missing")
    return json.loads(value)


class ValidationSuite:
    def __init__(self, client: HTTPClient, dataset: Dataset, data_dir: Path):
        self.client = client
        self.dataset = dataset
        self.data_dir = data_dir
        self.cases: list[dict[str, Any]] = []
        self.env: dict[str, Any] = {}

    @staticmethod
    def _json_safe(value: Any) -> Any:
        if isinstance(value, bytes):
            return {
                "bytes": len(value),
                "sha256": hashlib.sha256(value).hexdigest(),
                "preview": value[:160].decode("utf-8", errors="backslashreplace"),
            }
        if isinstance(value, (str, int, float, bool)) or value is None:
            return value
        return repr(value)

    def run_case(
        self,
        name: str,
        requests: list[dict[str, Any]],
        checker: Callable[[list[Response], Callable[..., None]], None],
    ) -> None:
        record_requests: list[dict[str, Any]] = []
        responses: list[Response] = []
        checks: list[dict[str, Any]] = []

        def check(
            condition: bool,
            label: str,
            expected: Any = None,
            actual: Any = None,
        ) -> None:
            checks.append(
                {
                    "label": label,
                    "ok": bool(condition),
                    "expected": self._json_safe(expected),
                    "actual": self._json_safe(actual),
                }
            )

        try:
            for request in requests:
                method = request.get("method", "GET")
                path = request["path"]
                headers = request.get("headers", {})
                response = self.client.request(method, path, headers)
                responses.append(response)
                record_requests.append(
                    {
                        "method": method,
                        "path": path,
                        "headers": dict(headers),
                        "status": response.status,
                        "headers_received": {
                            key: value
                            for key, value in response.headers.items()
                            if key not in {"date"}
                        },
                        "body_length": len(response.body),
                        "body_sha256": hashlib.sha256(response.body).hexdigest(),
                        "body_preview": (
                            response.decoded_body()[:220].decode(
                                "utf-8", errors="backslashreplace"
                            )
                            if response.status >= 400
                            else ""
                        ),
                    }
                )
            checker(responses, check)
        except Exception as exc:
            check(
                False,
                "case completed without exception",
                "no exception",
                f"{type(exc).__name__}: {exc}",
            )

        passed = all(item["ok"] for item in checks)
        self.cases.append(
            {
                "name": name,
                "passed": passed,
                "requests": record_requests,
                "checks": checks,
            }
        )

    def run(self) -> dict[str, Any]:
        data_csv_entry = self.dataset.files["monitoring.csv"]
        data_json_entry = self.dataset.files["monitoring.json"]
        data_json_gzip_entry = self.dataset.files["monitoring.json.gz"]
        disk_csv = (self.data_dir / data_csv_entry["relative_path"]).read_bytes()
        disk_json = (self.data_dir / data_json_entry["relative_path"]).read_bytes()
        version = self.dataset.version
        last_modified = self.dataset.last_modified
        csv_headers = {"Accept": "text/csv", "Accept-Encoding": "identity"}
        json_headers = {"Accept": "application/json", "Accept-Encoding": "identity"}

        def expected_length(response: Response, check: Callable[..., None]) -> None:
            declared = response.header("content-length")
            check(
                declared == str(len(response.body)),
                "Content-Length equals actual body length",
                str(len(response.body)),
                declared,
            )

        def manifest_default_case(
            name: str,
            media_type: str,
            entry: dict[str, Any],
            disk_body: bytes,
            headers: dict[str, str],
        ) -> None:
            def checker(responses: list[Response], check: Callable[..., None]) -> None:
                response = responses[0]
                check(response.status == 200, "status is 200", 200, response.status)
                check(
                    response.body == disk_body,
                    "unfiltered representation equals manifest file",
                    hashlib.sha256(disk_body).hexdigest(),
                    hashlib.sha256(response.body).hexdigest(),
                )
                check(
                    response.header("content-type", "").startswith(media_type),
                    "Content-Type matches representation",
                    media_type,
                    response.header("content-type"),
                )
                check(
                    response.header("content-length") == str(entry["length"]),
                    "Content-Length equals manifest length",
                    str(entry["length"]),
                    response.header("content-length"),
                )
                check(
                    response.header("etag") == entry["etag"],
                    "ETag equals manifest ETag",
                    entry["etag"],
                    response.header("etag"),
                )
                check(
                    response.header("last-modified") == last_modified,
                    "Last-Modified equals manifest value",
                    last_modified,
                    response.header("last-modified"),
                )
                expected_length(response, check)

            self.run_case(
                name,
                [{"path": "/api/monitoring", "headers": headers}],
                checker,
            )

        manifest_default_case(
            "default_json_representation_matches_manifest",
            "application/json",
            data_json_entry,
            disk_json,
            json_headers,
        )
        manifest_default_case(
            "default_csv_representation_matches_manifest",
            "text/csv",
            data_csv_entry,
            disk_csv,
            csv_headers,
        )

        def default_gzip_checker(
            responses: list[Response], check: Callable[..., None]
        ) -> None:
            response = responses[0]
            entry = data_json_gzip_entry
            manifest_gzip = (
                self.data_dir / entry["relative_path"]
            ).read_bytes()
            check(response.status == 200, "status is 200", 200, response.status)
            check(
                response.content_encoding == "gzip",
                "default full JSON response is gzip",
                "gzip",
                response.content_encoding,
            )
            check(
                response.body == manifest_gzip,
                "dynamic gzip bytes equal manifest gzip file",
                hashlib.sha256(manifest_gzip).hexdigest(),
                hashlib.sha256(response.body).hexdigest(),
            )
            check(
                gzip.decompress(response.body) == disk_json,
                "dynamic gzip decompresses to manifest JSON",
                hashlib.sha256(disk_json).hexdigest(),
                hashlib.sha256(gzip.decompress(response.body)).hexdigest(),
            )
            check(
                response.header("content-length") == str(entry["length"]),
                "dynamic gzip Content-Length equals manifest",
                str(entry["length"]),
                response.header("content-length"),
            )
            check(
                response.header("etag") == entry["etag"],
                "dynamic gzip ETag equals manifest",
                entry["etag"],
                response.header("etag"),
            )

        self.run_case(
            "default_gzip_representation_matches_manifest",
            [
                {
                    "path": "/api/monitoring",
                    "headers": {
                        "Accept": "application/json",
                        "Accept-Encoding": "gzip, identity;q=0",
                    },
                }
            ],
            default_gzip_checker,
        )

        def baseline_checker(
            responses: list[Response], check: Callable[..., None]
        ) -> None:
            response = responses[0]
            self.env["csv_baseline"] = response
            check(response.status == 200, "status is 200", 200, response.status)
            check(
                response.header("content-type", "").startswith("text/csv"),
                "Content-Type is text/csv",
                "text/csv",
                response.header("content-type"),
            )
            check(
                response.content_encoding == "identity",
                "identity representation selected",
                "identity",
                response.content_encoding,
            )
            expected_length(response, check)
            check(
                response.header("etag")
                == expected_etag(
                    response.body,
                    media_type="text/csv",
                    content_encoding="identity",
                    version=version,
                ),
                "ETag is derived from content, media type, and encoding",
                "computed ETag",
                response.header("etag"),
            )
            negotiation = parse_negotiation(response)
            selected = negotiation["selected"] or {}
            check(
                selected.get("media_type") == "text/csv",
                "negotiation selected text/csv",
                "text/csv",
                selected.get("media_type"),
            )
            check(
                selected.get("content_encoding") == "identity",
                "negotiation selected identity",
                "identity",
                selected.get("content_encoding"),
            )
            check(
                selected.get("media_q") == 0.8,
                "CSV media q equals 0.8",
                0.8,
                selected.get("media_q"),
            )
            media_candidates = {
                item["media_type"]: item
                for item in negotiation.get("media_candidates", [])
            }
            check(
                media_candidates.get("application/json", {}).get("q") == 0.4,
                "JSON media q equals 0.4",
                0.4,
                media_candidates.get("application/json", {}).get("q"),
            )
            check(
                response.header("vary") == "Accept, Accept-Encoding",
                "Vary names both negotiation headers",
                "Accept, Accept-Encoding",
                response.header("vary"),
            )

            rows = list(
                csv.DictReader(io.StringIO(response.body.decode("utf-8"), newline=""))
            )
            check(len(rows) == 48, "station/day query returns 48 rows", 48, len(rows))
            text = response.body.decode("utf-8")
            check(
                ',"设备校准,完成"\r\n' in text,
                "CSV quotes a comma-containing field",
                "quoted comma field",
                ',"设备校准,完成"\\r\\n' if ',"设备校准,完成"\r\n' in text else "not found",
            )
            check(
                '"巡检记录: ""正常"""' in text,
                "CSV doubles embedded double quotes",
                'quoted double-quote field',
                "found" if '"巡检记录: ""正常"""' in text else "not found",
            )
            check(
                '"暴雨期间\n采样延迟"' in text,
                "CSV preserves an embedded newline inside quotes",
                "quoted multi-line field",
                "found" if '"暴雨期间\n采样延迟"' in text else "not found",
            )
            check(
                any(row["cod_mg_l"] == "" for row in rows),
                "CSV represents at least one missing numeric value as empty",
                "empty numeric field",
                "present"
                if any(row["cod_mg_l"] == "" for row in rows)
                else "not present",
            )

        self.run_case(
            "csv_negotiation_escaping_and_missing_values",
            [
                {
                    "path": QUERY_PATH,
                    "headers": {
                        "Accept": "application/json;q=0.4, text/csv;q=0.8",
                        "Accept-Encoding": "identity",
                    },
                }
            ],
            baseline_checker,
        )

        def wildcard_checker(
            responses: list[Response], check: Callable[..., None]
        ) -> None:
            response = responses[0]
            baseline: Response = self.env["csv_baseline"]
            check(response.status == 200, "status is 200", 200, response.status)
            check(
                response.content_encoding == "gzip",
                "gzip selected for compressed wildcard case",
                "gzip",
                response.content_encoding,
            )
            check(
                response.decoded_body() == baseline.body,
                "gzip body decompresses to identical CSV bytes",
                hashlib.sha256(baseline.body).hexdigest(),
                hashlib.sha256(response.decoded_body()).hexdigest(),
            )
            check(
                response.header("content-type", "").startswith("text/csv"),
                "compressed CSV retains text/csv media type",
                "text/csv",
                response.header("content-type"),
            )
            expected_length(response, check)
            negotiation = parse_negotiation(response)
            candidates = {
                item["media_type"]: item
                for item in negotiation.get("media_candidates", [])
            }
            check(
                candidates.get("application/json", {}).get("q") == 0.0,
                "explicit JSON q=0 excludes JSON",
                0.0,
                candidates.get("application/json", {}).get("q"),
            )
            check(
                candidates.get("text/csv", {}).get("wildcard_hit") is True,
                "CSV records a wildcard hit",
                True,
                candidates.get("text/csv", {}).get("wildcard_hit"),
            )
            selected = negotiation["selected"] or {}
            check(
                selected.get("content_encoding") == "gzip",
                "negotiation evidence selects gzip",
                "gzip",
                selected.get("content_encoding"),
            )
            check(
                response.header("etag")
                == expected_etag(
                    response.body,
                    media_type="text/csv",
                    content_encoding="gzip",
                    version=version,
                ),
                "gzip ETag includes encoded bytes and coding",
                "computed gzip ETag",
                response.header("etag"),
            )
            check(
                response.header("etag") != baseline.header("etag"),
                "gzip ETag differs from identity ETag",
                "different ETags",
                "equal"
                if response.header("etag") == baseline.header("etag")
                else "different",
            )

        self.run_case(
            "wildcard_q0_and_gzip_negotiation",
            [
                {
                    "path": QUERY_PATH,
                    "headers": {
                        "Accept": "*/*;q=0.7, application/json;q=0",
                        "Accept-Encoding": "gzip",
                    },
                }
            ],
            wildcard_checker,
        )

        def identity_checker(
            responses: list[Response], check: Callable[..., None]
        ) -> None:
            response = responses[0]
            self.env["json_identity"] = response
            check(response.status == 200, "status is 200", 200, response.status)
            check(
                response.content_encoding == "identity",
                "explicit higher identity q wins",
                "identity",
                response.content_encoding,
            )
            document = json.loads(response.body)
            check(document["count"] == 48, "JSON query count is 48", 48, document["count"])
            check(
                any(record["cod_mg_l"] is None for record in document["records"]),
                "JSON represents missing numeric values as null",
                "null",
                "present"
                if any(record["cod_mg_l"] is None for record in document["records"])
                else "not present",
            )
            negotiation = parse_negotiation(response)
            selected = negotiation["selected"] or {}
            check(
                selected.get("encoding_q") == 1.0,
                "identity q equals 1",
                1.0,
                selected.get("encoding_q"),
            )
            check(
                selected.get("content_encoding") == "identity",
                "negotiation selects identity",
                "identity",
                selected.get("content_encoding"),
            )

        self.run_case(
            "identity_wins_over_lower_gzip_q",
            [
                {
                    "path": QUERY_PATH,
                    "headers": {
                        "Accept": "application/json",
                        "Accept-Encoding": "gzip;q=0.4, identity;q=1",
                    },
                }
            ],
            identity_checker,
        )

        def gzip_checker(
            responses: list[Response], check: Callable[..., None]
        ) -> None:
            response = responses[0]
            identity: Response = self.env["json_identity"]
            check(response.status == 200, "status is 200", 200, response.status)
            check(
                response.content_encoding == "gzip",
                "gzip selected when identity q=0",
                "gzip",
                response.content_encoding,
            )
            check(
                response.decoded_body() == identity.body,
                "gzip JSON decodes to identity JSON bytes",
                hashlib.sha256(identity.body).hexdigest(),
                hashlib.sha256(response.decoded_body()).hexdigest(),
            )
            expected_length(response, check)

        self.run_case(
            "gzip_selected_when_identity_excluded",
            [
                {
                    "path": QUERY_PATH,
                    "headers": {
                        "Accept": "application/json",
                        "Accept-Encoding": "gzip, identity;q=0",
                    },
                }
            ],
            gzip_checker,
        )

        def range_checker(
            start: int,
            end: int | None,
            *,
            suffix: int | None = None,
        ) -> Callable[[list[Response], Callable[..., None]], None]:
            def checker(
                responses: list[Response], check: Callable[..., None]
            ) -> None:
                baseline: Response = self.env["csv_baseline"]
                response = responses[0]
                total = len(baseline.body)
                if suffix is not None:
                    expected_start = max(0, total - suffix)
                    expected_end = total - 1
                else:
                    expected_start = start
                    expected_end = total - 1 if end is None else min(end, total - 1)
                expected_body = baseline.body[expected_start : expected_end + 1]
                check(response.status == 206, "status is 206", 206, response.status)
                check(
                    response.body == expected_body,
                    "range bytes equal identity representation slice",
                    hashlib.sha256(expected_body).hexdigest(),
                    hashlib.sha256(response.body).hexdigest(),
                )
                check(
                    response.header("content-range")
                    == f"bytes {expected_start}-{expected_end}/{total}",
                    "Content-Range is exact",
                    f"bytes {expected_start}-{expected_end}/{total}",
                    response.header("content-range"),
                )
                check(
                    response.header("content-length") == str(len(expected_body)),
                    "Content-Length equals range length",
                    str(len(expected_body)),
                    response.header("content-length"),
                )
                check(
                    response.header("etag") == baseline.header("etag"),
                    "206 ETag equals full representation ETag",
                    baseline.header("etag"),
                    response.header("etag"),
                )
                check(
                    response.header("accept-ranges") == "bytes",
                    "Accept-Ranges is bytes",
                    "bytes",
                    response.header("accept-ranges"),
                )

            return checker

        baseline_length = len(self.env["csv_baseline"].body)
        self.run_case(
            "range_start_end",
            [
                {
                    "path": QUERY_PATH,
                    "headers": {"Accept": "text/csv", "Range": "bytes=0-99"},
                }
            ],
            range_checker(0, 99),
        )
        self.run_case(
            "range_start_to_end",
            [
                {
                    "path": QUERY_PATH,
                    "headers": {"Accept": "text/csv", "Range": "bytes=100-"},
                }
            ],
            range_checker(100, None),
        )
        self.run_case(
            "range_suffix",
            [
                {
                    "path": QUERY_PATH,
                    "headers": {"Accept": "text/csv", "Range": "bytes=-73"},
                }
            ],
            range_checker(0, None, suffix=73),
        )
        self.run_case(
            "range_end_is_clamped_to_length",
            [
                {
                    "path": QUERY_PATH,
                    "headers": {
                        "Accept": "text/csv",
                        "Range": "bytes=10-999999",
                    },
                }
            ],
            range_checker(10, 999999),
        )

        def unsatisfiable_checker(
            responses: list[Response], check: Callable[..., None]
        ) -> None:
            baseline: Response = self.env["csv_baseline"]
            response = responses[0]
            total = len(baseline.body)
            check(response.status == 416, "status is 416", 416, response.status)
            check(
                response.header("content-range") == f"bytes */{total}",
                "416 Content-Range reports selected representation length",
                f"bytes */{total}",
                response.header("content-range"),
            )
            document = json.loads(response.body)
            check(
                document["error"]["code"] == "range_not_satisfiable",
                "416 body has structured error code",
                "range_not_satisfiable",
                document["error"]["code"],
            )
            check(
                document["resource"]["total_length"] == total,
                "416 body reports total length",
                total,
                document["resource"]["total_length"],
            )
            check(
                response.header("etag")
                == expected_etag(
                    response.body,
                    media_type="application/json",
                    content_encoding="identity",
                    version=version,
                ),
                "416 ETag identifies the error representation",
                "computed error ETag",
                response.header("etag"),
            )

        self.run_case(
            "range_unsatisfiable_returns_416",
            [
                {
                    "path": QUERY_PATH,
                    "headers": {
                        "Accept": "text/csv",
                        "Range": f"bytes={baseline_length}-",
                    },
                }
            ],
            unsatisfiable_checker,
        )

        def range_error_checker(
            expected_code: str,
        ) -> Callable[[list[Response], Callable[..., None]], None]:
            def checker(
                responses: list[Response], check: Callable[..., None]
            ) -> None:
                baseline: Response = self.env["csv_baseline"]
                total = len(baseline.body)
                response = responses[0]
                document = json.loads(response.body)
                check(response.status == 416, "status is 416", 416, response.status)
                check(
                    response.header("content-range") == f"bytes */{total}",
                    "416 Content-Range reports length",
                    f"bytes */{total}",
                    response.header("content-range"),
                )
                check(
                    document["error"]["code"] == expected_code,
                    "416 error code is specific",
                    expected_code,
                    document["error"]["code"],
                )

            return checker

        self.run_case(
            "range_malformed_returns_416",
            [
                {
                    "path": QUERY_PATH,
                    "headers": {"Accept": "text/csv", "Range": "bytes=abc"},
                }
            ],
            range_error_checker("invalid_range_syntax"),
        )
        self.run_case(
            "multiple_ranges_return_416",
            [
                {
                    "path": QUERY_PATH,
                    "headers": {
                        "Accept": "text/csv",
                        "Range": "bytes=0-1,4-5",
                    },
                }
            ],
            range_error_checker("multiple_ranges_unsupported"),
        )
        self.run_case(
            "non_bytes_range_unit_returns_416",
            [
                {
                    "path": QUERY_PATH,
                    "headers": {"Accept": "text/csv", "Range": "items=0-1"},
                }
            ],
            range_error_checker("unsupported_range_unit"),
        )
        self.run_case(
            "zero_suffix_range_returns_416",
            [
                {
                    "path": QUERY_PATH,
                    "headers": {"Accept": "text/csv", "Range": "bytes=-0"},
                }
            ],
            range_error_checker("range_not_satisfiable"),
        )

        def if_range_checker(
            expected_status: int,
            expected_body: bytes,
            *,
            expected_range: str | None,
        ) -> Callable[[list[Response], Callable[..., None]], None]:
            def checker(
                responses: list[Response], check: Callable[..., None]
            ) -> None:
                response = responses[0]
                check(
                    response.status == expected_status,
                    f"status is {expected_status}",
                    expected_status,
                    response.status,
                )
                check(
                    response.body == expected_body,
                    "response body matches expected If-Range branch",
                    hashlib.sha256(expected_body).hexdigest(),
                    hashlib.sha256(response.body).hexdigest(),
                )
                check(
                    response.header("content-range") == expected_range,
                    "Content-Range matches If-Range branch",
                    expected_range,
                    response.header("content-range"),
                )
                check(
                    response.header("x-if-range-evaluation") is not None,
                    "If-Range evaluation is reported",
                    "present",
                    response.header("x-if-range-evaluation"),
                )

            return checker

        baseline: Response = self.env["csv_baseline"]
        baseline_body = baseline.body
        current_etag = baseline.header("etag")
        if current_etag is None:
            raise RuntimeError("baseline ETag is missing")
        self.run_case(
            "if_range_current_strong_etag",
            [
                {
                    "path": QUERY_PATH,
                    "headers": {
                        "Accept": "text/csv",
                        "Range": "bytes=0-9",
                        "If-Range": current_etag,
                    },
                }
            ],
            if_range_checker(
                206,
                baseline_body[:10],
                expected_range=f"bytes 0-9/{len(baseline_body)}",
            ),
        )
        self.run_case(
            "if_range_current_http_date",
            [
                {
                    "path": QUERY_PATH,
                    "headers": {
                        "Accept": "text/csv",
                        "Range": "bytes=0-9",
                        "If-Range": last_modified,
                    },
                }
            ],
            if_range_checker(
                206,
                baseline_body[:10],
                expected_range=f"bytes 0-9/{len(baseline_body)}",
            ),
        )
        self.run_case(
            "if_range_stale_etag_ignores_range",
            [
                {
                    "path": QUERY_PATH,
                    "headers": {
                        "Accept": "text/csv",
                        "Range": "bytes=0-9",
                        "If-Range": '"stale-etag"',
                    },
                }
            ],
            if_range_checker(200, baseline_body, expected_range=None),
        )
        self.run_case(
            "if_range_weak_etag_ignores_range",
            [
                {
                    "path": QUERY_PATH,
                    "headers": {
                        "Accept": "text/csv",
                        "Range": "bytes=0-9",
                        "If-Range": f"W/{current_etag}",
                    },
                }
            ],
            if_range_checker(200, baseline_body, expected_range=None),
        )
        self.run_case(
            "if_range_invalid_ignores_range",
            [
                {
                    "path": QUERY_PATH,
                    "headers": {
                        "Accept": "text/csv",
                        "Range": "bytes=0-9",
                        "If-Range": "not-an-etag-or-date",
                    },
                }
            ],
            if_range_checker(200, baseline_body, expected_range=None),
        )
        self.run_case(
            "if_range_stale_http_date_ignores_range",
            [
                {
                    "path": QUERY_PATH,
                    "headers": {
                        "Accept": "text/csv",
                        "Range": "bytes=0-9",
                        "If-Range": "Sun, 15 Nov 2026 00:00:01 GMT",
                    },
                }
            ],
            if_range_checker(200, baseline_body, expected_range=None),
        )

        def static_csv_checker(
            responses: list[Response], check: Callable[..., None]
        ) -> None:
            response = responses[0]
            check(response.status == 200, "status is 200", 200, response.status)
            check(
                response.body == disk_csv,
                "static export equals exact CSV file bytes",
                hashlib.sha256(disk_csv).hexdigest(),
                hashlib.sha256(response.body).hexdigest(),
            )
            check(
                response.header("etag") == data_csv_entry["etag"],
                "static ETag comes from manifest",
                data_csv_entry["etag"],
                response.header("etag"),
            )
            check(
                response.header("content-length") == str(data_csv_entry["length"]),
                "static length comes from manifest",
                str(data_csv_entry["length"]),
                response.header("content-length"),
            )
            check(
                response.header("last-modified") == data_csv_entry["last_modified"],
                "static Last-Modified comes from manifest",
                data_csv_entry["last_modified"],
                response.header("last-modified"),
            )

        self.run_case(
            "manifest_static_file_is_byte_exact",
            [{"path": "/api/files/monitoring.csv", "headers": {}}],
            static_csv_checker,
        )

        def static_range_checker(
            responses: list[Response], check: Callable[..., None]
        ) -> None:
            response = responses[0]
            expected = disk_csv[123:457]
            check(response.status == 206, "status is 206", 206, response.status)
            check(
                response.body == expected,
                "static range equals original file bytes 123-456",
                hashlib.sha256(expected).hexdigest(),
                hashlib.sha256(response.body).hexdigest(),
            )
            check(
                response.header("content-range")
                == f"bytes 123-456/{len(disk_csv)}",
                "static Content-Range is exact",
                f"bytes 123-456/{len(disk_csv)}",
                response.header("content-range"),
            )
            check(
                response.header("etag") == data_csv_entry["etag"],
                "static 206 uses manifest ETag",
                data_csv_entry["etag"],
                response.header("etag"),
            )

        self.run_case(
            "manifest_static_range_is_byte_exact",
            [
                {
                    "path": "/api/files/monitoring.csv",
                    "headers": {"Range": "bytes=123-456"},
                }
            ],
            static_range_checker,
        )

        def gzip_file_checker(
            responses: list[Response], check: Callable[..., None]
        ) -> None:
            response = responses[0]
            entry = self.dataset.files["monitoring.csv.gz"]
            check(response.status == 200, "status is 200", 200, response.status)
            check(
                response.content_encoding == "gzip",
                "static compressed file has Content-Encoding gzip",
                "gzip",
                response.content_encoding,
            )
            check(
                gzip.decompress(response.body) == disk_csv,
                "static gzip file decompresses to original CSV",
                hashlib.sha256(disk_csv).hexdigest(),
                hashlib.sha256(gzip.decompress(response.body)).hexdigest(),
            )
            check(
                response.header("etag") == entry["etag"],
                "compressed static ETag comes from manifest",
                entry["etag"],
                response.header("etag"),
            )
            check(
                response.header("content-length") == str(entry["length"]),
                "compressed static length comes from manifest",
                str(entry["length"]),
                response.header("content-length"),
            )

        self.run_case(
            "manifest_gzip_static_file",
            [{"path": "/api/files/monitoring.csv.gz", "headers": {}}],
            gzip_file_checker,
        )

        def head_checker(
            responses: list[Response], check: Callable[..., None]
        ) -> None:
            response = responses[0]
            check(response.status == 200, "status is 200", 200, response.status)
            check(response.body == b"", "HEAD response has no body", b"", response.body)
            check(
                response.header("content-length") == str(data_json_entry["length"]),
                "HEAD Content-Length equals manifest length",
                str(data_json_entry["length"]),
                response.header("content-length"),
            )

        self.run_case(
            "head_static_export",
            [{"method": "HEAD", "path": "/api/files/monitoring.json", "headers": {}}],
            head_checker,
        )

        def not_acceptable_checker(
            responses: list[Response], check: Callable[..., None]
        ) -> None:
            response = responses[0]
            check(response.status == 406, "status is 406", 406, response.status)
            check(
                response.header("content-type", "").startswith("application/json"),
                "406 body is JSON",
                "application/json",
                response.header("content-type"),
            )
            document = json.loads(response.body)
            check(
                document["error"]["code"] == "not_acceptable",
                "406 body has structured error code",
                "not_acceptable",
                document["error"]["code"],
            )
            check(
                document["supported_media_types"]
                == ["application/json", "text/csv"],
                "406 lists supported media types",
                ["application/json", "text/csv"],
                document["supported_media_types"],
            )
            check(
                document["supported_content_encodings"] == ["identity", "gzip"],
                "406 lists supported content encodings",
                ["identity", "gzip"],
                document["supported_content_encodings"],
            )
            combinations = {
                (item["media_type"], item["content_encoding"]): item
                for item in document["supported_representations"]
            }
            expected_combinations = {
                ("application/json", "identity"),
                ("application/json", "gzip"),
                ("text/csv", "identity"),
                ("text/csv", "gzip"),
            }
            check(
                set(combinations) == expected_combinations,
                "406 lists all four representation combinations",
                sorted(expected_combinations),
                sorted(combinations),
            )
            check(
                all(
                    item["media_q_source"] and item["encoding_q_source"]
                    for item in combinations.values()
                ),
                "406 combinations include q-value sources",
                "all q sources populated",
                "all populated"
                if all(
                    item["media_q_source"] and item["encoding_q_source"]
                    for item in combinations.values()
                )
                else "missing source",
            )
            check(
                all(item["q"] == 0 for item in combinations.values()),
                "unsupported media types produce q=0 combinations",
                "all q=0",
                [item["q"] for item in combinations.values()],
            )
            check(
                response.header("etag")
                == expected_etag(
                    response.body,
                    media_type="application/json",
                    content_encoding="identity",
                    version=version,
                ),
                "406 ETag identifies the error representation",
                "computed error ETag",
                response.header("etag"),
            )

        self.run_case(
            "accept_xml_returns_406_with_supported_types",
            [
                {
                    "path": QUERY_PATH,
                    "headers": {
                        "Accept": "application/xml",
                        "Accept-Encoding": "identity",
                    },
                }
            ],
            not_acceptable_checker,
        )

        def all_zero_checker(
            responses: list[Response], check: Callable[..., None]
        ) -> None:
            response = responses[0]
            document = json.loads(response.body)
            check(response.status == 406, "status is 406", 406, response.status)
            check(
                all(
                    item["q"] == 0
                    for item in document["supported_representations"]
                ),
                "all representation q values are zero",
                "all q=0",
                [item["q"] for item in document["supported_representations"]],
            )

        self.run_case(
            "all_media_q_zero_returns_406",
            [
                {
                    "path": QUERY_PATH,
                    "headers": {
                        "Accept": "application/json;q=0, text/csv;q=0",
                        "Accept-Encoding": "identity",
                    },
                }
            ],
            all_zero_checker,
        )

        def encoding_zero_checker(
            responses: list[Response], check: Callable[..., None]
        ) -> None:
            response = responses[0]
            document = json.loads(response.body)
            check(response.status == 406, "status is 406", 406, response.status)
            check(
                "no supported content encoding has q > 0"
                in (parse_negotiation(response).get("reason") or ""),
                "negotiation reason identifies encoding failure",
                "encoding failure reason",
                parse_negotiation(response).get("reason"),
            )
            check(
                all(
                    not item["acceptable"]
                    for item in document["supported_representations"]
                ),
                "all representation combinations are unacceptable",
                "all false",
                [
                    item["acceptable"]
                    for item in document["supported_representations"]
                ],
            )

        self.run_case(
            "all_encodings_excluded_returns_406",
            [
                {
                    "path": QUERY_PATH,
                    "headers": {
                        "Accept": "application/json",
                        "Accept-Encoding": "*;q=0",
                    },
                }
            ],
            encoding_zero_checker,
        )

        def diagnostic_checker(
            responses: list[Response], check: Callable[..., None]
        ) -> None:
            response = responses[0]
            document = json.loads(response.body)
            check(response.status == 200, "status is 200", 200, response.status)
            check(
                document["selection"]["media_type"] == "application/json",
                "diagnostic selects application/json",
                "application/json",
                document["selection"]["media_type"],
            )
            check(
                document["selection"]["content_encoding"] == "identity",
                "diagnostic selects identity",
                "identity",
                document["selection"]["content_encoding"],
            )
            check(
                len(document["negotiation"]["representation_candidates"]) >= 1,
                "diagnostic includes ranked representation candidates",
                ">= 1",
                len(document["negotiation"]["representation_candidates"]),
            )

        self.run_case(
            "negotiation_diagnostic_endpoint",
            [
                {
                    "path": "/api/negotiate",
                    "headers": {
                        "Accept": "application/json",
                        "Accept-Encoding": "identity",
                    },
                }
            ],
            diagnostic_checker,
        )

        def date_only_checker(
            responses: list[Response], check: Callable[..., None]
        ) -> None:
            response = responses[0]
            document = json.loads(response.body)
            check(response.status == 200, "status is 200", 200, response.status)
            check(
                document["count"] == 48,
                "date-only end includes the complete UTC day",
                48,
                document["count"],
            )

        self.run_case(
            "date_only_end_is_inclusive",
            [
                {
                    "path": (
                        "/api/monitoring?station=WWTP-A1"
                        "&start=2026-11-01&end=2026-11-01"
                    ),
                    "headers": {
                        "Accept": "application/json",
                        "Accept-Encoding": "identity",
                    },
                }
            ],
            date_only_checker,
        )

        def unknown_station_checker(
            responses: list[Response], check: Callable[..., None]
        ) -> None:
            response = responses[0]
            document = json.loads(response.body)
            check(response.status == 404, "status is 404", 404, response.status)
            check(
                document["error"]["code"] == "unknown_station",
                "error code is unknown_station",
                "unknown_station",
                document["error"]["code"],
            )

        self.run_case(
            "unknown_station_returns_404",
            [
                {
                    "path": "/api/monitoring?station=UNKNOWN",
                    "headers": {"Accept": "application/json"},
                }
            ],
            unknown_station_checker,
        )

        total = len(self.cases)
        passed = sum(1 for case in self.cases if case["passed"])
        return {
            "suite": SUITE_VERSION,
            "dataset": {
                "version": version,
                "seed": self.dataset.manifest["seed"],
                "record_count": self.dataset.manifest["record_count"],
                "stations": self.dataset.stations,
                "period": self.dataset.period,
                "manifest_files": {
                    name: {
                        "length": entry["length"],
                        "etag": entry["etag"],
                        "media_type": entry["media_type"],
                        "content_encoding": entry["content_encoding"],
                    }
                    for name, entry in self.dataset.files.items()
                },
            },
            "cases": self.cases,
            "summary": {
                "total": total,
                "passed": passed,
                "failed": total - passed,
                "ok": passed == total,
            },
        }


def _load_or_generate(data_dir: Path) -> Dataset:
    if not (data_dir / "manifest.json").exists():
        generate_dataset(data_dir)
    errors = validate_dataset(data_dir)
    if errors:
        raise RuntimeError("dataset validation failed: " + "; ".join(errors))
    return load_dataset(data_dir)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run deterministic HTTP conformance checks against the monitoring service."
    )
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    parser.add_argument(
        "--report",
        type=Path,
        default=DEFAULT_REPORT_PATH,
        help="Path for the deterministic JSON report.",
    )
    parser.add_argument(
        "--base-url",
        help="Validate a separately running server (for example http://127.0.0.1:8000).",
    )
    parser.add_argument(
        "--stdout",
        action="store_true",
        help="Print the complete JSON report in addition to the summary.",
    )
    args = parser.parse_args()

    dataset = _load_or_generate(args.data_dir)
    server = None
    server_thread = None
    if args.base_url:
        split = urlsplit(args.base_url)
        if split.scheme != "http" or not split.hostname:
            parser.error("--base-url must be an http:// URL")
        client = HTTPClient(split.hostname, split.port or 80)
        mode = "external"
    else:
        server = create_server(
            "127.0.0.1",
            0,
            data_dir=args.data_dir,
            verbose=False,
        )
        server_thread = threading.Thread(target=server.serve_forever, daemon=True)
        server_thread.start()
        client = HTTPClient("127.0.0.1", int(server.server_address[1]))
        mode = "in-process-loopback"

    try:
        suite = ValidationSuite(client, dataset, args.data_dir)
        report = suite.run()
        report["server_mode"] = mode
    finally:
        if server is not None:
            server.shutdown()
            server.server_close()
        if server_thread is not None:
            server_thread.join(timeout=5)

    args.report.parent.mkdir(parents=True, exist_ok=True)
    report_text = json.dumps(
        report,
        ensure_ascii=False,
        indent=2,
        sort_keys=False,
        allow_nan=False,
    )
    args.report.write_text(report_text + "\n", encoding="utf-8")

    for case in report["cases"]:
        status = "PASS" if case["passed"] else "FAIL"
        print(f"[{status}] {case['name']}")
        if not case["passed"]:
            for check in case["checks"]:
                if not check["ok"]:
                    print(
                        f"       {check['label']}: expected={check['expected']!r} "
                        f"actual={check['actual']!r}"
                    )
    summary = report["summary"]
    print(
        f"summary: {summary['passed']}/{summary['total']} passed, "
        f"{summary['failed']} failed"
    )
    print(f"report: {args.report}")
    if args.stdout:
        print(report_text)
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
