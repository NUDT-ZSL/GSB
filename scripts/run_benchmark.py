#!/usr/bin/env python3
"""Run deterministic Ice Workshop certificate-switch benchmarks and verify each run."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
ROOT_DIR = SCRIPT_DIR.parent
sys.path.insert(0, str(SCRIPT_DIR))

from verify_run import verify_run  # noqa: E402
import workshop_common as wc  # noqa: E402


def run_command(command: list[str], *, cwd: Path | None = None, timeout: int | None = None) -> None:
    print(f"+ {' '.join(command)}", flush=True)
    subprocess.run(command, cwd=str(cwd or ROOT_DIR), check=True, timeout=timeout)


def ensure_environment() -> None:
    cert_dir = ROOT_DIR / "certs"
    if not (cert_dir / "cert-manifest.json").exists():
        run_command(["bash", str(SCRIPT_DIR / "generate_certs.sh"), str(cert_dir)])
    server_binary = ROOT_DIR / "build" / "workshop_server"
    if not server_binary.exists():
        run_command(["make", "-j2"], cwd=ROOT_DIR)


def wait_for_file(path: Path, timeout: float = 10.0) -> dict[str, Any]:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if path.exists():
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                time.sleep(0.02)
        time.sleep(0.02)
    raise TimeoutError(f"timed out waiting for {path}")


def wait_until_wall_ns(target_wall_ns: int) -> None:
    while True:
        remaining = target_wall_ns - time.time_ns()
        if remaining <= 0:
            return
        time.sleep(min(remaining / 1_000_000_000.0, 0.02))


def start_server(run_dir: Path, clients: int, seed: int) -> tuple[subprocess.Popen[Any], int, Any]:
    cert_dir = ROOT_DIR / "certs"
    server_log = (run_dir / "server.console.log").open("wb")
    command = [
        str(ROOT_DIR / "build" / "workshop_server"),
        "--port",
        "0",
        "--log-dir",
        str(run_dir),
        "--run-id",
        f"c{clients}-seed{seed}",
        "--seed",
        str(seed),
        "--old-cert",
        str(cert_dir / "old.crt"),
        "--old-key",
        str(cert_dir / "old.key"),
        "--new-cert",
        str(cert_dir / "new.crt"),
        "--new-key",
        str(cert_dir / "new.key"),
    ]
    process = subprocess.Popen(
        command,
        cwd=str(ROOT_DIR),
        stdin=subprocess.DEVNULL,
        stdout=server_log,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    try:
        meta = wait_for_file(run_dir / "server_meta.json", timeout=10.0)
    except Exception:
        if process.poll() is not None:
            server_log.close()
            console = (run_dir / "server.console.log").read_text(errors="replace")
            raise RuntimeError(f"server exited early: {console[-4000:]}") from None
        process.terminate()
        raise
    if process.poll() is not None:
        server_log.close()
        console = (run_dir / "server.console.log").read_text(errors="replace")
        raise RuntimeError(f"server exited after meta: {console[-4000:]}")
    return process, int(meta["port"]), server_log


def start_client(run_dir: Path, clients: int, seed: int, port: int) -> tuple[subprocess.Popen[Any], Any]:
    client_log = (run_dir / "client.console.log").open("wb")
    command = [
        sys.executable,
        str(SCRIPT_DIR / "workshop_client.py"),
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "--run-dir",
        str(run_dir),
        "--run-id",
        f"c{clients}-seed{seed}",
        "--seed",
        str(seed),
        "--clients",
        str(clients),
        "--cert-manifest",
        str(ROOT_DIR / "certs" / "cert-manifest.json"),
        "--join-timeout",
        "75",
    ]
    process = subprocess.Popen(
        command,
        cwd=str(ROOT_DIR),
        stdin=subprocess.DEVNULL,
        stdout=client_log,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    return process, client_log


def terminate_process(process: subprocess.Popen[Any], name: str, timeout: float = 8.0) -> int | None:
    if process.poll() is not None:
        return process.returncode
    print(f"stopping {name} pid={process.pid}", flush=True)
    process.terminate()
    try:
        return process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        process.kill()
        return process.wait(timeout=timeout)


def run_one(clients: int, repetition: int, out_root: Path, seed: int) -> dict[str, Any]:
    run_name = f"c{clients}-r{repetition:02d}"
    run_dir = out_root / run_name
    if run_dir.exists():
        shutil.rmtree(run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    started_wall_ns = time.time_ns()
    started_mono_ns = time.monotonic_ns()

    server_process: subprocess.Popen[Any] | None = None
    server_log_handle: Any = None
    client_process: subprocess.Popen[Any] | None = None
    client_log_handle: Any = None
    orchestrator: dict[str, Any] = {
        "run_name": run_name,
        "clients": clients,
        "seed": seed,
        "repetition": repetition,
        "started_wall_ns": started_wall_ns,
        "started_monotonic_ns": started_mono_ns,
        "switch_at_s": wc.SWITCH_AT_S,
    }
    error: str | None = None
    analysis: dict[str, Any] | None = None

    try:
        server_process, port, server_log_handle = start_server(run_dir, clients, seed)
        orchestrator["server_pid"] = server_process.pid
        orchestrator["server_port"] = port
        print(f"[{run_name}] server ready on 127.0.0.1:{port}", flush=True)

        client_process, client_log_handle = start_client(run_dir, clients, seed, port)
        orchestrator["client_pid"] = client_process.pid
        client_meta = wait_for_file(run_dir / "client_meta.json", timeout=20.0)
        orchestrator["client_t0_wall_ns"] = client_meta["t0_wall_ns"]
        orchestrator["client_t0_monotonic_ns"] = client_meta["t0_monotonic_ns"]

        target_rotate_wall_ns = int(client_meta["switch_at_wall_ns"])
        wait_until_wall_ns(target_rotate_wall_ns)
        orchestrator["rotate_signal_wall_ns"] = time.time_ns()
        orchestrator["rotate_signal_monotonic_ns"] = time.monotonic_ns()
        server_process.send_signal(signal.SIGUSR1)
        print(
            f"[{run_name}] sent certificate rotation SIGUSR1 at t+{wc.SWITCH_AT_S:.1f}s",
            flush=True,
        )

        try:
            client_returncode = client_process.wait(timeout=120.0)
        except subprocess.TimeoutExpired:
            client_process.kill()
            client_process.wait()
            raise TimeoutError("client benchmark timed out after 120s") from None
        orchestrator["client_returncode"] = client_returncode
        if client_returncode != 0:
            console = (run_dir / "client.console.log").read_text(errors="replace")[-4000:]
            raise RuntimeError(f"client exited {client_returncode}\n{console}")

        time.sleep(1.0)
        analysis = verify_run(run_dir)
        orchestrator["analysis_passed"] = bool(analysis.get("passed"))
    except Exception as exc:  # noqa: BLE001
        error = f"{type(exc).__name__}: {exc}"
        print(f"[{run_name}] ERROR: {error}", flush=True)
    finally:
        if client_process is not None and client_process.poll() is None:
            terminate_process(client_process, f"{run_name}-client")
        if client_log_handle is not None:
            client_log_handle.close()
        if server_process is not None:
            orchestrator["server_returncode"] = terminate_process(server_process, f"{run_name}-server")
        if server_log_handle is not None:
            server_log_handle.close()
        orchestrator["finished_wall_ns"] = time.time_ns()
        (run_dir / "orchestrator.json").write_text(
            json.dumps(orchestrator, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )

    result = {
        "run_name": run_name,
        "run_dir": str(run_dir),
        "clients": clients,
        "repetition": repetition,
        "error": error,
        "passed": bool(analysis and analysis.get("passed") and error is None),
        "analysis": analysis,
    }
    if analysis is not None:
        sla = analysis["sla"]
        print(
            f"[{run_name}] verified passed={analysis['passed']} "
            f"req={analysis['counts']['expected_requests']} "
            f"long_ok={sla['existing_long_switch_success_rate_pct']:.4f}% "
            f"attr_err={analysis['counts']['attribution_error_requests']} "
            f"drop={sla['throughput_drop_pct']:.3f}% "
            f"p99d={sla['p99_increase_ms']:.3f}ms",
            flush=True,
        )
    return result


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--clients", type=int, default=400)
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--seed", type=int, default=wc.SEED_DEFAULT)
    parser.add_argument("--out-root", type=Path, default=ROOT_DIR / "results")
    parser.add_argument("--skip-setup", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    args.out_root.mkdir(parents=True, exist_ok=True)
    if not args.skip_setup:
        ensure_environment()

    results: list[dict[str, Any]] = []
    for repetition in range(1, args.repeat + 1):
        results.append(run_one(args.clients, repetition, args.out_root, args.seed))

    aggregate_path = args.out_root / f"c{args.clients}-benchmark-results.json"
    aggregate_path.write_text(
        json.dumps(results, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    failed = [result["run_name"] for result in results if not result["passed"]]
    print(
        f"benchmark group c{args.clients}: {len(results) - len(failed)}/{len(results)} passed; "
        f"aggregate={aggregate_path}",
        flush=True,
    )
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
