"""Local JSON API and demo page built on the standard-library HTTP server."""

from __future__ import annotations

import argparse
import json
import sys
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import parse_qs, unquote, urlparse

from .db import LabRepository, load_config
from .recommender import (
    BatchNotFoundError,
    CurveIncompleteError,
    RecommendationEngine,
)


PACKAGE_DIR = Path(__file__).resolve().parent


def _canonical_json(payload: Any) -> str:
    return json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def _error_payload(code: str, message: str, **details: Any) -> dict[str, Any]:
    payload = {
        "code": code,
        "error_code": code,
        "message": message,
        "error": {"code": code, "message": message},
    }
    if details:
        payload["details"] = details
    return payload


class BatteryLabHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        repository: LabRepository,
        engine: RecommendationEngine,
        config: Mapping[str, Any],
    ) -> None:
        self.repository = repository
        self.engine = engine
        self.config = dict(config)
        super().__init__(server_address, BatteryLabRequestHandler)


class BatteryLabRequestHandler(BaseHTTPRequestHandler):
    server: BatteryLabHTTPServer
    protocol_version = "HTTP/1.1"
    server_version = "BatteryLab/1.0"
    sys_version = ""

    def log_message(self, fmt: str, *args: Any) -> None:
        sys.stderr.write(
            "%s - - [%s] %s\n" % (self.address_string(), self.log_date_time_string(), fmt % args)
        )

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        query = parse_qs(parsed.query)

        if path in ("/", "/demo", "/index.html"):
            self._serve_demo_page()
            return
        if path == "/health":
            self._send_json(HTTPStatus.OK, {"status": "ok", "service": "battery_lab"})
            return
        if path == "/api/batches":
            self._send_json(HTTPStatus.OK, {"batches": self.server.repository.list_batches()})
            return
        if path == "/api/failure-modes":
            self._send_json(
                HTTPStatus.OK,
                {"failure_modes": self.server.repository.get_failure_modes()},
            )
            return
        if path == "/api/rules":
            self._send_json(
                HTTPStatus.OK,
                {"association_rules": self.server.repository.get_rules()},
            )
            return
        if path == "/api/recommend":
            batch_ids = query.get("batch_id", [])
            if not batch_ids:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    _error_payload("E_BAD_REQUEST", "缺少 batch_id 查询参数。"),
                )
                return
            self._serve_recommendation(batch_ids[0])
            return

        segments = [segment for segment in path.split("/") if segment]
        if len(segments) == 2 and segments[0] == "api" and segments[1] == "batches":
            self._serve_batch_list()
            return
        if len(segments) == 3 and segments[0] == "api" and segments[1] == "batches":
            self._serve_batch(segments[2])
            return
        if (
            len(segments) == 4
            and segments[0] == "api"
            and segments[1] == "batches"
            and segments[3] == "recommendations"
        ):
            self._serve_recommendation(segments[2])
            return
        if len(segments) == 3 and segments[0] == "api" and segments[1] == "recommendations":
            self._serve_recommendation(segments[2])
            return
        if len(segments) == 3 and segments[0] == "api" and segments[1] == "cases":
            self._serve_case(segments[2])
            return
        if len(segments) == 3 and segments[0] == "api" and segments[1] == "failure-modes":
            self._serve_failure_mode(segments[2])
            return

        self._send_json(
            HTTPStatus.NOT_FOUND,
            _error_payload("E_ROUTE_NOT_FOUND", f"未找到路由 {path}。"),
        )

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        if path not in ("/api/recommend", "/api/recommendations"):
            self._send_json(
                HTTPStatus.NOT_FOUND,
                _error_payload("E_ROUTE_NOT_FOUND", f"未找到路由 {path}。"),
            )
            return

        content_length = self.headers.get("Content-Length")
        try:
            length = int(content_length or "0")
        except ValueError:
            length = 0
        if length <= 0:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                _error_payload("E_BAD_REQUEST", "请求体必须为包含 batch_id 的 JSON。"),
            )
            return

        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                _error_payload("E_BAD_REQUEST", "请求体 JSON 无法解析。"),
            )
            return

        batch_id = payload.get("batch_id") if isinstance(payload, dict) else None
        if not isinstance(batch_id, str) or not batch_id.strip():
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                _error_payload("E_BAD_REQUEST", "JSON 中缺少非空字符串 batch_id。"),
            )
            return
        self._serve_recommendation(batch_id.strip())

    def _serve_batch_list(self) -> None:
        self._send_json(HTTPStatus.OK, {"batches": self.server.repository.list_batches()})

    def _serve_batch(self, batch_id: str) -> None:
        batch = self.server.repository.get_batch(batch_id)
        if batch is None:
            self._send_batch_missing(batch_id)
            return
        self._send_json(HTTPStatus.OK, {"batch": batch})

    def _serve_recommendation(self, batch_id: str) -> None:
        fingerprint = self.server.engine.config_fingerprint()
        cached = self.server.repository.get_snapshot(batch_id, fingerprint)
        if cached is not None:
            self._send_raw_json(HTTPStatus.OK, cached)
            return

        try:
            response = self.server.engine.recommend(batch_id)
        except BatchNotFoundError:
            self._send_batch_missing(batch_id)
            return
        except CurveIncompleteError as error:
            self._send_json(
                HTTPStatus.UNPROCESSABLE_ENTITY,
                _error_payload(
                    "E_CURVE_INCOMPLETE",
                    "批次台账缺少可用的完整充放电曲线摘要。",
                    batch_id=batch_id,
                    reasons=error.reasons,
                ),
            )
            return

        body = _canonical_json(response)
        self.server.repository.save_snapshot(batch_id, fingerprint, body)
        self._send_raw_json(HTTPStatus.OK, body)

    def _send_batch_missing(self, batch_id: str) -> None:
        self._send_json(
            HTTPStatus.NOT_FOUND,
            _error_payload(
                "E_BATCH_MISSING",
                f"批次 {batch_id} 不存在。",
                batch_id=batch_id,
            ),
        )

    def _serve_case(self, case_id: str) -> None:
        case = self.server.repository.get_case(case_id)
        if case is None:
            self._send_json(
                HTTPStatus.NOT_FOUND,
                _error_payload("E_CASE_MISSING", f"历史案例 {case_id} 不存在。", case_id=case_id),
            )
            return
        self._send_json(HTTPStatus.OK, {"case": case})

    def _serve_failure_mode(self, failure_mode_id: str) -> None:
        mode = self.server.repository.get_failure_mode(failure_mode_id)
        if mode is None:
            self._send_json(
                HTTPStatus.NOT_FOUND,
                _error_payload(
                    "E_FAILURE_MODE_MISSING",
                    f"失效模式 {failure_mode_id} 不存在。",
                    failure_mode_id=failure_mode_id,
                ),
            )
            return
        self._send_json(HTTPStatus.OK, {"failure_mode": mode})

    def _serve_demo_page(self) -> None:
        page_path = PACKAGE_DIR / "demo.html"
        body = page_path.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, status: HTTPStatus, payload: Any) -> None:
        body = _canonical_json(payload)
        self._send_raw_json(status, body)

    def _send_raw_json(self, status: HTTPStatus, body: str) -> None:
        encoded = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(encoded)


