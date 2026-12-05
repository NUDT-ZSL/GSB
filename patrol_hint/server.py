"""Local http.server timeline diagnostics with deterministic JSON bodies."""

from __future__ import annotations

import argparse
import json
import sys
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from .engine import analyze
from .errors import BusinessError
from .loader import load_config
from .serialization import canonical_json_bytes, sha256_json


HTML_PAGE = """<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>夜间巡查时间线诊断</title>
  <style>
    :root { color-scheme: dark; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }
    body { margin: 0; background: #101419; color: #e7edf3; }
    header { padding: 18px 22px; border-bottom: 1px solid #2b3540; position: sticky; top: 0; background: #101419; z-index: 2; }
    h1 { font-size: 18px; margin: 0 0 10px; font-weight: 650; }
    .controls { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; color: #a9b6c4; font-size: 13px; }
    input, button { background: #19212a; color: #e7edf3; border: 1px solid #334151; border-radius: 6px; padding: 6px 9px; font: inherit; }
    button { cursor: pointer; }
    button:hover { border-color: #6d8cab; }
    main { padding: 18px 22px 40px; }
    .summary { display: flex; gap: 12px; flex-wrap: wrap; margin-bottom: 18px; }
    .card { border: 1px solid #2b3540; border-radius: 9px; padding: 12px 14px; min-width: 135px; background: #151b22; }
    .card b { display: block; color: #8fa1b4; font-size: 11px; font-weight: 500; margin-bottom: 5px; }
    table { border-collapse: collapse; width: 100%; font-size: 12px; }
    th, td { border-bottom: 1px solid #252e38; padding: 9px 10px; text-align: left; vertical-align: top; }
    th { color: #8fa1b4; font-weight: 500; position: sticky; top: 83px; background: #101419; }
    .yes { color: #87d68d; } .no { color: #ef9d93; } .muted { color: #758596; }
    .badge { display: inline-block; border: 1px solid #3b4857; padding: 1px 6px; border-radius: 999px; margin-right: 4px; }
    .hint-light { color: #9ec5e8; } .hint-focus { color: #e7c66e; } .hint-converge { color: #e69b7d; }
    pre { white-space: pre-wrap; margin: 0; font-size: 11px; color: #b7c4d1; }
    #error { color: #ef9d93; margin-top: 10px; }
  </style>
</head>
<body>
<header>
  <h1>夜间巡查 · 巡视线索时间线诊断</h1>
  <div class="controls">
    <label>步骤 <input id="step" type="number" min="0" placeholder="全部"></label>
    <button id="load">载入时间线</button>
    <span id="status" class="muted"></span>
  </div>
  <div id="error"></div>
</header>
<main>
  <div id="summary" class="summary"></div>
  <table>
    <thead><tr>
      <th>步 / 时刻</th><th>巡逻 → 玩家</th><th>可见性依据</th><th>警觉</th>
      <th>记忆命中 / 提示度</th><th>提示裁决 / 推迟</th>
    </tr></thead>
    <tbody id="rows"><tr><td colspan="6" class="muted">加载中…</td></tr></tbody>
  </table>
</main>
<script>
const esc = (v) => String(v).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmt = (v) => v == null ? '<span class="muted">—</span>' : esc(typeof v === 'string' ? v : JSON.stringify(v));
function card(label, value) { return `<div class="card"><b>${esc(label)}</b>${value}</div>`; }
async function loadTimeline() {
  const error = document.getElementById('error'); error.textContent = '';
  const step = document.getElementById('step').value.trim();
  const url = step === '' ? '/api/timeline' : `/api/timeline?step=${encodeURIComponent(step)}`;
  const response = await fetch(url, {cache: 'no-store'});
  const data = await response.json();
  if (!response.ok || !data.ok) { error.textContent = data.message || '查询失败'; return; }
  document.getElementById('status').textContent = `配置 ${data.config_sha256.slice(0,12)} · ${data.step_count} 步`;
  document.getElementById('summary').innerHTML = Object.entries(data.summary || {}).filter(([k]) => ['visible_steps','hint_count','max_alert','final_alert','budget_remaining','budget_exhausted'].includes(k)).map(([k,v]) => card(k, fmt(v))).join('');
  const rows = data.timeline || [];
  document.getElementById('rows').innerHTML = rows.map(r => {
    const v = r.visibility;
    const vis = r.visible ? '<span class="yes">可见</span>' : `<span class="no">不可见</span><br><span class="muted">${esc(r.reason)}</span>`;
    const geom = v.blocker ? `遮挡 ${esc(v.blocker)} ${v.degenerate ? '(' + esc(v.degenerate) + ')' : ''}` : (v.degenerate ? esc(v.degenerate) : 'clear');
    const scores = (r.prompt_scores||[]).map(s => `<span class="badge">${esc(s.target_id)} ${s.prompt_score}${s.memory_hit ? ' 抑制' : ''}</span>`).join('');
    const trigger = r.hint_trigger ? `<span class="hint-${esc(r.hint_trigger.level)}">${esc(r.hint_trigger.level_label)} → ${esc(r.hint_trigger.target_id)} @ ${esc(r.hint_trigger.position)}</span>` : '<span class="muted">无</span>';
    const delayed = (r.delayed_candidates||[]).map(d => `<div class="muted">${esc(d.target_id)}: ${esc(d.reason_label || d.reason)}</div>`).join('') || '<span class="muted">—</span>';
    return `<tr>
      <td>${esc(r.step)}<br><span class="muted">${esc(r.time)}</span></td>
      <td>${esc(r.patrol_position)} ${esc(r.patrol_direction)}<br><span class="muted">→ ${esc(r.player_position)}</span></td>
      <td>${vis}<br><span class="muted">${geom}</span></td>
      <td><b>${esc(r.alert_value)}</b><br><span class="muted">${esc(r.alert.alert_state)}</span></td>
      <td>${(r.memory_hits||[]).map(h => `<span class="badge">${esc(h)}</span>`).join('') || '<span class="muted">—</span>'}<br>${scores}</td>
      <td>${trigger}<br>${delayed}</td>
    </tr>`;
  }).join('') || '<tr><td colspan="6" class="muted">无步骤</td></tr>';
}
document.getElementById('load').onclick = (e) => { e.preventDefault(); loadTimeline(); };
document.getElementById('step').addEventListener('keydown', e => { if (e.key === 'Enter') loadTimeline(); });
loadTimeline();
</script>
</body>
</html>
"""


