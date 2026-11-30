"""Channel-group scheduling shared by every batch/frame row."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from .errors import ERR_SHAPE_MISMATCH, BusinessError


@dataclass(frozen=True)
class ChunkSchedule:
    """One immutable schedule instance shared by all B*T rows.

    A tail block is padded logically with masked lanes: padded lanes never
    participate in statistics or the epilogue.  If an expected shape, channel
    count, or chunk count is supplied it must match exactly.
    """

    chunk_size: int
    expected_channels: int | None = None
    chunk_count: int | None = None
    expected_shape: tuple[int, int, int] | None = None

    def __post_init__(self) -> None:
        if isinstance(self.chunk_size, bool) or int(self.chunk_size) <= 0:
            raise BusinessError(
                ERR_SHAPE_MISMATCH,
                "chunk_size must be a positive integer",
                {"chunk_size": self.chunk_size},
            )
        object.__setattr__(self, "chunk_size", int(self.chunk_size))

        if self.expected_channels is not None:
            if isinstance(self.expected_channels, bool) or int(self.expected_channels) <= 0:
                raise BusinessError(
                    ERR_SHAPE_MISMATCH,
                    "expected_channels must be a positive integer",
                    {"expected_channels": self.expected_channels},
                )
            object.__setattr__(self, "expected_channels", int(self.expected_channels))

        if self.chunk_count is not None:
            if isinstance(self.chunk_count, bool) or int(self.chunk_count) <= 0:
                raise BusinessError(
                    ERR_SHAPE_MISMATCH,
                    "chunk_count must be a positive integer",
                    {"chunk_count": self.chunk_count},
                )
            object.__setattr__(self, "chunk_count", int(self.chunk_count))

        if self.expected_shape is not None:
            if len(self.expected_shape) != 3 or any(int(v) <= 0 for v in self.expected_shape):
                raise BusinessError(
                    ERR_SHAPE_MISMATCH,
                    "expected_shape must contain three positive dimensions",
                    {"expected_shape": list(self.expected_shape)},
                )
            object.__setattr__(
                self, "expected_shape", tuple(int(v) for v in self.expected_shape)
            )

    @classmethod
    def for_tensor(
        cls,
        shape: tuple[int, int, int],
        chunk_size: int,
        *,
        chunk_count: int | None = None,
    ) -> "ChunkSchedule":
        channels = int(shape[-1])
        return cls(
            chunk_size=chunk_size,
            expected_channels=channels,
            chunk_count=chunk_count,
            expected_shape=shape,
        )

    def validate_channels(self, channels: int) -> int:
        if channels <= 0:
            raise BusinessError(
                ERR_SHAPE_MISMATCH,
                "normalization axis must have at least one channel",
                {"channels": channels},
            )
        if self.expected_channels is not None and channels != self.expected_channels:
            raise BusinessError(
                ERR_SHAPE_MISMATCH,
                "tensor channel dimension does not match the schedule",
                {"expected_channels": self.expected_channels, "actual_channels": channels},
            )
        if self.chunk_size > channels:
            raise BusinessError(
                ERR_SHAPE_MISMATCH,
                "chunk_size cannot exceed the channel dimension",
                {"chunk_size": self.chunk_size, "channels": channels},
            )
        groups = math.ceil(channels / self.chunk_size)
        if self.chunk_count is not None and groups != self.chunk_count:
            raise BusinessError(
                ERR_SHAPE_MISMATCH,
                "declared chunk_count does not cover the channel dimension exactly",
                {
                    "chunk_size": self.chunk_size,
                    "channels": channels,
                    "declared_chunk_count": self.chunk_count,
                    "derived_chunk_count": groups,
                },
            )
        return groups

    def validate_shape(self, shape: tuple[int, int, int], axis: int) -> int:
        if len(shape) != 3:
            raise BusinessError(
                ERR_SHAPE_MISMATCH,
                "tensor must be rank 3 [batch, frames, channels]",
                {"shape": list(shape)},
            )
        if self.expected_shape is not None and tuple(int(v) for v in shape) != self.expected_shape:
            raise BusinessError(
                ERR_SHAPE_MISMATCH,
                "tensor shape does not match the schedule",
                {"expected_shape": list(self.expected_shape), "actual_shape": list(shape)},
            )
        channels = int(shape[axis])
        return self.validate_channels(channels)

    def to_dict(self) -> dict[str, Any]:
        return {
            "chunk_count": self.chunk_count,
            "chunk_size": self.chunk_size,
            "expected_channels": self.expected_channels,
            "expected_shape": list(self.expected_shape) if self.expected_shape else None,
        }
