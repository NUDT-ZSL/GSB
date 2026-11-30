"""业务要求8: 本地 HTTP 接口 (仅标准库 http.server).

  GET  /health                      服务与当前版本
  POST /v1/batches                  接收批次, 增量重建并返回偏差估计/调用链树/关键路径/归因
  GET  /v1/traces/{trace_id}        查询某条调用链最新诊断结果
  GET  /v1/skew                     最新时钟偏差估计
  GET  /v1/versions                 批次版本列表
  GET  /v1/index                    服务 -> 调用标识索引
非法输入返回 HTTP 400 与 E_xxx 业务码.
"""

import hashlib
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import engine
from .errors import DiagError, UnknownTraceError
from .models import parse_batch


def _json_bytes(obj):
    return json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8")


class DiagHandler(BaseHTTPRequestHandler):
    server_version = "sigdiag/1.0"

    # ---- 基础 ----
    def log_message(self, fmt, *args):  # 静默访问日志
        pass

    def _send(self, status, obj):
        body = _json_bytes(obj)
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_error(self, exc):
        self._send(400, {"error": exc.to_dict(), "exit_code": exc.exit_code})

    # ---- GET ----
    def do_GET(self):
        try:
            self._route_get()
        except DiagError as exc:
            self._send_error(exc)
        except Exception as exc:  # noqa: BLE001
            self._send(500, {"error": {"code": "E_INTERNAL", "message": str(exc)}})

    def _route_get(self):
        store = self.server.store
        path = self.path.split("?", 1)[0].rstrip("/")
        if path == "/health":
            self._send(200, {"status": "ok", "version": store.current_version()})
        elif path == "/v1/skew":
            snapshot = store.latest_skew_snapshot()
            self._send(200, {"skew": snapshot})
        elif path == "/v1/versions":
            self._send(200, {"versions": store.list_versions()})
        elif path == "/v1/index":
            from .models import build_call_index

            self._send(200, {"call_index": build_call_index(store.all_spans())})
        elif path.startswith("/v1/traces/"):
            trace_id = path.rsplit("/", 1)[-1]
            result = store.get_trace_result(trace_id)
            if result is None:
                raise UnknownTraceError("未知 trace: %s" % trace_id)
            self._send(200, result)
        else:
            self._send(404, {"error": {"code": "E_NOT_FOUND", "message": self.path}})

    # ---- POST ----
    def do_POST(self):
        try:
            self._route_post()
        except DiagError as exc:
            self._send_error(exc)
        except Exception as exc:  # noqa: BLE001
            self._send(500, {"error": {"code": "E_INTERNAL", "message": str(exc)}})

    def _route_post(self):
        path = self.path.split("?", 1)[0].rstrip("/")
        if path != "/v1/batches":
            self._send(404, {"error": {"code": "E_NOT_FOUND", "message": self.path}})
            return
        length = int(self.headers.get("Content-Length") or 0)
        text = self.rfile.read(length).decode("utf-8")
        spans, events, retract, batch_id = parse_batch(text)
        store = self.server.store
        payload_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
        version = store.ingest_batch(batch_id, spans, events, retract, payload_hash)
        outcome = engine.rebuild(store, version=version)
        self._send(
            200,
            {
                "version": version,
                "batch_id": batch_id,
                "skew": outcome["skew"],
                "rebuilt_trace_ids": outcome["rebuilt_trace_ids"],
                "skipped_trace_ids": outcome["skipped_trace_ids"],
                "traces": [outcome["results"][t] for t in sorted(outcome["results"])],
            },
        )


def serve(store, host="127.0.0.1", port=8765):
    httpd = ThreadingHTTPServer((host, port), DiagHandler)
    httpd.store = store
    return httpd
