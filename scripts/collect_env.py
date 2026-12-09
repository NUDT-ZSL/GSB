#!/usr/bin/env python3
"""Collect reproducible build/runtime environment information."""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import platform
import shutil
import subprocess
import tempfile
from pathlib import Path


def first_line(command: list[str]) -> str | None:
    try:
        result = subprocess.run(
            command, check=True, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, timeout=10,
        )
        return result.stdout.strip().splitlines()[0]
    except Exception:
        return None


def pthread_compile_test(cxx: str) -> dict[str, object]:
    source = r"""
#include <pthread.h>
#include <cstdio>
static void* worker(void*) { return nullptr; }
int main() {
    pthread_t thread;
    if (pthread_create(&thread, nullptr, worker, nullptr) != 0) return 1;
    pthread_join(thread, nullptr);
    std::puts("pthread-ok");
    return 0;
}
"""
    with tempfile.TemporaryDirectory(prefix="fk-env-") as directory:
        source_path = Path(directory) / "pthread_test.cpp"
        binary_path = Path(directory) / "pthread_test"
        source_path.write_text(source, encoding="utf-8")
        compile_command = [
            cxx, "-std=c++17", "-O2", "-pthread",
            str(source_path), "-o", str(binary_path),
        ]
        compiled = subprocess.run(compile_command, capture_output=True, text=True)
        if compiled.returncode != 0:
            return {"compile": False, "stderr": compiled.stderr[-1000:]}
        run = subprocess.run([str(binary_path)], capture_output=True, text=True)
        return {
            "compile": True,
            "run": run.returncode == 0 and "pthread-ok" in run.stdout,
            "stdout": run.stdout.strip(),
        }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--cxx", default=os.environ.get("CXX", "/usr/bin/g++"))
    args = parser.parse_args()

    cxx = args.cxx if Path(args.cxx).exists() else shutil.which("g++") or "g++"
    cmake = shutil.which("cmake") or "cmake"
    make = shutil.which("make")

    try:
        libpthread = ctypes.CDLL("libpthread.so.0")
        pthread_loaded = libpthread is not None
    except OSError:
        pthread_loaded = False

    environment = {
        "schema": "fk-environment/1",
        "python": platform.python_version(),
        "python_executable": sys_executable(),
        "platform": platform.platform(),
        "machine": platform.machine(),
        "cpu_count": os.cpu_count(),
        "cxx": cxx,
        "cxx_version": first_line([cxx, "--version"]),
        "cmake": cmake,
        "cmake_version": first_line([cmake, "--version"]),
        "make": make,
        "make_version": first_line([make, "--version"]) if make else None,
        "pthread_header": Path("/usr/include/pthread.h").exists(),
        "libpthread_so_0_loaded": pthread_loaded,
        "pthread_compile_run": pthread_compile_test(cxx),
        "path": os.environ.get("PATH", ""),
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(environment, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8")
    print(f"environment written to {args.out}")
    return 0


def sys_executable() -> str:
    import sys

    return sys.executable


if __name__ == "__main__":
    raise SystemExit(main())
