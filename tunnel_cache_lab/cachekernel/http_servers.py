"""Standard-library HTTP frontends for the origin and the caching proxy."""

import http.server
import threading

from .headers import HOP_BY_HOP


def raw_headers(headers_obj):
    """http.client message object -> ordered [(name, value)] list."""
    return [
        (name, value)
        for name, value in headers_obj.items()
        if name.lower() not in HOP_BY_HOP
    ]


class _BaseHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format, *args):  # noqa: A002 - stdlib signature
        return

    def _body(self):
        length = int(self.headers.get("Content-Length", "0") or "0")
        return self.rfile.read(length) if length else b""

    def _write(self, status, headers, body):
        self.send_response(status)
        content_length = None
        for name, value in headers:
            lowered = name.lower()
            if lowered in ("content-length", "date", "server"):
                # send_response already emitted Date/Server; keeping the
                # application copies would duplicate and rewrite source order.
                if lowered == "content-length":
                    content_length = value
                continue
            self.send_header(name, value)
        self.send_header(
            "Content-Length",
            content_length if content_length is not None else str(len(body)),
        )
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)


class OriginHTTPHandler(_BaseHandler):
    server_version = "CacheLabOrigin/1.0"

    def _dispatch(self, method):
        step = self.headers.get("X-Sequence-Step", "0")
        step_info = self.server.step_lookup.get(int(step), {"step": int(step)})
        with self.server.state_lock:
            response = self.server.origin.handle(
                step_info,
                method,
                self.path,
                raw_headers(self.headers),
                self._body() if method == "PUT" else b"",
            )
        self._write(response["status"], response["headers"], response["body"])

    def do_GET(self):
        self._dispatch("GET")

    def do_PUT(self):
        self._dispatch("PUT")


class ProxyHTTPHandler(_BaseHandler):
    server_version = "CacheLabProxy/1.0"

    def _dispatch(self, method):
        step = self.headers.get("X-Sequence-Step", "0")
        step_info = self.server.step_lookup.get(int(step), {"step": int(step)})
        with self.server.engine_lock:
            result = self.server.engine.handle(
                step_info,
                method,
                self.path,
                raw_headers(self.headers),
                self._body(),
            )
        self._write(result["status"], result["headers"], result["body"])

    def do_GET(self):
        self._dispatch("GET")

    def do_PUT(self):
        self._dispatch("PUT")


def build_server(bind, port, handler, clock, **attrs):
    server = http.server.ThreadingHTTPServer(
        (bind, port), handler
    )
    server.clock = clock
    for name, value in attrs.items():
        setattr(server, name, value)
    server.state_lock = threading.Lock()
    server.engine_lock = threading.Lock()
    return server
