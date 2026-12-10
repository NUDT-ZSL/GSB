from __future__ import annotations

from pathlib import Path


class HapticKernelError(RuntimeError):
    """Base class for user-facing kernel failures."""


class SampleFormatError(HapticKernelError):
    def __init__(self, line_number: int, message: str, path: str | Path | None = None):
        self.line_number = line_number
        self.path = Path(path) if path is not None else None
        location = f"{self.path}:{line_number}" if self.path is not None else f"第 {line_number} 行"
        super().__init__(f"样本格式错误（{location}）：{message}")


class ConfigurationError(HapticKernelError):
    pass


class ReferenceComparisonError(HapticKernelError):
    pass
