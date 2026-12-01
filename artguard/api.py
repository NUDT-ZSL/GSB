"""本地 HTTP 接口（仅用标准库 http.server）。

路由：
- GET  /health                       健康检查
- GET  /                             接口说明页
- GET  /api/batches                  批次列表
- GET  /api/batches/<batch_id>       批次完整记录
- GET  /api/regions?batch=<id>      候选损伤区域（默认最新批次）
- GET  /api/keypoints/<kp_id>        关键点历史（可带 ?batch=）
- GET  /api/parts/<part_id>/history  部件历史
- GET  /api/baseline                 当前基准坐标
- POST /api/inspections              提交巡检目录并执行全量处理
- POST /api/recompute                关键点/部件范围局部重算
- POST /api/generate                 固定种子生成数据集（辅助联调）

所有异常返回统一信封 ``{"ok": false, "error": {"code", "message", "details"}}``。
"""
from __future__ import annotations

import json
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import __version__
from .codes import BusinessError, E_BAD_REQUEST, E_INTERNAL
from .generate import generate_dataset
from .pipeline import recompute_batch, run_inspection
from .store import RecordStore

INDEX_HTML = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>artguard 巡检内核</title></head><body>
<h1>artguard 户外金属雕塑巡检处理内核</h1>
<ul>
<li>GET /health</li>
<li>GET /api/batches</li>
<li>GET /api/regions?batch=批次号</li>
<li>GET /api/keypoints/KP-001</li>
<li>GET /api/parts/P03/history</li>
<li>POST /api/inspections {"inspection_dir": "...", "role": "auto|baseline"}</li>
<li>POST /api/recompute {"batch_id": "...", "keypoints": ["KP-001"], "parts": ["P03"]}</li>
<li>POST /api/generate {"seed": 20260101, "out_dir": "...", "scenario": "current"}</li>
</ul></body></html>"""


def build_server(store_root: str, host: str = "127.0.0.1", port: int = 8765):
    store = RecordStore(store_root)

    class ArtguardHandler(BaseHTTPRequestHandler):
        server_version = f"artguard/{__version__}"

        def log_message(self, fmt: str, *args) -> None:  # 简洁日志
            print(f"[http] {self.address_string()} {fmt % args}")

        # -- 基础工具 ------------------------------------------------------
        def _send_json(self, status: int, payload: dict) -> None:
            body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_html(self, status: int, html: str) -> None:
            body = html.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _read_json(self) -> dict:
            length = int(self.headers.get("Content-Length", 0) or 0)
            if length <= 0:
                return {}
            if length > 64 * 1024 * 1024:
                raise BusinessError(E_BAD_REQUEST, "请求体过大", http_status=413)
            raw = self.rfile.read(length)
            try:
                data = json.loads(raw.decode("utf-8"))
            except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                raise BusinessError(E_BAD_REQUEST, f"请求体不是合法 JSON：{exc}", http_status=400)
            if not isinstance(data, dict):
                raise BusinessError(E_BAD_REQUEST, "请求体必须是 JSON 对象", http_status=400)
            return data

        def _handle(self, fn):
            try:
                return fn()
            except BusinessError as exc:
                self._send_json(exc.http_status, exc.to_envelope())
            except Exception as exc:  # noqa: BLE001 - 统一业务信封
                traceback.print_exc()
                err = BusinessError(E_INTERNAL, f"内核内部错误：{exc}", {"type": type(exc).__name__}, 500)
                self._send_json(500, err.to_envelope())

        # -- GET -----------------------------------------------------------
        def do_GET(self) -> None:  # noqa: N802
            self._handle(self._route_get)

        def _route_get(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path.rstrip("/") or "/"
            query = parse_qs(parsed.query)

            if path == "/" :
                self._send_html(200, INDEX_HTML)
                return
            if path == "/health":
                self._send_json(200, {"ok": True, "service": "artguard", "version": __version__})
                return
            if path == "/api/batches":
                self._send_json(200, {"ok": True, "batches": store.list_batches()})
                return
            if path == "/api/baseline":
                base = store.get_baseline()
                if base is None:
                    self._send_json(200, {"ok": True, "baseline": None, "message": "尚未建立基准批次"})
                else:
                    self._send_json(200, {"ok": True, "baseline": {
                        "baseline_batch_id": base.get("baseline_batch_id"),
                        "updated_at": base.get("updated_at"),
                        "keypoint_count": len(base.get("keypoints", {})),
                        "keypoints": base.get("keypoints"),
                    }})
                return
            if path == "/api/regions":
                batch = query.get("batch", [None])[0]
                regions = store.query_regions(batch)
                self._send_json(200, {"ok": True, "batch_id": batch or store.latest_batch_id(),
                                      "regions": regions})
                return
            if path.startswith("/api/batches/"):
                batch_id = path.split("/")[3]
                rec = store.load_batch(batch_id)
                self._send_json(200, {"ok": True, "batch": rec})
                return
            if path.startswith("/api/keypoints/"):
                kp_id = path.split("/")[3]
                batch = query.get("batch", [None])[0]
                if batch:
                    rec = store.load_batch(batch)
                    hit = [k for k in rec.get("keypoints", []) if k.get("kp_id") == kp_id]
                    if not hit:
                        raise BusinessError("E_KEYPOINT", f"批次 {batch} 中没有关键点 {kp_id}",
                                            {"kp_id": kp_id}, http_status=404)
                    self._send_json(200, {"ok": True, "keypoint": hit[0]})
                else:
                    self._send_json(200, {"ok": True, "kp_id": kp_id, "history": store.query_keypoint(kp_id)})
                return
            if path.startswith("/api/parts/") and path.endswith("/history"):
                part_id = path.split("/")[3]
                self._send_json(200, {"ok": True, "history": store.query_part(part_id)})
                return
            raise BusinessError("E_BAD_REQUEST", f"未知接口路径：{path}", http_status=404)

        # -- POST ----------------------------------------------------------
        def do_POST(self) -> None:  # noqa: N802
            self._handle(self._route_post)

        def _route_post(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path.rstrip("/")
            data = self._read_json()

            if path == "/api/inspections":
                inspection_dir = data.get("inspection_dir")
                if not inspection_dir or not isinstance(inspection_dir, str):
                    raise BusinessError(E_BAD_REQUEST, "缺少必填字段 inspection_dir（巡检目录绝对路径）")
                role = data.get("role", "auto")
                if role not in ("auto", "baseline", "inspection"):
                    raise BusinessError(E_BAD_REQUEST, "role 只能是 auto / baseline / inspection")
                record = run_inspection(
                    inspection_dir, store,
                    batch_id=data.get("batch_id"), role=role,
                    progress=lambda m: print(f"[pipeline] {m}"),
                )
                if record["summary"]["views_registered"] == 0:
                    failed = [
                        {"view_index": v["view_index"], "reason": v.get("reason")}
                        for v in record["views"] if v["status"] != "ok"
                    ]
                    raise BusinessError(
                        "E_POSE",
                        "本次巡检全部照片均配准失败（匹配点不足或几何配置退化），"
                        "未产生关键点偏差与候选区域；失败明细已持久化到批次记录",
                        {"batch_id": record["batch_id"], "failed_views": failed},
                        http_status=422,
                    )
                self._send_json(200, {"ok": True, "batch_id": record["batch_id"],
                                      "summary": record["summary"], "regions": record["regions"],
                                      "views": [{k: v.get(k) for k in ("view_index", "status", "business_code",
                                                                        "reason", "match_count",
                                                                        "reprojection_error_px",
                                                                        "cross_view_match_count")}
                                                for v in record["views"]]})
                return
            if path == "/api/recompute":
                batch_id = data.get("batch_id")
                if not batch_id:
                    raise BusinessError(E_BAD_REQUEST, "缺少必填字段 batch_id")
                kps = data.get("keypoints") or None
                parts = data.get("parts") or None
                if kps is not None and not isinstance(kps, list):
                    raise BusinessError(E_BAD_REQUEST, "keypoints 必须是编号数组")
                if parts is not None and not isinstance(parts, list):
                    raise BusinessError(E_BAD_REQUEST, "parts 必须是部件编号数组")
                result = recompute_batch(store, batch_id, kps, parts)
                self._send_json(200, {"ok": True, "result": result})
                return
            if path == "/api/generate":
                seed = data.get("seed")
                if seed is None:
                    raise BusinessError(E_BAD_REQUEST, "缺少必填字段 seed（整数）")
                scenario = data.get("scenario", "current")
                out_dir = data.get("out_dir") or str(store.root / "datasets" / f"seed_{seed}_{scenario}")
                info = generate_dataset(int(seed), out_dir, scenario=scenario,
                                        with_blocked_view=bool(data.get("with_blocked_view", True)),
                                        supersample=int(data.get("supersample", 2)))
                self._send_json(200, {"ok": True, "generator": info})
                return
            raise BusinessError(E_BAD_REQUEST, f"未知接口路径：{path}", http_status=404)

    server = ThreadingHTTPServer((host, port), ArtguardHandler)
    return server, store


def serve(store_root: str, host: str = "127.0.0.1", port: int = 8765) -> None:
    server, _store = build_server(store_root, host, port)
    print(f"artguard HTTP 服务已启动：http://{host}:{port} （存储目录 {store_root}）")
    print("按 Ctrl+C 停止。")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n服务停止。")
    finally:
        server.server_close()
