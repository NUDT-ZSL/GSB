"""Collect the reproducible runtime environment summary."""

from __future__ import annotations

import platform
import sys


def collect_environment() -> dict:
    info: dict = {
        "python": sys.version.split()[0],
        "python_executable": sys.executable,
        "platform": platform.platform(),
        "machine": platform.machine(),
        "cpu_count_logical": __import__("os").cpu_count(),
    }
    try:
        import torch
        info["torch"] = torch.__version__
        info["torch_num_threads_default"] = torch.get_num_threads()
        info["torch_cuda_available"] = bool(torch.cuda.is_available())
        info["torch_float16_cpu_matmul"] = _fp16_cpu_probe(torch)
    except Exception as exc:  # pragma: no cover
        info["torch_error"] = repr(exc)
    try:
        import numpy as np
        info["numpy"] = np.__version__
    except Exception as exc:  # pragma: no cover
        info["numpy_error"] = repr(exc)
    try:
        import resource
        info["total_memory_mb"] = round(
            resource.getrlimit(resource.RLIMIT_AS)[0] / 1024 / 1024, 1) \
            if resource.getrlimit(resource.RLIMIT_AS)[0] != -1 else None
    except Exception:
        pass
    return info


def _fp16_cpu_probe(torch) -> bool:
    try:
        a = torch.randn(4, 8, dtype=torch.float16)
        b = torch.randn(8, 4, dtype=torch.float16)
        c = a @ b
        return bool(c.dtype == torch.float16 and torch.isfinite(c.float()).all())
    except Exception:
        return False
