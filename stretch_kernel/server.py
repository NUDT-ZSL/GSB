"""标准库 http.server 本地接口。

路由:
GET  /health
GET  /segments                      段号清单
GET  /segments/<seg_id>             最新版报告
GET  /segments/<seg_id>/versions    历史版本
GET  /segments/<seg_id>/words       词级重映射表
GET  /segments/<seg_id>/audio       伸缩后 PCM (WAV)
GET  /segments/<seg_id>/v/<n>       指定版本报告
POST /segments/<seg_id>/stretch     提交伸缩 (重复请求复用结果)

统一响应: {"code": <int>, "message": str, "data": ...}
不存在段号固定返回 E_SEG。
"""

from __future__ import annotations

import hashlib
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import soundfile as sf

from .config import E_PARAM, E_SEG, OK, StretchConfig
from .generator import generate_clip, default_segments
from .pipeline import SegmentRequest, process_segment
from .store import ResultStore


class KernelState:
    def __init__(self, work_dir: str | Path, cfg: StretchConfig | None = None, seed: int = 20261203):
        self.work_dir = Path(work_dir)
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.cfg = cfg or StretchConfig()
        self.clip = generate_clip(seed=seed, sample_rate=self.cfg.sample_rate)
        self.segment_specs = {s["seg_id"]: s for s in default_segments(self.clip)}
        self.store = ResultStore(
            self.work_dir / "stretch.db",
            self.work_dir / "audio",
        )

    def submit(self, seg_id: str, override: dict | None = None) -> dict:
        spec = self.segment_specs.get(seg_id)
        if spec is None:
            return {"code": E_SEG, "message": f"段号不存在: {seg_id}", "data": None}
        request = {
            "seg_id": seg_id,
            "start": spec["start"],
            "end": spec["end"],
            "target_duration_s": spec["target_duration_s"],
            "word_targets": spec.get("word_targets"),
        }
        if override:
            for key in ("target_duration_s", "word_targets"):
                if key in override:
                    request[key] = override[key]
        request_hash = hashlib.sha256(
            json.dumps(request, ensure_ascii=False, sort_keys=True).encode("utf-8")
        ).hexdigest()

        reused = self.store.find_reusable(seg_id, request_hash)
        if reused is not None:
            return {
                "code": OK,
                "message": "reused cached result",
                "data": {
                    "version": reused["version"],
                    "reused": True,
                    "report": reused["report"],
                    "output_wav_path": reused["output_wav_path"],
                },
            }

        req = SegmentRequest(
            seg_id=request["seg_id"],
            start=request["start"],
            end=request["end"],
            target_duration_s=float(request["target_duration_s"]),
            word_targets=request["word_targets"],
        )
        words = [w.to_dict() for w in self.clip.words]
        outcome = process_segment(
            self.clip.pcm, self.clip.sample_rate, words, req, self.cfg
        )
        if outcome.get("code") not in (OK, None):
            return {"code": outcome["code"], "message": outcome.get("message", ""),
                    "data": {k: v for k, v in outcome.items() if k not in ("code", "message")}}

        saved = self.store.save_run(
            seg_id, request, request_hash, outcome["report"],
            outcome["output_pcm"], self.clip.sample_rate,
        )
        return {
            "code": OK,
            "message": "computed",
            "data": {
                "version": saved["version"],
                "reused": False,
                "report": saved["report"],
                "output_wav_path": saved["output_wav_path"],
            },
        }

    def close(self) -> None:
        self.store.close()


