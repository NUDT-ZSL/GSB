"""Block-sparse attention for variable-length molecular graph sequences."""

from .attention import (
    apply_adjacency_attention_mask,
    block_sparse_attention_forward,
    project_sample,
)
from .config import Config, normalize_config
from .errors import ConfigError, E_BAD_CONFIG
from .generator import (
    BlockConfig,
    KeyAtomPair,
    MolecularSample,
    generate_molecular_samples,
)
from .index import SparseIndex, build_sparse_index, compute_block_relevance
from .reference import full_attention_reference
from .runner import run_experiment

__all__ = [
    "BlockConfig",
    "Config",
    "ConfigError",
    "E_BAD_CONFIG",
    "KeyAtomPair",
    "MolecularSample",
    "SparseIndex",
    "block_sparse_attention_forward",
    "build_topk_block_index",
    "build_sparse_index",
    "compute_block_relevance",
    "dense_attention_reference",
    "full_attention_reference",
    "project_sample",
    "apply_adjacency_attention_mask",
    "generate_molecular_sequence",
    "generate_molecular_samples",
    "normalize_config",
    "run_experiment",
    "sparse_attention",
]

# Descriptive aliases for callers that prefer operator-oriented names.
generate_molecular_sequence = generate_molecular_samples
build_topk_block_index = build_sparse_index
sparse_attention = block_sparse_attention_forward
dense_attention_reference = full_attention_reference
