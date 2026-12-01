#!/usr/bin/env python3
"""拉起真实的 `python -m claim_pipeline.server` 子进程并完成 HTTP 冒烟。

自动选择空闲回环端口，结束后自动关闭服务子进程；用于一键演示与验收。
"""

from __future__ import annotations

import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))


def free_loopback_port() -> int:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])
    finally:
        sock.close()


def wait_health(base: str, timeout_s: float = 15.0) -> bool:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            with opener.open(f"{base}/healthz", timeout=1.5) as resp:
                if resp.status == 200:
                    return True
        except Exception:  # noqa: BLE001 - 启动期间重试
            time.sleep(0.25)
    return False


def main() -> int:
    port = free_loopback_port()
    base = f"http://127.0.0.1:{port}"
    log_path = ROOT / "output" / "live_server.log"
    log_path.parent.mkdir(exist_ok=True)
    log_fh = log_path.open("wb")
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "claim_pipeline.server",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        cwd=ROOT,
        stdout=log_fh,
        stderr=subprocess.STDOUT,
    )
    try:
        if not wait_health(base):
            print("[live] 服务启动失败，日志如下：")
            print(log_path.read_text(encoding="utf-8", errors="replace")[-2000:])
            return 1
        print(f"[live] 服务进程 pid={proc.pid} 监听 {base}（仅回环）")
        import http_smoke  # noqa: E402

        return http_smoke.run_checks(base)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
        log_fh.close()
        print(f"[live] 服务已停止，日志: {log_path}")


if __name__ == "__main__":
    raise SystemExit(main())
