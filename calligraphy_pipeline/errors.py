from __future__ import annotations

from typing import Any


class PipelineError(Exception):
    """Expected pipeline error with a stable machine-readable code."""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None):
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message
        self.details = details or {}


class MaskValidationError(PipelineError):
    def __init__(self, message: str, details: dict[str, Any] | None = None):
        super().__init__("E_MASK", message, details)


class TextureQualityError(PipelineError):
    def __init__(self, message: str, details: dict[str, Any] | None = None):
        super().__init__("E_LOWTEXTURE", message, details)


class MonotonicityError(PipelineError):
    def __init__(self, message: str, details: dict[str, Any] | None = None):
        super().__init__("E_MONOTONE", message, details)
