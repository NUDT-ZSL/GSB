#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import signal
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from railway_sre.config import ConfigValidationError, load_config, validate_for_startup  # noqa: E402
from railway_sre.http_client import get_json  # noqa: E402
from railway_sre.util import atomic_write_json  # noqa: E402


def _pid_path(config: Any) -> Path:
    return config.root / "data" / "services.json"


def _process_alive(pid: int) -> bool:
    return Path(f"/proc/{pid}").exists()


def _read_pidfile(config: Any) -> dict[str, Any] | None:
    path = _pid_path(config)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None


def _health(config: Any, service: str) -> tuple[bool, dict[str, Any]]:
    try:
        status, payload = get_json(
            config.service_url(service) + "/health",
            timeout=1.5,
        )
        return status == 200 and bool(payload.get("ok")), payload
    except Exception as exc:
        return False, {"error": f"{type(exc).__name__}: {exc}"}


def _warm_databases(config: Any) -> None:
    """Pay one-time WAL/commit initialization cost before the first load batch."""
    for database_name in config.app["databases"]:
        connection = sqlite3.connect(config.database_path(database_name), timeout=10.0)
        try:
            connection.execute("PRAGMA busy_timeout = 10000")
            connection.execute("PRAGMA synchronous = NORMAL")
            connection.execute("BEGIN IMMEDIATE")
            connection.rollback()
            connection.execute("PRAGMA wal_checkpoint(PASSIVE)")
        finally:
            connection.close()


def start(config: Any) -> int:
    existing = _read_pidfile(config)
    if existing:
        alive = {
            name: pid for name, pid in existing.get("processes", {}).items() if _process_alive(pid)
        }
        if alive:
            print(
                f"服务进程已在运行: {json.dumps(alive, ensure_ascii=False)}; "
                "请先执行 stop",
                file=sys.stderr,
            )
            return 2
        _pid_path(config).unlink(missing_ok=True)

    log_dir = config.root / "data" / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    environment = os.environ.copy()
    pythonpath_parts = [str(config.root), str(ROOT)]
    if environment.get("PYTHONPATH"):
        pythonpath_parts.append(str(environment["PYTHONPATH"]))
    environment["PYTHONPATH"] = os.pathsep.join(dict.fromkeys(pythonpath_parts))
    processes: dict[str, int] = {}
    log_paths: dict[str, str] = {}
    try:
        for service in config.services:
            log_path = log_dir / f"{service}.log"
            log_handle = log_path.open("ab", buffering=0)
            process = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "railway_sre.service",
                    "--service",
                    service,
                    "--root",
                    str(config.root),
                ],
                cwd=config.root,
                env=environment,
                stdin=subprocess.DEVNULL,
                stdout=log_handle,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
            log_handle.close()
            processes[service] = process.pid
            log_paths[service] = str(log_path)

        deadline = time.monotonic() + 12.0
        health: dict[str, Any] = {}
        while time.monotonic() < deadline:
            health = {service: _health(config, service) for service in config.services}
            if all(ok for ok, _ in health.values()):
                break
            dead = [service for service, pid in processes.items() if not _process_alive(pid)]
            if dead:
                details = []
                for service in dead:
                    log_path = Path(log_paths[service])
                    tail = log_path.read_text(encoding="utf-8", errors="replace")[-4000:]
                    details.append(f"{service} 已退出，日志 {log_path}:\n{tail}")
                raise RuntimeError("\n".join(details))
            time.sleep(0.2)
        else:
            raise RuntimeError(
                "服务健康检查超时: "
                + json.dumps(
                    {
                        service: payload
                        for service, (_, payload) in health.items()
                    },
                    ensure_ascii=False,
                )
            )

        _warm_databases(config)
        atomic_write_json(
            _pid_path(config),
            {
                "started_at": time.time(),
                "processes": processes,
                "logs": log_paths,
                "services": list(config.services),
            },
        )
        print(
            json.dumps(
                {
                    "ok": True,
                    "processes": processes,
                    "entry_url": config.service_url(config.entry_service),
                    "metrics_url": config.service_url("metrics"),
                    "logs": log_paths,
                },
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
        )
        return 0
    except Exception:
        for pid in processes.values():
            try:
                os.kill(pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        raise


def stop(config: Any) -> int:
    pidfile = _read_pidfile(config)
    if not pidfile:
        print(json.dumps({"ok": True, "stopped": [], "note": "没有托管的服务进程"}))
        return 0
    processes = dict(pidfile.get("processes", {}))
    for pid in processes.values():
        try:
            os.kill(int(pid), signal.SIGTERM)
        except ProcessLookupError:
            pass
    deadline = time.monotonic() + float(
        config.app.get("recovery", {}).get("stop_timeout_seconds", 8.0)
    )
    while time.monotonic() < deadline and any(
        _process_alive(int(pid)) for pid in processes.values()
    ):
        time.sleep(0.15)
    forced: list[int] = []
    for pid in processes.values():
        if _process_alive(int(pid)):
            try:
                os.kill(int(pid), signal.SIGKILL)
                forced.append(int(pid))
            except ProcessLookupError:
                pass
    _pid_path(config).unlink(missing_ok=True)
    print(
        json.dumps(
            {
                "ok": True,
                "signalled": [int(pid) for pid in processes.values()],
                "forced_kill": forced,
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    return 0


def status(config: Any) -> int:
    pidfile = _read_pidfile(config)
    if not pidfile:
        print(json.dumps({"ok": False, "running": False, "note": "没有托管进程记录"}))
        return 1
    health = {}
    all_ok = True
    for service, pid in pidfile.get("processes", {}).items():
        ok, payload = _health(config, service)
        alive = _process_alive(int(pid))
        all_ok = all_ok and ok and alive
        health[service] = {"pid": int(pid), "alive": alive, "healthy": ok, "health": payload}
    print(
        json.dumps(
            {"ok": all_ok, "running": True, "services": health},
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
    )
    return 0 if all_ok else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="启动/停止本地调度压测服务链")
    parser.add_argument("command", choices=["start", "stop", "restart", "status"])
    parser.add_argument("--root", default=None)
    args = parser.parse_args(argv)

    try:
        config = load_config(args.root)
        if args.command in {"start", "restart"}:
            validate_for_startup(config)
    except ConfigValidationError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if args.command == "start":
        try:
            return start(config)
        except Exception as exc:
            print(f"服务启动失败: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 3
    if args.command == "stop":
        return stop(config)
    if args.command == "restart":
        stop(config)
        try:
            return start(config)
        except Exception as exc:
            print(f"服务启动失败: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 3
    return status(config)


if __name__ == "__main__":
    raise SystemExit(main())
