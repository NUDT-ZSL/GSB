from __future__ import annotations

import json
import mimetypes
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from .analyzer import WorkspaceAnalyzer


STATIC_ROOT = Path(__file__).parent / "static"
MAX_BODY_BYTES = 2 * 1024 * 1024


class WorkbenchHTTPServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(
        self,
        server_address: tuple[str, int],
        analyzer: WorkspaceAnalyzer,
        analysis: dict[str, Any],
    ):
        super().__init__(server_address, WorkbenchRequestHandler)
        self.analyzer = analyzer
        self.analysis = analysis
        self.workbench_lock = threading.RLock()


class WorkbenchRequestHandler(BaseHTTPRequestHandler):
    server: WorkbenchHTTPServer

    def log_message(self, format_string: str, *args: Any) -> None:
        if args and str(args[1]).startswith(("4", "5")):
            super().log_message(format_string, *args)

    def do_GET(self) -> None:
        path = unquote(urlparse(self.path).path)
        if path in {"/", "/index.html"}:
            self._serve_file(STATIC_ROOT / "index.html")
            return
        if path.startswith("/static/"):
            self._serve_file(STATIC_ROOT / path.removeprefix("/static/"))
            return
        if path == "/api/bootstrap":
            self._send_json(
                {
                    "ok": True,
                    "analysis": self.server.analysis,
                }
            )
            return
        if path == "/api/health":
            self._send_json(
                {
                    "ok": True,
                    "tracks": len(self.server.analysis["tracks"]),
                    "links": len(self.server.analysis["effective_cross_links"]),
                }
            )
            return
        if path == "/api/export":
            body = json.dumps(
                self.server.analysis, ensure_ascii=False, indent=2
            ).encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header(
                "Content-Disposition",
                'attachment; filename="tracklab-analysis.json"',
            )
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if path == "/favicon.ico":
            self.send_response(HTTPStatus.NO_CONTENT)
            self.end_headers()
            return
        self._not_found()

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        if path == "/api/review":
            self._handle_review()
            return
        if path == "/api/recompute":
            self._handle_recompute()
            return
        self._not_found()

    def _handle_review(self) -> None:
        try:
            payload = self._read_json_body()
            action = str(payload.get("action", ""))
            source_track_id = str(payload.get("source_track_id", ""))
            target_track_id = payload.get("target_track_id")
            new_target_track_id = payload.get("new_target_track_id")
            with self.server.workbench_lock:
                decision = self.server.analyzer.record_decision(
                    action=action,
                    source_track_id=source_track_id,
                    target_track_id=target_track_id,
                    new_target_track_id=new_target_track_id,
                    note=str(payload.get("note", "")),
                    actor=str(payload.get("actor", "analyst")),
                )
                analysis = self.server.analyzer.analyze(
                    incremental=True,
                    clear_cache=False,
                )
                self.server.analysis = analysis
            self._send_json(
                {
                    "ok": True,
                    "decision": decision,
                    "run_summary": analysis["run_summary"],
                    "stats": analysis["stats"],
                }
            )
        except ValueError as exc:
            self._send_json(
                {
                    "ok": False,
                    "error": {
                        "code": "E_REVIEW_REQUEST",
                        "message": str(exc),
                    },
                },
                status=HTTPStatus.BAD_REQUEST,
            )
        except Exception as exc:
            self._send_json(
                {
                    "ok": False,
                    "error": {
                        "code": "E_REVIEW_FAILED",
                        "message": str(exc),
                    },
                },
                status=HTTPStatus.INTERNAL_SERVER_ERROR,
            )

    def _handle_recompute(self) -> None:
        try:
            payload = self._read_json_body(allow_empty=True)
            full = bool(payload.get("full", False))
            clear_cache = bool(payload.get("clear_cache", False))
            with self.server.workbench_lock:
                analysis = self.server.analyzer.analyze(
                    incremental=not full,
                    clear_cache=clear_cache,
                )
                self.server.analysis = analysis
            self._send_json(
                {
                    "ok": True,
                    "run_summary": analysis["run_summary"],
                    "stats": analysis["stats"],
                }
            )
        except Exception as exc:
            self._send_json(
                {
                    "ok": False,
                    "error": {
                        "code": "E_RECOMPUTE_FAILED",
                        "message": str(exc),
                    },
                },
                status=HTTPStatus.INTERNAL_SERVER_ERROR,
            )

    def _read_json_body(self, allow_empty: bool = False) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        if length > MAX_BODY_BYTES:
            raise ValueError("request body is too large")
        if length == 0:
            if allow_empty:
                return {}
            raise ValueError("JSON request body is required")
        raw = self.rfile.read(length)
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"invalid JSON: {exc}") from exc
        if not isinstance(payload, dict):
            raise ValueError("request body must be a JSON object")
        return payload

    def _serve_file(self, path: Path) -> None:
        resolved = path.resolve()
        try:
            resolved.relative_to(STATIC_ROOT.resolve())
        except ValueError:
            self._not_found()
            return
        if not resolved.is_file():
            self._not_found()
            return
        content = resolved.read_bytes()
        content_type = mimetypes.guess_type(resolved.name)[0] or "application/octet-stream"
        if content_type.startswith("text/") or content_type in {
            "application/javascript",
            "application/json",
        }:
            content_type += "; charset=utf-8"
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(content)

    def _send_json(
        self,
        payload: dict[str, Any],
        status: HTTPStatus = HTTPStatus.OK,
    ) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _not_found(self) -> None:
        self._send_json(
            {
                "ok": False,
                "error": {"code": "E_NOT_FOUND", "message": "资源不存在"},
            },
            status=HTTPStatus.NOT_FOUND,
        )


def serve(
    analyzer: WorkspaceAnalyzer,
    host: str = "127.0.0.1",
    port: int = 8765,
    open_browser: bool = False,
) -> None:
    analysis = analyzer.analyze(incremental=True)
    server = WorkbenchHTTPServer((host, port), analyzer, analysis)
    actual_host, actual_port = server.server_address[:2]
    url = f"http://{actual_host}:{actual_port}/"
    print(f"复核工作台已启动: {url}")
    print("按 Ctrl+C 停止。")
    if open_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n正在停止工作台...")
    finally:
        server.server_close()

