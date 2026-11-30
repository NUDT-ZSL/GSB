"""Validated high-level entry point for the chunked attention operator."""

import numpy as np

from .config import DTYPE_MAP
from .flash import chunked_attention
from .validation import validate_inputs


def attention_forward(query, key, value, precision_config, valid_mask=None):
    """Validate inputs, cast to the requested precision and run the chunk path.

    Returns either a structured error dict (with ``ok=False``) or the chunked
    result augmented with the effective configuration.
    """
    validation = validate_inputs(query, key, value, precision_config)
    if not validation["ok"]:
        return validation

    dtype = DTYPE_MAP[validation["dtype_name"]]
    config = precision_config
    if isinstance(config, dict):
        chunk_size = int(config.get("chunk_size", 64))
        causal = bool(config.get("causal", True))
        scale = config.get("scale", None)
    else:
        chunk_size = int(config.chunk_size)
        causal = bool(config.causal)
        scale = config.scale

    query_cast = np.asarray(query, dtype=dtype)
    key_cast = np.asarray(key, dtype=dtype)
    value_cast = np.asarray(value, dtype=dtype)

    result = chunked_attention(
        query_cast,
        key_cast,
        value_cast,
        chunk_size=chunk_size,
        causal=causal,
        valid_mask=valid_mask,
        scale=scale,
    )
    result["ok"] = True
    result["precision"] = validation["dtype_name"]
    result["chunk_size"] = chunk_size
    result["causal"] = causal
    result["scale"] = float(scale) if scale is not None else None
    return result
