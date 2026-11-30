"""Dense attention forward operator library.

Public API:
    AttentionConfig       precision/runtime configuration
    attention_forward     validated entry point (chunked online softmax)
    naive_attention       independent float64 full-materialization reference
    generate_sequence     fixed-seed local synthetic input generator
    validate_inputs       shape/dtype validation returning business error JSON
    run_chunk_sweep       candidate chunk-size benchmark and comparison
"""

from .config import AttentionConfig, DTYPE_MAP
from .errors import ERROR_CODES, make_error
from .generator import generate_sequence
from .naive import naive_attention
from .pipeline import attention_forward
from .validation import validate_inputs
from .metrics import run_chunk_sweep

__all__ = [
    "AttentionConfig",
    "DTYPE_MAP",
    "ERROR_CODES",
    "make_error",
    "generate_sequence",
    "naive_attention",
    "attention_forward",
    "validate_inputs",
    "run_chunk_sweep",
]
