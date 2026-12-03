#!/usr/bin/env python3
"""HTTP smoke test: starts uvicorn, exercises the API, restarts the server
and verifies the persisted index survives the restart.

Run:  python3 scripts/api_smoke.py
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PORT = int(os.environ.get("SMOKE_PORT", "8765"))
BASE = f"http://127.0.0.1:{PORT}"
LOG_PATH = Path("/tmp/gsb_api_smoke_uvicorn.log")


def call(method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    data = None if body is None else json.dumps(body).encode("utf-8")
    request = urllib.request.Request(
        BASE + path,
        data=data,
        method=method,
        headers={"Content-Type": "application/json"} if data is not None else {},
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def wait_health(proc: subprocess.Popen, timeout: float = 40.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"uvicorn exited early; see {LOG_PATH}")
        try:
            status, payload = call("GET", "/api/v1/health")
            if status == 200 and payload.get("status") == "ok":
                return
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.5)
    raise TimeoutError("server did not become healthy")


def start_server() -> subprocess.Popen:
    log = LOG_PATH.open("wb")
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app",
         "--host", "127.0.0.1", "--port", str(PORT)],
        cwd=str(ROOT),
        stdout=log,
        stderr=subprocess.STDOUT,
        env=os.environ.copy(),
        start_new_session=True,
    )
    wait_health(proc)
    return proc


def stop_server(proc: subprocess.Popen) -> None:
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
    except ProcessLookupError:
        pass
    try:
        proc.wait(timeout=15)
    except subprocess.TimeoutExpired:
        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        proc.wait(timeout=10)


def main() -> int:
    failures: list[str] = []

    def check(name: str, ok: bool, detail: object = "") -> None:
        print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" -- {detail}" if not ok else ""))
        if not ok:
            failures.append(name)

    proc = start_server()
    try:
        status, health = call("GET", "/api/v1/health")
        check("health ok", status == 200 and health.get("index_path"), health)

        status, generated = call("POST", "/api/v1/datasets/generate",
                                 {"seed": 20261204, "scenario": "demo"})
        check("generate demo", status == 200 and generated.get("dataset_id"), generated)
        dataset_id = generated["dataset_id"]

        status, inspection = call("POST", "/api/v1/inspections", {"dataset_id": dataset_id})
        check("inspection completed 2 segments",
              status == 200 and inspection.get("status") == "completed"
              and len(inspection.get("completed", [])) == 2,
              inspection.get("status"))
        long_segment = [c for c in inspection["completed"] if c["branch"] == "long"][0]
        long_sid = long_segment["segment_id"]
        short_sid = [c for c in inspection["completed"] if c["branch"] == "short"][0]["segment_id"]

        status, index = call("GET", f"/api/v1/index?dataset_id={dataset_id}")
        check("index lists segments", status == 200 and index["count"] == 2, index.get("count"))

        status, at_time = call("GET", "/api/v1/segments/at-time?time_sec=0.75")
        check("query by time 0.75s hits short segment",
              status == 200 and any(s["segment_id"] == short_sid for s in at_time["segments"]),
              at_time.get("match_count"))

        status, segment = call("GET", f"/api/v1/segments/{long_sid}")
        check("get full segment record", status == 200 and segment.get("scores")
              and segment.get("params_snapshot"), status)

        status, reverify = call("POST", f"/api/v1/segments/{long_sid}/reverify")
        check("reverify consistent",
              status == 200 and reverify["comparison"]["consistent"] is True,
              reverify.get("comparison"))

        status, bad = call("POST", "/api/v1/datasets/generate", {
            "seed": 1, "scenario": "demo",
            "gaps": [{"start": 5, "end": 9}, {"start": 8, "end": 12}],
        })
        check("overlap mask rejected with code",
              status == 422 and bad["error"]["code"] == "MASK_INTERVAL_OVERLAP",
              bad.get("error"))

        status, bad2 = call("POST", "/api/v1/masks/validate",
                            {"n_frames": 10, "intervals": [[9, 2]]})
        check("reversed mask rejected with code",
              status == 422 and bad2["error"]["code"] == "MASK_INTERVAL_REVERSED",
              bad2.get("error"))
    finally:
        stop_server(proc)

    # Restart: index file must be loaded from disk.
    proc = start_server()
    try:
        status, index = call("GET", "/api/v1/index")
        sids = {s["segment_id"] for s in index["segments"]}
        check("index survives server restart", short_sid in sids and long_sid in sids,
              f"count={index.get('count')}")
        # The helper only sends bodies; use a direct GET for the query string.
        with urllib.request.urlopen(f"{BASE}/api/v1/segments/at-time?frame=25", timeout=30) as resp:
            at_frame = json.loads(resp.read().decode())
        check("frame query after restart hits long segment",
              any(s["segment_id"] == long_sid for s in at_frame["segments"]),
              at_frame.get("match_count"))
    finally:
        stop_server(proc)

    if failures:
        print(f"\nAPI SMOKE FAILED: {failures}")
        print(f"uvicorn log: {LOG_PATH}")
        return 1
    print("\nAPI SMOKE PASSED (including restart persistence)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
