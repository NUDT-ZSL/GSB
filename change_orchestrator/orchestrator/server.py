"""本机只读 HTTP 回读接口（标准库 http.server，业务要求 8 的查询入口之一）。"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from . import storage

INDEX_HTML = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>变更窗口裁决内核 · 回读服务</title>
<style>body{font-family:sans-serif;margin:2rem;line-height:1.6}code{background:#f4f4f4;padding:.1em .3em}</style>
</head><body>
<h1>变更窗口裁决内核 · 本地回读</h1>
<p>只读接口（仅标准库）：</p>
<ul>
<li><a href="/api/health">/api/health</a> 健康检查</li>
<li><a href="/api/windows">/api/windows</a> 窗口与裁决计数</li>
<li><code>/api/readback?window_id=WIN-SEED-20261215&amp;change_id=CHG-TRD-CFG-01</code> 按窗口+变更回读冲突类型/批次/建议</li>
<li><code>/api/report?window_id=WIN-SEED-20261215</code> 读取最近一次完整裁决报告</li>
</ul>
<form action="/api/readback" method="get">
<label>window_id <input name="window_id" value="WIN-SEED-20261215"></label>
<label>change_id <input name="change_id" value="CHG-TRD-CFG-01"></label>
<button type="submit">回读</button>
</form>
</body></html>
"""


def make_handler(db_path: str | Path):
    class ReadbackHandler(BaseHTTPRequestHandler):
        server_version = "ChangeKernel/1.0"

        def log_message(self, fmt: str, *args: Any) -> None:  # 静默常规访问日志
            return

        def _send_json(self, payload: Any, status: int = 200) -> None:
            body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_html(self, html: str, status: int = 200) -> None:
            body = html.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path
            query = {k: v[0] for k, v in parse_qs(parsed.query).items()}
            try:
                if path == "/" or path == "/index.html":
                    self._send_html(INDEX_HTML)
                    return
                if path == "/api/health":
                    self._send_json({"ok": True, "service": "change-orchestrator"})
                    return
                if path == "/api/windows":
                    self._send_json({"windows": storage.list_windows(db_path)})
                    return
                if path == "/api/readback":
                    wid = query.get("window_id", "")
                    cid = query.get("change_id", "")
                    if not wid or not cid:
                        self._send_json({"error": "missing window_id or change_id"}, 400)
                        return
                    self._send_json(storage.readback_change(db_path, wid, cid))
                    return
                if path == "/api/report":
                    wid = query.get("window_id", "")
                    if not wid:
                        self._send_json({"error": "missing window_id"}, 400)
                        return
                    conn = storage.connect(db_path)
                    try:
                        row = conn.execute(
                            "SELECT report_json, result_fingerprint, run_at FROM adjudication_runs "
                            "WHERE window_id=? ORDER BY run_at DESC LIMIT 1", (wid,)).fetchone()
                    finally:
                        conn.close()
                    if row is None:
                        self._send_json({"error": f"no report for window {wid}"}, 404)
                    else:
                        self._send_json(json.loads(row["report_json"]))
                    return
                self._send_json({"error": "not_found", "path": path}, 404)
            except Exception as exc:  # 接口错误以 JSON 返回，不中断服务
                self._send_json({"error": type(exc).__name__, "message": str(exc)}, 500)

    return ReadbackHandler


def build_server(db_path: str | Path, host: str = "127.0.0.1", port: int = 8765) -> ThreadingHTTPServer:
    handler = make_handler(db_path)
    return ThreadingHTTPServer((host, port), handler)


def serve(db_path: str | Path, host: str = "127.0.0.1", port: int = 8765) -> None:
    httpd = build_server(db_path, host, port)
    actual_host, actual_port = httpd.server_address
    print(f"[serve] 变更裁决回读服务启动: http://{actual_host}:{actual_port}  (db={db_path})")
    print("[serve] Ctrl+C 停止")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n[serve] 已停止")
    finally:
        httpd.server_close()


def start_background(db_path: str | Path, host: str = "127.0.0.1", port: int = 0):
    """测试辅助：后台线程启动服务，返回 (httpd, thread)。"""
    httpd = build_server(db_path, host, port)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    return httpd, thread

