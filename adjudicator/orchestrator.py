"""End-to-end acceptance orchestration (fresh subprocess per scenario)."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

from .config import MASTER_SEED, repo_root
from .environment import collect_environment
from .io_utils import write_json

SCENARIO_STEPS = [
    ("matrix", ["scenario", "matrix"]),
    ("coverage", ["scenario", "coverage"]),
    ("injection", ["scenario", "injection"]),
    ("perf", ["scenario", "perf"]),
    ("arrival", ["scenario", "arrival"]),
    ("steps", ["scenario", "steps"]),
]


def _run_step(root: Path, args: list[str], log_path: Path, env: dict,
              timeout: int = 1800) -> tuple[bool, float]:
    started = time.perf_counter()
    log_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "adjudicator.cli", *args],
            cwd=str(root), env=env, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        log_path.write_text(
            f"TIMEOUT after {timeout}s\nSTDOUT:\n{exc.stdout or ''}\nSTDERR:\n{exc.stderr or ''}",
            encoding="utf-8")
        return False, time.perf_counter() - started
    elapsed = time.perf_counter() - started
    log_path.write_text(
        f"$ python -m adjudicator.cli {' '.join(args)}\n"
        f"exit={proc.returncode} elapsed={elapsed:.2f}s\n\n--- STDOUT ---\n{proc.stdout}\n"
        f"--- STDERR ---\n{proc.stderr}\n", encoding="utf-8")
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip().splitlines()
        print(f"[orchestrator] 步骤失败: {' '.join(args)} exit={proc.returncode}")
        for line in tail[-12:]:
            print("    " + line)
    else:
        print(f"[orchestrator] OK: {' '.join(args)} ({elapsed:.1f}s)")
    return proc.returncode == 0, elapsed


def run_all(seed: int = MASTER_SEED) -> int:
    root = repo_root()
    reports = root / "reports"
    runs = reports / "runs"
    logs = reports / "logs"
    logs.mkdir(parents=True, exist_ok=True)

    write_json(reports / "environment.json", collect_environment())

    env = os.environ.copy()
    env["PYTHONHASHSEED"] = "0"
    env["OMP_NUM_THREADS"] = "1"
    env["MKL_NUM_THREADS"] = "1"
    env["OPENBLAS_NUM_THREADS"] = "1"
    env["NUMEXPR_NUM_THREADS"] = "1"

    overall_ok = True
    timings: dict[str, float] = {}

    ok, dt = _run_step(root, ["generate", "--seed", str(seed)],
                       logs / "00_generate.log", env)
    timings["generate"] = dt
    overall_ok = overall_ok and ok

    for index, (name, args) in enumerate(SCENARIO_STEPS, start=1):
        ok, dt = _run_step(root, args + ["--seed", str(seed)],
                           logs / f"{index:02d}_{name}.log", env)
        timings[name] = dt
        overall_ok = overall_ok and ok

    for run_name in ("det_run1", "det_run2"):
        out_dir = runs / run_name
        ok, dt = _run_step(
            root, ["scenario", "det", "--seed", str(seed), "--out", str(out_dir)],
            logs / f"det_{run_name}.log", env)
        timings[run_name] = dt
        overall_ok = overall_ok and ok

    ok, _ = _run_step(root, ["error-selftest"], logs / "error_selftest.log", env)
    overall_ok = overall_ok and ok

    ok, _ = _run_step(root, ["verify"], logs / "verify.log", env)
    overall_ok = overall_ok and ok

    write_json(reports / "orchestrator_timings.json", timings)

    summary_path = reports / "acceptance_summary.json"
    if summary_path.exists():
        from .io_utils import read_json
        summary = read_json(summary_path)
        passed = bool(summary.get("overall_pass"))
        print("\n================ 验收裁决 ================")
        print(f"overall_pass = {passed}")
        for check_id, check in summary.get("checks", {}).items():
            print(f"  [{'PASS' if check.get('pass') else 'FAIL'}] {check_id}: {check.get('summary', '')}")
        print(f"证据目录: {reports}")
        return 0 if passed and overall_ok else 5
    print("[orchestrator] 未找到 acceptance_summary.json，编排步骤存在失败。")
    return 5 if overall_ok else 5
