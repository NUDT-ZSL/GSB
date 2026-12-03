"""Configuration parsing and validation.

The task requires a handful of configuration fields.  A small alias table is
included so command-line users can use common spellings without changing the
internal contract.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from numbers import Integral, Real
from typing import Any, Mapping

from .errors import ConfigError


_ALIASES = {
    "graph_count": "num_graphs",
    "n_graphs": "num_graphs",
    "graph_num": "num_graphs",
    "num_samples": "num_graphs",
    "sample_count": "num_graphs",
    "numGraphs": "num_graphs",
    "minimum_nodes": "min_nodes",
    "min_node_count": "min_nodes",
    "min_sequence_length": "min_nodes",
    "min_seq_len": "min_nodes",
    "minNodes": "min_nodes",
    "maximum_nodes": "max_nodes",
    "max_node_count": "max_nodes",
    "max_sequence_length": "max_nodes",
    "max_seq_len": "max_nodes",
    "maxNodes": "max_nodes",
    "hidden_dim": "embedding_dim",
    "d_model": "embedding_dim",
    "embed_dim": "embedding_dim",
    "embedding_size": "embedding_dim",
    "hidden_size": "embedding_dim",
    "embeddingDim": "embedding_dim",
    "seq_block_size": "block_size",
    "blockSize": "block_size",
    "sparsity_ratio": "sparsity",
    "sparsity_level": "sparsity",
    "sparsity_rate": "sparsity",
    "target_sparsity": "sparsity",
    "seed": "random_seed",
    "seed_value": "random_seed",
    "randomSeed": "random_seed",
    "topk": "top_k",
    "top_k_blocks": "top_k",
    "num_top_blocks": "top_k",
    "topK": "top_k",
    "TopK": "top_k",
    "local_blocks": "local_window_blocks",
    "local_window_size": "local_window_blocks",
    "localWindowBlocks": "local_window_blocks",
    "global_blocks": "global_block_offsets",
    "global_block_indices": "global_block_offsets",
    "globalBlockOffsets": "global_block_offsets",
    "score_temperature": "attention_score_scale",
    "attention_temperature": "attention_score_scale",
    "attentionScoreScale": "attention_score_scale",
    "tol": "tolerance",
    "attention_tolerance": "tolerance",
    "key_pairs": "key_atom_pairs",
    "keyPairCount": "key_pair_count",
    "keyAtomPairs": "key_atom_pairs",
    "edge_density": "edge_probability",
    "edgeProbability": "edge_probability",
    "useAdjacencyMask": "use_adjacency_mask",
}


REQUIRED_FIELDS = (
    "num_graphs",
    "min_nodes",
    "max_nodes",
    "embedding_dim",
    "block_size",
    "sparsity",
    "random_seed",
)


@dataclass(frozen=True)
class Config:
    """Validated configuration for one attention run."""

    num_graphs: int
    min_nodes: int
    max_nodes: int
    embedding_dim: int
    block_size: int
    sparsity: float
    random_seed: int
    top_k: int | None = None
    local_window_blocks: int = 1
    global_block_offsets: tuple[int, ...] = (0,)
    attention_score_scale: float = 1.0
    edge_probability: float = 0.2
    block_signal: float = 5.0
    noise_scale: float = 0.05
    key_pair_count: int = 6
    key_atom_pairs: tuple[tuple[int, int, int], ...] | None = None
    tolerance: float = 1e-3
    use_adjacency_mask: bool = False
    layer_name: str = "layer_0"

    def with_overrides(self, **changes: Any) -> "Config":
        return replace(self, **changes)

    def summary(self) -> dict[str, Any]:
        """JSON-friendly subset used in reports."""

        return {
            "num_graphs": self.num_graphs,
            "min_nodes": self.min_nodes,
            "max_nodes": self.max_nodes,
            "embedding_dim": self.embedding_dim,
            "block_size": self.block_size,
            "sparsity": self.sparsity,
            "random_seed": self.random_seed,
            "top_k": self.top_k,
            "local_window_blocks": self.local_window_blocks,
            "global_block_offsets": list(self.global_block_offsets),
            "attention_score_scale": self.attention_score_scale,
            "edge_probability": self.edge_probability,
            "block_signal": self.block_signal,
            "noise_scale": self.noise_scale,
            "key_pair_count": self.key_pair_count,
            "tolerance": self.tolerance,
            "use_adjacency_mask": self.use_adjacency_mask,
        }


def _as_int(
    value: Any,
    field: str,
    *,
    minimum: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, Integral):
        raise ConfigError(field, f"{field} must be an integer")
    result = int(value)
    if minimum is not None and result < minimum:
        comparator = "positive" if minimum == 1 else f">= {minimum}"
        raise ConfigError(field, f"{field} must be {comparator}")
    return result


def _as_float(
    value: Any,
    field: str,
    *,
    minimum: float | None = None,
    maximum: float | None = None,
    inclusive_minimum: bool = True,
    inclusive_maximum: bool = True,
) -> float:
    if isinstance(value, bool) or not isinstance(value, Real):
        raise ConfigError(field, f"{field} must be a number")
    result = float(value)
    if not np_isfinite(result):
        raise ConfigError(field, f"{field} must be finite")
    if minimum is not None:
        bad = result < minimum if inclusive_minimum else result <= minimum
        if bad:
            relation = ">=" if inclusive_minimum else ">"
            raise ConfigError(field, f"{field} must be {relation} {minimum}")
    if maximum is not None:
        bad = result > maximum if inclusive_maximum else result >= maximum
        if bad:
            relation = "<=" if inclusive_maximum else "<"
            raise ConfigError(field, f"{field} must be {relation} {maximum}")
    return result


def np_isfinite(value: float) -> bool:
    # Kept local to avoid importing NumPy while merely validating a config.
    return value == value and value not in (float("inf"), float("-inf"))


def _as_bool(value: Any, field: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, Integral) and int(value) in (0, 1):
        return bool(int(value))
    raise ConfigError(field, f"{field} must be a boolean")


def _canonicalize(raw: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise ConfigError("config", "configuration must be a JSON object")
    result: dict[str, Any] = {}
    for key, value in raw.items():
        canonical = _ALIASES.get(key, key)
        # The alias wins only if the canonical field was not explicitly given.
        if canonical not in result or key == canonical:
            result[canonical] = value
    return result


def normalize_config(raw: Mapping[str, Any]) -> Config:
    """Validate a mapping and return a :class:`Config`.

    Validation happens before sequence generation or attention computation.
    The two cross-field checks required by the task are:

    * ``embedding_dim % block_size == 0``
    * ``top_k`` must not exceed the number of key blocks (checked again after
      the fixed-seed graph lengths are known).
    """

    data = _canonicalize(raw)
    for field in REQUIRED_FIELDS:
        if field not in data:
            raise ConfigError(field, f"missing required field: {field}")

    num_graphs = _as_int(data["num_graphs"], "num_graphs", minimum=1)
    min_nodes = _as_int(data["min_nodes"], "min_nodes", minimum=1)
    max_nodes = _as_int(data["max_nodes"], "max_nodes", minimum=1)
    embedding_dim = _as_int(data["embedding_dim"], "embedding_dim", minimum=1)
    block_size = _as_int(data["block_size"], "block_size", minimum=1)
    sparsity = _as_float(data["sparsity"], "sparsity", minimum=0.0, maximum=1.0)
    random_seed = _as_int(data["random_seed"], "random_seed", minimum=0)

    if min_nodes > max_nodes:
        raise ConfigError(
            "min_nodes",
            "min_nodes must not be greater than max_nodes",
            min_nodes=min_nodes,
            max_nodes=max_nodes,
        )
    if embedding_dim % block_size != 0:
        raise ConfigError(
            "embedding_dim",
            "embedding_dim must be divisible by block_size",
            embedding_dim=embedding_dim,
            block_size=block_size,
        )

    top_k: int | None = None
    if data.get("top_k") is not None:
        top_k = _as_int(data["top_k"], "top_k", minimum=1)

    local_window_blocks = _as_int(
        data.get("local_window_blocks", 1), "local_window_blocks", minimum=0
    )

    raw_global_offsets = data.get("global_block_offsets", (0,))
    if isinstance(raw_global_offsets, (str, bytes)) or not isinstance(
        raw_global_offsets, (list, tuple)
    ):
        raise ConfigError(
            "global_block_offsets", "global_block_offsets must be a list of integers"
        )
    global_block_offsets = tuple(
        _as_int(value, "global_block_offsets", minimum=0)
        for value in raw_global_offsets
    )
    if not global_block_offsets:
        raise ConfigError(
            "global_block_offsets", "global_block_offsets must contain at least one offset"
        )

    attention_score_scale = _as_float(
        data.get("attention_score_scale", 1.0),
        "attention_score_scale",
        minimum=0.0,
        inclusive_minimum=False,
    )
    edge_probability = _as_float(
        data.get("edge_probability", 0.2),
        "edge_probability",
        minimum=0.0,
        maximum=1.0,
    )
    block_signal = _as_float(
        data.get("block_signal", 5.0), "block_signal", minimum=0.0
    )
    noise_scale = _as_float(
        data.get("noise_scale", 0.05), "noise_scale", minimum=0.0
    )
    key_pair_count = _as_int(
        data.get("key_pair_count", 6), "key_pair_count", minimum=0
    )
    tolerance = _as_float(
        data.get("tolerance", 1e-3),
        "tolerance",
        minimum=0.0,
        inclusive_minimum=False,
    )
    use_adjacency_mask = _as_bool(
        data.get("use_adjacency_mask", False), "use_adjacency_mask"
    )
    layer_name = data.get("layer_name", "layer_0")
    if not isinstance(layer_name, str) or not layer_name:
        raise ConfigError("layer_name", "layer_name must be a non-empty string")

    key_atom_pairs = _parse_key_atom_pairs(data.get("key_atom_pairs"))

    return Config(
        num_graphs=num_graphs,
        min_nodes=min_nodes,
        max_nodes=max_nodes,
        embedding_dim=embedding_dim,
        block_size=block_size,
        sparsity=sparsity,
        random_seed=random_seed,
        top_k=top_k,
        local_window_blocks=local_window_blocks,
        global_block_offsets=global_block_offsets,
        attention_score_scale=attention_score_scale,
        edge_probability=edge_probability,
        block_signal=block_signal,
        noise_scale=noise_scale,
        key_pair_count=key_pair_count,
        key_atom_pairs=key_atom_pairs,
        tolerance=tolerance,
        use_adjacency_mask=use_adjacency_mask,
        layer_name=layer_name,
    )


def _parse_key_atom_pairs(value: Any) -> tuple[tuple[int, int, int], ...] | None:
    if value is None:
        return None
    if not isinstance(value, (list, tuple)):
        raise ConfigError("key_atom_pairs", "key_atom_pairs must be a list")
    parsed: list[tuple[int, int, int]] = []
    for index, item in enumerate(value):
        if isinstance(item, Mapping):
            graph = item.get("graph", item.get("graph_index"))
            query = item.get("query", item.get("query_node", item.get("q")))
            key = item.get("key", item.get("key_node", item.get("k")))
            triple = (graph, query, key)
        elif isinstance(item, (list, tuple)) and len(item) == 3:
            triple = tuple(item)
        else:
            raise ConfigError(
                "key_atom_pairs",
                "each key atom pair must be [graph_index, query_node, key_node] or an object",
                pair_index=index,
            )
        parsed.append(
            (
                _as_int(triple[0], "key_atom_pairs", minimum=0),
                _as_int(triple[1], "key_atom_pairs", minimum=0),
                _as_int(triple[2], "key_atom_pairs", minimum=0),
            )
        )
    return tuple(parsed)
