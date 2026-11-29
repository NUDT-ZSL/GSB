"""Local maintenance demo server (stdlib only, bound to 127.0.0.1)."""

from __future__ import annotations

import json
import mimetypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from . import util

HOST = "127.0.0.1"
DEFAULT_PORT = 8765


def _load_index(output_dir: Path) -> dict:
    components = []
    for report_path in sorted(output_dir.glob("*/report.json")):
        report = util.read_json(report_path)
        component_id = report["component"]["component_id"]
        components.append({
            "component_id": component_id,
            "version": report["version"],
            "continuity_score": report["continuity"]["score"],
            "accuracy_passed": report["accuracy"]["all_passed"],
            "kind": report["component"]["kind"],
        })
    return {"components": components}


def make_handler(output_dir: Path, web_dir: Path) -> type[BaseHTTPRequestHandler]:
    class DemoHandler(BaseHTTPRequestHandler):
        server_version = "MechInpaintDemo/1.0"

        def log_message(self, fmt, *args):  # quiet deterministic logging
            return

        def _send(self, status, body: bytes, content_type: str,
                  etag: str | None = None, cache_headers: dict | None = None):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            if etag:
                self.send_header("ETag", f'"{etag}"')
            self.send_header("Cache-Control", "no-store")
            for key, value in (cache_headers or {}).items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, payload: dict, etag: str | None = None,
                       status: int = 200):
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._send(status, body, "application/json; charset=utf-8", etag)

        def _not_found(self):
            self._send_json({"error": "not_found"}, status=404)

        def do_GET(self):
            parsed = urlparse(self.path)
            route = parsed.path
            if route in ("/", "/index.html"):
                return self._serve_file(web_dir / "index.html")
            if route.startswith("/static/"):
                return self._serve_file(web_dir / route.removeprefix("/static/"))
            if route == "/api/components":
                return self._send_json(_load_index(output_dir))
            if route == "/api/component":
                return self._component_detail(parsed)
            if route.startswith("/media/"):
                rel = route.removeprefix("/media/")
                return self._serve_file(output_dir / rel)
            self._not_found()

        def _component_detail(self, parsed):
            query = dict(item.split("=", 1) for item in
                         parsed.query.split("&") if "=" in item)
            component_id = query.get("id", "")
            report_path = output_dir / component_id / "report.json"
            if not report_path.exists():
                return self._not_found()
            report = util.read_json(report_path)
            etag = report["version"]
            # Requirement 8: switch-time version validation.
            if self.headers.get("If-None-Match") == f'"{etag}"':
                self.send_response(304)
                self.send_header("ETag", f'"{etag}"')
                self.end_headers()
                return
            expected_version = query.get("version")
            version_ok = (expected_version in (None, "", etag))
            payload = {
                "component_id": component_id,
                "version": etag,
                "version_valid": version_ok,
                "expected_version": expected_version,
                "images": {
                    "clean": f"/media/{component_id}/clean.png",
                    "damaged": f"/media/{component_id}/damaged.png",
                    "restored": f"/media/{component_id}/restored.png",
                    "mask": f"/media/{component_id}/mask.png",
                    "overlay": f"/media/{component_id}/overlay.png",
                    "orientation": f"/media/{component_id}/orientation.png",
                    "confidence": f"/media/{component_id}/confidence.png",
                    "seams": f"/media/{component_id}/seams.png",
                    "edge_offset": f"/media/{component_id}/edge_offset.png",
                },
                "continuity": report["continuity"],
                "accuracy": report["accuracy"],
                "blending": report["blending"],
                "seams": report["seams"],
                "synthesis": {
                    "total_blocks": report["synthesis"]["total_blocks"],
                    "fill_order": report["synthesis"]["fill_order"],
                },
                "sample_library": report["sample_library"],
            }
            self._send_json(payload, etag=etag)

        def _serve_file(self, path: Path):
            try:
                path = path.resolve()
                root = (web_dir if str(path).startswith(str(web_dir))
                        else output_dir).resolve()
                if not str(path).startswith(str(root)) or not path.is_file():
                    return self._not_found()
                body = path.read_bytes()
            except (OSError, ValueError):
                return self._not_found()
            content_type = mimetypes.guess_type(str(path))[0] or \
                "application/octet-stream"
            self._send(200, body, content_type)

    return DemoHandler


def serve(output_dir: str | Path, web_dir: str | Path,
          port: int = DEFAULT_PORT) -> ThreadingHTTPServer:
    output_dir = Path(output_dir).resolve()
    web_dir = Path(web_dir).resolve()
    handler = make_handler(output_dir, web_dir)
    candidates = [port] + list(range(port + 1, port + 8))
    last_error = None
    for candidate in candidates:
        try:
            httpd = ThreadingHTTPServer((HOST, candidate), handler)
            httpd.demo_root = output_dir
            print(f"[demo] listening on http://{HOST}:{candidate}")
            return httpd
        except OSError as exc:  # port busy - try next
            last_error = exc
    raise RuntimeError(f"no free port near {port}: {last_error}")
