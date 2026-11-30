from __future__ import annotations

import argparse
import json
import mimetypes
import threading
import urllib.parse
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .core import (
    PRECISION_LABELS,
    ROUNDING_LABELS,
    WorkbenchError,
    execute,
)


ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = ROOT / "static"
CONFIG_DIR = ROOT / "config"
MAX_REQUEST_BYTES = 8 * 1024 * 1024

PRECISION_OPTIONS = [
    {"id": "fp16", "label": "FP16", "description": "半精度逐次归整，舍入代价最明显"},
    {"id": "fp32", "label": "FP32", "description": "单精度逐次归整，适合常规分析"},
    {"id": "fp64", "label": "FP64", "description": "不做低精度归整，作为全精度路径"},
]

ROUNDING_OPTIONS = [
    {"id": "nearest_even", "label": "就近偶数 RN"},
    {"id": "toward_zero", "label": "向零截断 RTZ"},
    {"id": "toward_positive", "label": "向正无穷 RUP"},
    {"id": "toward_negative", "label": "向负无穷 RDN"},
]


def _load_samples() -> list[dict[str, Any]]:
    preferred = [
        "standard_event_batch.json",
        "ornament_stress.json",
        "long_tone_sparse.json",
    ]
    paths = [CONFIG_DIR / name for name in preferred if (CONFIG_DIR / name).exists()]
    known = {path.name for path in paths}
    paths.extend(
        sorted(
            path
            for path in CONFIG_DIR.glob("*.json")
            if path.name not in known
        )
    )
    samples = []
    for path in paths:
        with path.open("r", encoding="utf-8") as handle:
            config = json.load(handle)
        samples.append(
            {
                "id": path.stem,
                "name": config.get("name", path.stem),
                "description": config.get("description", ""),
                "file": path.name,
                "config": config,
            }
        )
    return samples


def _json_bytes(payload: Any, status: int = 200) -> tuple[int, bytes]:
    body = json.dumps(
        payload,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return status, body


class WorkbenchHandler(BaseHTTPRequestHandler):
    server_version = "EventOps/1.0"

    def log_message(self, format: str, *args: Any) -> None:
        print(f"[event-ops] {self.address_string()} {format % args}")

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        code, body = _json_bytes(payload, status)
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_error(
        self,
        status: int,
        code: str,
        config_item: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        self._send_json(
            status,
            {
                "ok": False,
                "error": {
                    "code": code,
                    "config_item": config_item,
                    "message": message,
                    "details": details or {},
                },
            },
        )

    def _serve_file(self, path: Path) -> None:
        if not path.is_file():
            self._send_error(
                HTTPStatus.NOT_FOUND,
                "E_NOT_FOUND",
                "path",
                "本地资源不存在。",
                {"path": str(path)},
            )
            return
        content_type, _ = mimetypes.guess_type(path.name)
        if path.suffix == ".js":
            content_type = "text/javascript"
        body = path.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", f"{content_type or 'application/octet-stream'}; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/api/health":
            self._send_json(
                HTTPStatus.OK,
                {
                    "ok": True,
                    "service": "event-ops",
                    "status": "ready",
                    "mode": "local-deterministic",
                },
            )
            return
        if parsed.path == "/api/bootstrap":
            try:
                samples = _load_samples()
            except (OSError, json.JSONDecodeError) as error:
                self._send_error(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    "E_SAMPLE_LOAD_FAILED",
                    "config/*.json",
                    "本地样本加载失败。",
                    {"error": str(error)},
                )
                return
            self._send_json(
                HTTPStatus.OK,
                {
                    "ok": True,
                    "samples": samples,
                    "default_sample": samples[0]["id"] if samples else None,
                    "precision_options": PRECISION_OPTIONS,
                    "rounding_options": ROUNDING_OPTIONS,
                    "precision_labels": PRECISION_LABELS,
                    "rounding_labels": ROUNDING_LABELS,
                },
            )
            return

        if parsed.path == "/":
            self._serve_file(STATIC_DIR / "index.html")
            return
        if parsed.path.startswith("/static/"):
            relative = parsed.path.removeprefix("/static/")
            target = (STATIC_DIR / relative).resolve()
            if STATIC_DIR.resolve() not in target.parents and target != STATIC_DIR.resolve():
                self._send_error(
                    HTTPStatus.FORBIDDEN,
                    "E_STATIC_PATH",
                    "path",
                    "静态资源路径越界。",
                )
                return
            self._serve_file(target)
            return

        self._send_error(
            HTTPStatus.NOT_FOUND,
            "E_NOT_FOUND",
            "path",
            "请求路径不存在。",
            {"path": parsed.path},
        )

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path != "/api/execute":
            self._send_error(
                HTTPStatus.NOT_FOUND,
                "E_NOT_FOUND",
                "path",
                "请求路径不存在。",
                {"path": parsed.path},
            )
            return

        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            self._send_error(
                HTTPStatus.BAD_REQUEST,
                "E_REQUEST_BODY",
                "Content-Length",
                "请求缺少 Content-Length。",
            )
            return
        try:
            length = int(raw_length)
        except ValueError:
            self._send_error(
                HTTPStatus.BAD_REQUEST,
                "E_REQUEST_BODY",
                "Content-Length",
                "Content-Length 不是整数。",
            )
            return
        if length <= 0 or length > MAX_REQUEST_BYTES:
            self._send_error(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE
                if length > MAX_REQUEST_BYTES
                else HTTPStatus.BAD_REQUEST,
                "E_REQUEST_BODY",
                "Content-Length",
                "请求体为空或超过 8 MiB 限制。",
                {"length": length, "max_bytes": MAX_REQUEST_BYTES},
            )
            return

        body = self.rfile.read(length)
        try:
            config = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            self._send_error(
                HTTPStatus.BAD_REQUEST,
                "E_REQUEST_JSON",
                "request.body",
                "请求体不是合法的 UTF-8 JSON。",
                {"error": str(error)},
            )
            return

        try:
            result = execute(config)
        except WorkbenchError as error:
            self._send_json(
                HTTPStatus.UNPROCESSABLE_ENTITY,
                {"ok": False, "error": error.to_dict()},
            )
            return
        except Exception as error:  # pragma: no cover - defensive API boundary
            self._send_error(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                "E_INTERNAL",
                "engine",
                "算子执行发生未预期错误。",
                {"error": f"{type(error).__name__}: {error}"},
            )
            return

        self._send_json(HTTPStatus.OK, {"ok": True, "result": result})


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Local deterministic multi-voice event operator workbench"
    )
    parser.add_argument("--host", default="127.0.0.1", help="bind host")
    parser.add_argument("--port", default=8000, type=int, help="bind port")
    parser.add_argument(
        "--open",
        action="store_true",
        help="open the workbench in the default browser after startup",
    )
    args = parser.parse_args(argv)

    server = ThreadingHTTPServer((args.host, args.port), WorkbenchHandler)
    url = f"http://{args.host}:{args.port}/"
    print("")
    print("  EVENT OPS / POLYPHONIC ARCHIVE WORKBENCH")
    print(f"  local:    {url}")
    print("  health:   /api/health")
    print("  stop:     Ctrl+C")
    print("")
    if args.open:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[event-ops] stopped")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