class TimelineApplication:
    def __init__(self, config_dir: str | Path) -> None:
        self.config_dir = str(config_dir)
        self.analysis = analyze(self.config_dir)
        self.config_sha256 = sha256_json(load_config(self.config_dir))
        self.step_count = len(self.analysis["timeline"])
        self._timeline_bytes = canonical_json_bytes(
            {
                "ok": True,
                "config_sha256": self.config_sha256,
                "step_count": self.step_count,
                "summary": self.analysis["summary"],
                "timeline": self.analysis["timeline"],
            },
            newline=True,
        )
        self._step_bytes = {
            record["step"]: canonical_json_bytes(
                {
                    "ok": True,
                    "config_sha256": self.config_sha256,
                    "step_count": self.step_count,
                    "summary": self.analysis["summary"],
                    "timeline": [record],
                },
                newline=True,
            )
            for record in self.analysis["timeline"]
        }
        self._hints_bytes = canonical_json_bytes(
            {
                "ok": True,
                "config_sha256": self.config_sha256,
                "step_count": self.step_count,
                "hint_timeline": self.analysis["hint_timeline"],
            },
            newline=True,
        )
        self._meta_bytes = canonical_json_bytes(
            {
                "ok": True,
                "config_sha256": self.config_sha256,
                "step_count": self.step_count,
                "level": self.analysis["level"],
                "summary": self.analysis["summary"],
            },
            newline=True,
        )

    def timeline_bytes(self, step: int | None = None) -> bytes | None:
        if step is None:
            return self._timeline_bytes
        if step < 0 or step >= self.step_count:
            return None
        return self._step_bytes[step]


