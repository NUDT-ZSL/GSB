"""Standard-library HTTP server for the local interactive demo."""

from __future__ import annotations

import json
import mimetypes
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from .engine import Engine
from .errors import EventError, ProjectLoadError, ProjectValidationError
from .incremental import apply_event
from .parser import load_project_file, parse_project
from .sample_generator import generate_sample


WEB_ROOT = Path(__file__).resolve().parent.parent / "web"


class DemoState:
    def __init__(self, project_path: str | Path):
        self.project_path = Path(project_path)
        self.source = str(self.project_path)
        self.lock = threading.RLock()
        self.last_incremental: dict[str, Any] | None = None
        if not self.project_path.exists():
            generate_sample(self.project_path.parent)
        project = load_project_file(self.project_path)
        self.engine = Engine(project)
        self.engine.analyze()

    def result_payload(self) -> dict[str, Any]:
        return {
            "ok": True,
            "source": self.source,
            "result": self.engine.result().to_dict(include_project=True),
            "last_incremental": self.last_incremental,
        }


def _safe_static(path: str) -> Path | None:
    relative = path.lstrip("/")
    if not relative:
        relative = "index.html"
    candidate = (WEB_ROOT / relative).resolve()
    try:
        candidate.relative_to(WEB_ROOT.resolve())
    except ValueError:
        return None
    if not candidate.is_file():
        return None
    return candidate


def _event_examples() -> dict[str, Any]:
    path = Path("artifacts/generated/event_examples.json")
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            pass
    return {
        "events": [
            {
                "label": "替换 M001",
                "event": {
                    "type": "replace_material",
                    "material_id": "M001",
                    "replacement": {
                        "id": "M001",
                        "type": "video",
                        "duration": 14,
                        "scene": "S01",
                        "attributes": {
                            "quality": 52,
                            "color": 0.62,
                            "stability": 0.8,
                            "compatibility": 45,
                        },
                        "available": 3,
                    },
                },
            },
            {
                "label": "调整 R01 参数",
                "event": {
                    "type": "update_recipe",
                    "recipe_id": "R01",
                    "step_id": "grade",
                    "params": {"contrast": 1.18, "saturation": 1.12},
                    "effects": {
                        "quality": {"add": 9},
                        "color": {"add": 0.08},
                    },
                },
            },
        ]
    }


