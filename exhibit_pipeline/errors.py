"""Business errors exposed by the command-line interface."""

from __future__ import annotations

from typing import Any


class PipelineError(Exception):
    """An input or execution failure with a stable machine-readable code."""

    def __init__(
        self,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": False,
            "error": {
                "code": self.code,
                "message": self.message,
                "details": self.details,
            },
        }


ERROR_CODES = {
    "E_INPUT_MISSING": "A required input file or field is missing.",
    "E_CONFIG_INVALID": "The threshold or processing configuration is invalid.",
    "E_ITEM_NOT_FOUND": "The requested item does not exist in the manifest.",
    "E_PATCH_COUNT": "The color-card patch count does not match the declared count.",
    "E_DIMENSION_MISMATCH": "Image dimensions do not match the color-card metadata.",
    "E_CARD_INVALID": "Color-card data is malformed or outside the image.",
    "E_IMAGE_DECODE": "An input image could not be decoded.",
    "E_OUTPUT_EXISTS": "The output directory already exists; pass --force to replace it.",
    "E_PROCESSING": "The image pipeline failed before a complete result was produced.",
}

