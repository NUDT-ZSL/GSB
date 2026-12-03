"""Configuration and validation for the workbench."""

from __future__ import annotations

from dataclasses import dataclass


SUPPORTED_ACTIVATIONS = ("relu", "gelu")
SUPPORTED_LAYOUTS = ("heads_head_dim_sequence", "heads_sequence_head_dim")
SUPPORTED_TIMING_MODES = ("deterministic", "measured")

GELU_FORMULA = (
    "gelu(x) = 0.5 * x * (1 + erf(x / sqrt(2))); "
    "erf is evaluated with Python's standard-library math.erf."
)
RELU_FORMULA = "relu(x) = max(x, 0)"


@dataclass(frozen=True, slots=True)
class WorkbenchConfig:
    """Immutable, validated sample and operator configuration."""

    seed: int = 20261204
    sequence_length: int = 97
    embedding_dim: int = 48
    chunk_size: int = 16
    activation: str = "gelu"
    heads: int = 4
    target_layout: str = "heads_head_dim_sequence"
    saturation_threshold: float = 3.0
    comparison_tolerance: float = 0.0
    timing_mode: str = "deterministic"

    def __post_init__(self) -> None:
        activation = str(self.activation).strip().lower()
        layout = str(self.target_layout).strip().lower()
        timing_mode = str(self.timing_mode).strip().lower()
        object.__setattr__(self, "activation", activation)
        object.__setattr__(self, "target_layout", layout)
        object.__setattr__(self, "timing_mode", timing_mode)

        integer_fields = {
            "seed": self.seed,
            "sequence_length": self.sequence_length,
            "embedding_dim": self.embedding_dim,
            "chunk_size": self.chunk_size,
            "heads": self.heads,
        }
        for name, value in integer_fields.items():
            if isinstance(value, bool) or not isinstance(value, int):
                raise TypeError(f"{name} must be an integer, got {value!r}")

        if self.sequence_length <= 0:
            raise ValueError("sequence_length must be greater than zero")
        if self.embedding_dim <= 0:
            raise ValueError("embedding_dim must be greater than zero")
        if self.chunk_size <= 0:
            raise ValueError("chunk_size must be greater than zero")
        if self.heads <= 0:
            raise ValueError("heads must be greater than zero")
        if self.embedding_dim % self.heads != 0:
            raise ValueError(
                "embedding_dim must be divisible by heads so every head has "
                "the same head dimension"
            )
        if activation not in SUPPORTED_ACTIVATIONS:
            raise ValueError(
                f"activation must be one of {SUPPORTED_ACTIVATIONS}, got {activation!r}"
            )
        if layout not in SUPPORTED_LAYOUTS:
            raise ValueError(
                f"target_layout must be one of {SUPPORTED_LAYOUTS}, got {layout!r}"
            )
        if timing_mode not in SUPPORTED_TIMING_MODES:
            raise ValueError(
                f"timing_mode must be one of {SUPPORTED_TIMING_MODES}, got {timing_mode!r}"
            )
        if not (float(self.saturation_threshold) > 0.0):
            raise ValueError("saturation_threshold must be greater than zero")
        if not (float(self.comparison_tolerance) >= 0.0):
            raise ValueError("comparison_tolerance must be non-negative")

    @property
    def head_dim(self) -> int:
        return self.embedding_dim // self.heads

    @property
    def chunk_count(self) -> int:
        return (self.sequence_length + self.chunk_size - 1) // self.chunk_size

    @property
    def remainder(self) -> int:
        return self.sequence_length % self.chunk_size

    @property
    def has_tail_remainder(self) -> bool:
        return self.remainder != 0

    def to_report_dict(self) -> dict:
        """Return the stable configuration summary embedded in every report."""

        layout_definition = {
            "heads_head_dim_sequence": (
                "[sequence, embedding] -> reshape [sequence, heads, head_dim] "
                "-> transpose [heads, head_dim, sequence]"
            ),
            "heads_sequence_head_dim": (
                "[sequence, embedding] -> reshape [sequence, heads, head_dim] "
                "-> transpose [heads, sequence, head_dim]"
            ),
        }[self.target_layout]

        return {
            "seed": self.seed,
            "sequence_length": self.sequence_length,
            "embedding_dim": self.embedding_dim,
            "chunk_size": self.chunk_size,
            "activation": self.activation,
            "heads": self.heads,
            "head_dim": self.head_dim,
            "target_layout": self.target_layout,
            "layout_definition": layout_definition,
            "saturation_threshold": float(self.saturation_threshold),
            "comparison_tolerance": float(self.comparison_tolerance),
            "timing_mode": self.timing_mode,
            "dtype": "float64",
            "chunk_count_formula": "ceil(sequence_length / chunk_size)",
            "remainder_formula": "sequence_length % chunk_size",
            "gelu_formula": GELU_FORMULA,
            "relu_formula": RELU_FORMULA,
            "deterministic_sample_generator": (
                "numpy.random.Generator(PCG64(seed)).standard_normal("
                "[sequence_length, embedding_dim])"
            ),
        }