class DemoHandler(BaseHTTPRequestHandler):
    state: DemoState

    def log_message(self, format: str, *args: Any) -> None:
        print(f"[web] {self.address_string()} - {format % args}")

    def _send_bytes(
        self,
        body: bytes,
        *,
        status: int = 200,
        content_type: str = "application/octet-stream",
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, value: Any, *, status: int = 200) -> None:
        body = json.dumps(
            value,
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        self._send_bytes(
            body,
            status=status,
            content_type="application/json; charset=utf-8",
        )

    def _error(self, exc: Exception, *, status: int = 400) -> None:
        if isinstance(exc, (ProjectValidationError, ProjectLoadError, EventError)):
            payload = exc.to_dict()
        else:
            payload = {
                "ok": False,
                "issues": [
                    {
                        "code": "error",
                        "path": "$",
                        "message": str(exc),
                    }
                ],
            }
        self._send_json(payload, status=status)

    def _read_json(self) -> Any:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            raise EventError("request body is empty", "$")
        if length > 8 * 1024 * 1024:
            raise EventError("request body is too large", "$")
        raw = self.rfile.read(length)
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise EventError(f"invalid JSON: {exc}", "$") from exc

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        try:
            if parsed.path == "/api/state":
                with self.state.lock:
                    self._send_json(self.state.result_payload())
                return
            if parsed.path == "/api/project":
                with self.state.lock:
                    self._send_json(
                        {
                            "ok": True,
                            "project": self.state.engine.project.raw,
                        }
                    )
                return
            if parsed.path == "/api/event-examples":
                self._send_json({"ok": True, **_event_examples()})
                return
            if parsed.path == "/api/search":
                query = parse_qs(parsed.query, keep_blank_values=True)
                material_type = query.get("type", [None])[0]
                text_query = query.get("q", [None])[0]
                attributes: dict[str, float] = {}
                for item in query.get("attr", []):
                    if ":" in item:
                        key, raw = item.split(":", 1)
                    elif "=" in item:
                        key, raw = item.split("=", 1)
                    else:
                        continue
                    try:
                        attributes[key] = float(raw)
                    except ValueError:
                        continue
                with self.state.lock:
                    result = self.state.engine.result().search_assets(
                        material_type=material_type,
                        attributes=attributes,
                        query=text_query,
                    )
                self._send_json({"ok": True, **result})
                return
            if parsed.path == "/health":
                self._send_json({"ok": True, "status": "ready"})
                return
            static_path = _safe_static(parsed.path)
            if static_path is not None:
                mime, _ = mimetypes.guess_type(static_path.name)
                self._send_bytes(
                    static_path.read_bytes(),
                    content_type=(mime or "application/octet-stream")
                    + ("; charset=utf-8" if mime and mime.startswith("text/") else ""),
                )
                return
            self._send_json(
                {
                    "ok": False,
                    "issues": [
                        {
                            "code": "not_found",
                            "path": parsed.path,
                            "message": "resource not found",
                        }
                    ],
                },
                status=HTTPStatus.NOT_FOUND,
            )
        except Exception as exc:  # pragma: no cover - defensive HTTP boundary
            self._error(exc, status=500)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        try:
            body = self._read_json()
            if parsed.path == "/api/load":
                project_data = body.get("project", body) if isinstance(body, dict) else body
                project = parse_project(project_data)
                engine = Engine(project)
                engine.analyze()
                with self.state.lock:
                    self.state.engine = engine
                    self.state.source = "uploaded"
                    self.state.last_incremental = None
                    payload = self.state.result_payload()
                self._send_json(payload)
                return
            if parsed.path == "/api/validate":
                project_data = body.get("project", body) if isinstance(body, dict) else body
                project = parse_project(project_data)
                engine = Engine(project)
                self._send_json(
                    {
                        "ok": True,
                        "project_id": project.project_id,
                        "counts": {
                            "materials": len(project.materials),
                            "recipes": len(project.recipes),
                            "demands": len(project.demands),
                        },
                        "graph": engine.graph,
                    }
                )
                return
            if parsed.path == "/api/event":
                event = body.get("event", body) if isinstance(body, dict) else body
                if not isinstance(event, dict):
                    raise EventError("event must be an object", "$.event")
                with self.state.lock:
                    incremental = apply_event(self.state.engine, event)
                    report = {
                        "event": incremental.event,
                        "affected": incremental.affected,
                        "consistency": incremental.consistency,
                    }
                    self.state.last_incremental = report
                    result = self.state.engine.result().to_dict(include_project=True)
                self._send_json(
                    {
                        "ok": True,
                        "result": result,
                        "incremental": report,
                    }
                )
                return
            if parsed.path == "/api/reset":
                with self.state.lock:
                    project = load_project_file(self.state.project_path)
                    self.state.engine = Engine(project)
                    self.state.engine.analyze()
                    self.state.source = str(self.state.project_path)
                    self.state.last_incremental = None
                    payload = self.state.result_payload()
                self._send_json(payload)
                return
            self._send_json(
                {
                    "ok": False,
                    "issues": [
                        {
                            "code": "not_found",
                            "path": parsed.path,
                            "message": "resource not found",
                        }
                    ],
                },
                status=HTTPStatus.NOT_FOUND,
            )
        except Exception as exc:
            self._error(exc)


def serve(
    *,
    project_path: str | Path = "artifacts/generated/sample_project.json",
    host: str = "127.0.0.1",
    port: int = 8000,
    open_browser: bool = True,
) -> None:
    state = DemoState(project_path)
    handler = type("BoundDemoHandler", (DemoHandler,), {"state": state})
    server = ThreadingHTTPServer((host, port), handler)
    url = f"http://{host}:{port}/"
    print(f"离线资产合成演示已启动: {url}")
    print("按 Ctrl+C 停止。")
    if open_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n正在停止演示服务...")
    finally:
        server.server_close()
