"""本地离线 HTTP 服务：仅绑定回环地址 127.0.0.1。

接口：
- GET  /healthz                 健康检查
- GET  /                       服务说明
- POST /api/v1/analyze         提交样本清单路径与采样配置，返回完整体检结果

请求体支持三种来源组合：
  {"manifest_path": "data/samples.json", "config_path": "data/config.json"}
  {"manifest_path": "...", "config": { ...内联配置... }}
  {"manifest": { ...内联清单... }, "config": { ...内联配置... }}

同一请求体（SHA-256 相同）重复提交时直接返回首次的响应字节，保证训练侧追溯一致。
"""

from __future__ import annotations

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .errors import BusinessError, E_BAD_JSON, E_BAD_REQUEST, E_INTERNAL
from .io_utils import load_json, pretty_dumps, resolve_data_path, sha256_bytes
from .pipeline import analyze

PROJECT_ROOT = Path(__file__).resolve().parent.parent
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


class IdempotentCache:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._store: dict[str, bytes] = {}

    def get(self, key: str) -> bytes | None:
        with self._lock:
            return self._store.get(key)

    def put(self, key: str, value: bytes) -> None:
        with self._lock:
            self._store[key] = value

    def size(self) -> int:
        with self._lock:
            return len(self._store)


def build_request_inputs(body: dict[str, Any]) -> tuple[Any, dict[str, Any], dict[str, str]]:
    """从请求体解析 manifest 与 config（路径或内联），返回 (manifest, config, echo_paths)。"""
    if not isinstance(body, dict):
        raise BusinessError(E_BAD_REQUEST, "请求体必须是 JSON 对象")

    echo: dict[str, str] = {}

    if "manifest" in body:
        manifest = body["manifest"]
        if not isinstance(manifest, dict) and not isinstance(manifest, list):
            raise BusinessError(E_BAD_REQUEST, "manifest 字段必须是清单对象或样本数组")
    elif "manifest_path" in body:
        manifest_path = resolve_data_path(body["manifest_path"], PROJECT_ROOT)
        echo["manifest_path"] = str(manifest_path)
        manifest = load_json(manifest_path)
    else:
        raise BusinessError(
            E_BAD_REQUEST,
            "必须提供 manifest_path（清单路径）或 manifest（内联清单）",
        )

    if "config" in body and body["config"] is not None:
        config = body["config"]
        if not isinstance(config, dict):
            raise BusinessError(E_BAD_REQUEST, "config 字段必须是配置对象")
    elif "config_path" in body:
        config_path = resolve_data_path(body["config_path"], PROJECT_ROOT)
        echo["config_path"] = str(config_path)
        config = load_json(config_path)
    else:
        # 允许只给清单：配置走默认值，但 seed 缺失会由 normalize_config 返回 E_SEED
        config = {}

    return manifest, config, echo


def create_server(host: str = "127.0.0.1", port: int = 8765) -> ThreadingHTTPServer:
    if host not in LOOPBACK_HOSTS:
        raise ValueError(f"服务只允许监听回环地址，收到 host={host!r}")
    if host == "localhost":
        host = "127.0.0.1"

    cache = IdempotentCache()

    class ClaimHandler(BaseHTTPRequestHandler):
        server_version = "ClaimDedup/1.0"

        def log_message(self, fmt: str, *args: Any) -> None:
            sys.stderr.write(f"[claim-server] {self.address_string()} - {fmt % args}\n")

        def _send_bytes(self, status: int, payload: bytes, headers: dict[str, str] | None = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            for key, value in (headers or {}).items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(payload)

        def _send_json(self, status: int, obj: dict[str, Any], extra_headers: dict[str, str] | None = None) -> None:
            self._send_bytes(status, pretty_dumps(obj).encode("utf-8"), extra_headers)

        def do_GET(self) -> None:  # noqa: N802
            path = self.path.split("?", 1)[0]
            if path in ("/healthz", "/health"):
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "service": "claim-dedup-pipeline",
                        "host": "127.0.0.1",
                        "status": "healthy",
                        "idempotency_cache_entries": cache.size(),
                    },
                )
            elif path == "/":
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "service": "claim-dedup-pipeline",
                        "endpoints": {
                            "GET /healthz": "健康检查",
                            "POST /api/v1/analyze": "提交 {manifest_path, config_path} 或内联 manifest/config",
                        },
                        "loopback_only": True,
                    },
                )
            else:
                self._send_json(404, {"ok": False, "error_code": "E_NOT_FOUND", "message": f"未知路径: {path}"})

        def do_POST(self) -> None:  # noqa: N802
            path = self.path.split("?", 1)[0]
            if path not in ("/api/v1/analyze", "/analyze"):
                self._send_json(404, {"ok": False, "error_code": "E_NOT_FOUND", "message": f"未知路径: {path}"})
                return

            try:
                length = int(self.headers.get("Content-Length", "0"))
                raw_body = self.rfile.read(length) if length > 0 else b""
                request_hash = sha256_bytes(raw_body)

                cached = cache.get(request_hash)
                if cached is not None:
                    self._send_bytes(
                        200,
                        cached,
                        {"X-Request-Hash": request_hash, "X-Idempotent-Replay": "true"},
                    )
                    return

                try:
                    body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                except json.JSONDecodeError as exc:
                    raise BusinessError(E_BAD_JSON, f"请求体不是合法 JSON: {exc}") from exc

                manifest, config, echo = build_request_inputs(body)
                result = analyze(
                    manifest,
                    config,
                    manifest_path=echo.get("manifest_path"),
                    config_path=echo.get("config_path"),
                )
                response_bytes = pretty_dumps(result).encode("utf-8")
                cache.put(request_hash, response_bytes)
                self._send_bytes(
                    200,
                    response_bytes,
                    {"X-Request-Hash": request_hash, "X-Idempotent-Replay": "false"},
                )
            except BusinessError as exc:
                self._send_json(exc.http_status, exc.to_dict(), {"X-Request-Hash": sha256_bytes(raw_body) if 'raw_body' in locals() else ""})
            except Exception as exc:  # noqa: BLE001 - 服务边界兜底，避免线程崩溃
                sys.stderr.write(f"[claim-server] 未预期异常: {type(exc).__name__}: {exc}\n")
                self._send_json(
                    500,
                    {"ok": False, "error_code": E_INTERNAL, "message": f"服务内部错误: {type(exc).__name__}: {exc}"},
                )

    server = ThreadingHTTPServer((host, port), ClaimHandler)
    server.idempotency_cache = cache  # type: ignore[attr-defined]
    return server


def serve(host: str = "127.0.0.1", port: int = 8765) -> None:
    server = create_server(host, port)
    actual_host, actual_port = server.server_address[:2]
    print(f"理赔单证体检服务已启动: http://{actual_host}:{actual_port}")
    print("仅监听回环地址；POST /api/v1/analyze 提交 {\"manifest_path\":..., \"config_path\":...}")
    print("按 Ctrl+C 停止。")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n服务停止。")
    finally:
        server.server_close()


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="理赔单证样本体检本地服务（仅回环）")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址（仅允许回环）")
    parser.add_argument("--port", "-p", type=int, default=8765, help="监听端口（默认 8765）")
    args = parser.parse_args()
    serve(host=args.host, port=args.port)
