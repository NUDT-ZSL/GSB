from __future__ import annotations

import threading
from pathlib import Path
from urllib.request import urlopen

from patrol_hint.server import build_server


def _get(url: str) -> bytes:
    with urlopen(url, timeout=5) as response:
        return response.read()


def test_timeline_queries_are_repeatable_and_step_addressable():
    server = build_server(Path("levels/seed_42"), "127.0.0.1", 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        host, port = server.server_address[:2]
        base = f"http://{host}:{port}"
        first = _get(base + "/api/timeline")
        second = _get(base + "/api/timeline")
        assert first == second
        step = _get(base + "/api/timeline?step=11")
        step_path = _get(base + "/api/step/11")
        timeline_path = _get(base + "/api/timeline/11")
        assert step == step_path == timeline_path
        assert b'"step":11' in step
        assert b"memory_hits" in step
        assert b"delayed_candidates" in step
        health = _get(base + "/api/health")
        assert b'"ok":true' in health
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