def make_handler(application: TimelineApplication) -> type[BaseHTTPRequestHandler]:
    class DiagnosticHandler(BaseHTTPRequestHandler):
        server_version = "PatrolHintHTTP/1.0"

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            query = parse_qs(parsed.query)
            if parsed.path in {"/", "/index.html"}:
                self._send_bytes(HTTPStatus.OK, HTML_PAGE.encode("utf-8"), "text/html; charset=utf-8")
                return
            if parsed.path == "/favicon.ico":
                self._send_bytes(HTTPStatus.NO_CONTENT, b"", "text/plain; charset=utf-8")
                return
            if parsed.path == "/api/health":
                self._send_bytes(
                    HTTPStatus.OK,
                    canonical_json_bytes(
                        {"ok": True, "config_sha256": application.config_sha256},
                        newline=True,
                    ),
                    "application/json; charset=utf-8",
                )
                return
            if parsed.path in {"/api/meta", "/api/level"}:
                self._send_bytes(HTTPStatus.OK, application._meta_bytes, "application/json; charset=utf-8")
                return
            if parsed.path in {"/api/hints", "/api/hint-timeline"}:
                self._send_bytes(HTTPStatus.OK, application._hints_bytes, "application/json; charset=utf-8")
                return
            if parsed.path in {"/api/timeline", "/api/steps"}:
                step_value = _query_step(query)
                if step_value is not None and step_value < 0:
                    self._send_error_json(HTTPStatus.BAD_REQUEST, "INVALID_STEP", "step must be a non-negative integer")
                    return
                body = application.timeline_bytes(step_value)
                if body is None:
                    self._send_error_json(HTTPStatus.NOT_FOUND, "STEP_NOT_FOUND", f"step {step_value} is outside the timeline")
                    return
                self._send_bytes(HTTPStatus.OK, body, "application/json; charset=utf-8")
                return
            if parsed.path in {"/api/step", "/api/step/"}:
                step_value = _query_step(query)
                if step_value is None or step_value < 0:
                    self._send_error_json(HTTPStatus.BAD_REQUEST, "INVALID_STEP", "step query is required")
                    return
                body = application.timeline_bytes(step_value)
                if body is None:
                    self._send_error_json(HTTPStatus.NOT_FOUND, "STEP_NOT_FOUND", f"step {step_value} is outside the timeline")
                    return
                self._send_bytes(HTTPStatus.OK, body, "application/json; charset=utf-8")
                return
            if any(
                parsed.path.startswith(prefix)
                for prefix in ("/api/step/", "/api/steps/", "/api/timeline/")
            ):
                suffix = parsed.path.rsplit("/", 1)[-1]
                try:
                    step_value = int(suffix)
                except ValueError:
                    self._send_error_json(HTTPStatus.BAD_REQUEST, "INVALID_STEP", "step path must be an integer")
                    return
                body = application.timeline_bytes(step_value)
                if body is None:
                    self._send_error_json(HTTPStatus.NOT_FOUND, "STEP_NOT_FOUND", f"step {step_value} is outside the timeline")
                    return
                self._send_bytes(HTTPStatus.OK, body, "application/json; charset=utf-8")
                return
            self._send_error_json(HTTPStatus.NOT_FOUND, "NOT_FOUND", f"unknown path: {parsed.path}")

        def _send_bytes(self, status: HTTPStatus, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            if body:
                self.wfile.write(body)

        def _send_error_json(self, status: HTTPStatus, code: str, message: str) -> None:
            self._send_bytes(
                status,
                canonical_json_bytes(
                    {
                        "ok": False,
                        "code": code,
                        "error_code": code,
                        "message": message,
                    },
                    newline=True,
                ),
                "application/json; charset=utf-8",
            )

        def log_message(self, fmt: str, *args: Any) -> None:
            sys.stderr.write(
                f"[{self.log_date_time_string()}] {self.address_string()} {fmt % args}\n"
            )

    return DiagnosticHandler


def _query_step(query: dict[str, list[str]]) -> int | None:
    raw = query.get("step", query.get("seq", [None]))[0]
    if raw is None or raw == "":
        return None
    try:
        return int(raw)
    except ValueError:
        return -1


def build_server(
    config_dir: str | Path,
    host: str = "127.0.0.1",
    port: int = 8000,
) -> ThreadingHTTPServer:
    application = TimelineApplication(config_dir)
    server = ThreadingHTTPServer((host, port), make_handler(application))
    server.application = application  # type: ignore[attr-defined]
    return server


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Serve deterministic patrol timeline diagnostics.")
    parser.add_argument(
        "--config-dir",
        type=Path,
        default=Path("levels/seed_42"),
        help="level fixture directory",
    )
    parser.add_argument("--host", default="127.0.0.1", help="listen host")
    parser.add_argument("--port", type=int, default=8000, help="listen port (0 selects a free port)")
    args = parser.parse_args(argv)
    try:
        server = build_server(args.config_dir, args.host, args.port)
    except BusinessError as exc:
        print(json.dumps(exc.to_dict(), ensure_ascii=False), file=sys.stderr)
        return 2
    actual_host, actual_port = server.server_address[:2]
    print(
        f"serving {args.config_dir} at http://{actual_host}:{actual_port}/",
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
