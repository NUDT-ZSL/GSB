"""PyTorch 线程池的幂等配置（interop 线程数在进程内只能设置一次）。"""

import torch

_CONFIGURED = False


def configure_threads(num_threads: int) -> None:
    global _CONFIGURED
    torch.set_num_threads(num_threads)
    if not _CONFIGURED:
        torch.set_num_interop_threads(1)
        _CONFIGURED = True