def make_handler(state: KernelState) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "StretchKernel/1.0"

        def log_message(self, fmt, *args):  # 安静日志
            return

        def _json(self, payload: dict, status: int = 200) -> None:
            body = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _known_seg(self, seg_id: str) -> bool:
            return seg_id in state.segment_specs

        def do_GET(self) -> None:
            path = urlparse(self.path).path.rstrip("/") or "/"
            parts = [p for p in path.split("/") if p]

            if path == "/health":
                self._json({"code": OK, "message": "ok", "data": {"service": "stretch-kernel"}})
                return
            if path == "/segments":
                self._json({"code": OK, "message": "ok",
                            "data": {"segments": state.store.list_segments(),
                                     "available": sorted(state.segment_specs)}})
                return

            if len(parts) >= 2 and parts[0] == "segments":
                seg_id = parts[1]
                if not self._known_seg(seg_id):
                    self._json({"code": E_SEG, "message": f"段号不存在: {seg_id}",
                                "data": None}, status=404)
                    return
                if len(parts) == 2:
                    seg = state.store.get_segment(seg_id)
                    if seg is None:
                        self._json({"code": E_SEG,
                                    "message": "该段尚未计算, 请先 POST 提交",
                                    "data": None}, status=404)
                        return
                    self._json({"code": OK, "message": "ok",
                                "data": {"version": seg["version"], "report": seg["report"]}})
                    return
                if parts[2] == "versions":
                    self._json({"code": OK, "message": "ok",
                                "data": {"seg_id": seg_id,
                                         "versions": state.store.list_versions(seg_id)}})
                    return
                if parts[2] == "words":
                    rows = state.store.get_word_remap(seg_id)
                    if rows is None:
                        self._json({"code": E_SEG,
                                    "message": "该段尚未计算, 请先 POST 提交",
                                    "data": None}, status=404)
                        return
                    self._json({"code": OK, "message": "ok", "data": {"words": rows}})
                    return
                if parts[2] == "audio":
                    seg = state.store.get_segment(seg_id)
                    if seg is None:
                        self._json({"code": E_SEG,
                                    "message": "该段尚未计算, 请先 POST 提交",
                                    "data": None}, status=404)
                        return
                    wav_path = Path(seg["output_wav_path"])
                    if not wav_path.exists():
                        self._json({"code": E_SEG, "message": "音频文件缺失",
                                    "data": None}, status=404)
                        return
                    data, sr = sf.read(str(wav_path), dtype="float64")
                    body = data.astype("<f4").tobytes()
                    self.send_response(200)
                    self.send_header("Content-Type", "audio/pcm-f32le")
                    self.send_header("X-Sample-Rate", str(sr))
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if parts[2] == "v" and len(parts) == 4:
                    try:
                        version = int(parts[3])
                    except ValueError:
                        self._json({"code": E_PARAM, "message": "版本号须为整数",
                                    "data": None}, status=400)
                        return
                    seg = state.store.get_segment(seg_id, version)
                    if seg is None:
                        self._json({"code": E_SEG,
                                    "message": f"段 {seg_id} 版本 {version} 不存在",
                                    "data": None}, status=404)
                        return
                    self._json({"code": OK, "message": "ok",
                                "data": {"version": seg["version"], "report": seg["report"]}})
                    return

            self._json({"code": E_SEG, "message": "未知路由", "data": None}, status=404)

        def do_POST(self) -> None:
            path = urlparse(self.path).path.rstrip("/") or "/"
            parts = [p for p in path.split("/") if p]
            if len(parts) == 3 and parts[0] == "segments" and parts[2] == "stretch":
                seg_id = parts[1]
                length = int(self.headers.get("Content-Length", 0) or 0)
                override = None
                if length:
                    try:
                        override = json.loads(self.rfile.read(length).decode("utf-8"))
                    except json.JSONDecodeError:
                        self._json({"code": E_PARAM, "message": "请求体不是合法 JSON",
                                    "data": None}, status=400)
                        return
                payload = state.submit(seg_id, override)
                status = 404 if payload["code"] == E_SEG else 200
                self._json(payload, status=status)
                return
            self._json({"code": E_SEG, "message": "未知路由", "data": None}, status=404)

    return Handler


def serve(work_dir: str | Path, host: str = "127.0.0.1", port: int = 8765,
          cfg: StretchConfig | None = None) -> None:
    state = KernelState(work_dir, cfg=cfg)
    httpd = ThreadingHTTPServer((host, port), make_handler(state))
    print(f"stretch-kernel HTTP on http://{host}:{port}  (work_dir={Path(work_dir)})")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
        state.close()