def create_server(
    host: str,
    port: int,
    repository: LabRepository,
    engine: RecommendationEngine,
    config: Mapping[str, Any],
) -> BatteryLabHTTPServer:
    return BatteryLabHTTPServer((host, port), repository, engine, config)


def build_argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run the local battery lab recommendation service.")
    parser.add_argument("--host", default=None, help="listen host, default from config")
    parser.add_argument("--port", type=int, default=None, help="listen port, default from config")
    parser.add_argument("--config", default=None, help="path to local config JSON")
    parser.add_argument("--db", default=None, help="override SQLite database path")
    parser.add_argument(
        "--reset-db",
        action="store_true",
        help="drop and recreate tables before importing deterministic samples",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_argument_parser()
    args = parser.parse_args(argv)
    config = load_config(args.config)
    if args.db:
        config["database_path"] = str(Path(args.db).expanduser().resolve())

    repository = LabRepository(config)
    repository.initialize(reset=args.reset_db)
    engine = RecommendationEngine(repository, config)
    host = args.host or str(config.get("host", "127.0.0.1"))
    port = args.port if args.port is not None else int(config.get("port", 8000))
    server = create_server(host, port, repository, engine, config)
    print(
        f"battery_lab listening on http://{host}:{server.server_address[1]} "
        f"(database: {repository.database_path})",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
