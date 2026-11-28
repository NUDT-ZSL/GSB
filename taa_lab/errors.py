"""Business errors with stable codes and pixel-level locations."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


ERROR_CODES = {
    "E_MISSING_FRAME": "A required frame or frame file is missing.",
    "E_DEPTH_ZERO": "The depth buffer is entirely zero.",
    "E_DEPTH_INVALID": "The depth buffer contains NaN, Inf, or non-positive values.",
    "E_MOTION_OUT_OF_RANGE": "A supplied motion vector is non-finite or exceeds the allowed image range.",
    "E_HISTORY_SIZE": "The history color resolution does not match the current frame.",
    "E_BUFFER_SIZE": "A frame buffer has an inconsistent shape.",
    "E_METADATA": "Scene metadata is missing or inconsistent.",
    "E_CONFIG": "The scene configuration is invalid.",
}


@dataclass
class TaaError(Exception):
    """An expected, user-actionable processing failure."""

    code: str
    message: str
    frame: int | None = None
    path: str | None = None
    row: int | None = None
    col: int | None = None
    details: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.code not in ERROR_CODES:
            raise ValueError(f"unknown business error code: {self.code}")
        super().__init__(self.message)

    def to_dict(self) -> dict[str, Any]:
        record: dict[str, Any] = {
            "code": self.code,
            "message": self.message,
            "description": ERROR_CODES[self.code],
        }
        if self.frame is not None:
            record["frame"] = self.frame
        if self.path is not None:
            record["path"] = self.path
        if self.row is not None:
            record["row"] = self.row
        if self.col is not None:
            record["col"] = self.col
        if self.details:
            record["details"] = self.details
        return record


def first_bad_pixel(mask: Any) -> tuple[int, int] | tuple[None, None]:
    """Return the first (row, col) of a 2-D boolean mask."""

    indices = mask.nonzero()
    if len(indices[0]) == 0:
        return None, None
    return int(indices[0][0]), int(indices[1][0])

