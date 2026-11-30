"""Runtime/precision configuration for the attention operator."""

from dataclasses import dataclass

import numpy as np

DTYPE_MAP = {
    "float64": np.float64,
    "float32": np.float32,
}


@dataclass(frozen=True)
class AttentionConfig:
    """Configuration consumed by the chunked attention path.

    dtype_name selects the compute precision. The naive reference is always
    float64; when dtype_name is float32 the comparison therefore reflects the
    expected float32 quantization error.
    """

    dtype_name: str = "float64"
    chunk_size: int = 64
    causal: bool = True
    scale: float | None = None

    @property
    def dtype(self):
        return DTYPE_MAP[self.dtype_name]
