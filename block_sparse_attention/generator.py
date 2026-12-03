"""Fixed-seed molecular graph-sequence generator.

Each graph is padded only to its next block boundary and then concatenated.
Therefore every physical block has at least one valid node, while the final
block of a graph may have fewer than ``block_size`` valid nodes.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
from typing import Any

import numpy as np

from .errors import ConfigError


def _array_digest(array: np.ndarray) -> str:
    contiguous = np.ascontiguousarray(array)
    digest = hashlib.sha256()
    digest.update(contiguous.dtype.str.encode("ascii"))
    digest.update(repr(contiguous.shape).encode("ascii"))
    digest.update(contiguous.tobytes(order="C"))
    return digest.hexdigest()


@dataclass(frozen=True)
class BlockConfig:
    """Physical block partition for the concatenated graph sequence."""

    block_size: int
    num_blocks: int
    num_nodes: int
    block_start: np.ndarray
    block_valid_length: np.ndarray
    block_graph_ids: np.ndarray
    node_graph_ids: np.ndarray
    node_valid_mask: np.ndarray
    node_to_block: np.ndarray
    graph_node_offsets: np.ndarray
    graph_node_counts: np.ndarray
    graph_block_offsets: np.ndarray
    graph_block_counts: np.ndarray

    @property
    def num_query_blocks(self) -> int:
        return self.num_blocks

    @property
    def num_key_blocks(self) -> int:
        return self.num_blocks

    @property
    def tail_block_indices(self) -> list[int]:
        return [
            int(block)
            for block, length in enumerate(self.block_valid_length)
            if int(length) < self.block_size
        ]

    def block_slice(self, block_index: int) -> slice:
        start = int(self.block_start[block_index])
        return slice(start, start + self.block_size)

    def summary(self) -> dict[str, Any]:
        return {
            "block_size": self.block_size,
            "num_nodes": self.num_nodes,
            "num_blocks": self.num_blocks,
            "num_query_blocks": self.num_query_blocks,
            "num_key_blocks": self.num_key_blocks,
            "tail_block_indices": self.tail_block_indices,
            "graph_node_counts": self.graph_node_counts.tolist(),
            "graph_block_counts": self.graph_block_counts.tolist(),
            "graph_node_offsets": self.graph_node_offsets.tolist(),
            "graph_block_offsets": self.graph_block_offsets.tolist(),
        }

    def hashes(self) -> dict[str, str]:
        return {
            "block_start_sha256": _array_digest(self.block_start),
            "block_valid_length_sha256": _array_digest(self.block_valid_length),
            "block_graph_ids_sha256": _array_digest(self.block_graph_ids),
            "node_graph_ids_sha256": _array_digest(self.node_graph_ids),
            "node_valid_mask_sha256": _array_digest(self.node_valid_mask),
            "node_to_block_sha256": _array_digest(self.node_to_block),
        }


@dataclass(frozen=True)
class KeyAtomPair:
    """An annotated atom pair, represented with global node indices."""

    graph_index: int
    query_local: int
    key_local: int
    query_node: int
    key_node: int

    def as_dict(self) -> dict[str, int]:
        return {
            "graph_index": self.graph_index,
            "query_local": self.query_local,
            "key_local": self.key_local,
            "query_node": self.query_node,
            "key_node": self.key_node,
        }


@dataclass(frozen=True)
class MolecularSample:
    """A deterministic, padded, concatenated molecular graph sequence."""

    node_embeddings: np.ndarray
    adjacency: np.ndarray
    block_config: BlockConfig
    key_atom_pairs: tuple[KeyAtomPair, ...]
    embedding_dim: int
    block_size: int
    sparsity: float
    random_seed: int

    @property
    def node_valid_mask(self) -> np.ndarray:
        return self.block_config.node_valid_mask

    @property
    def graph_ids(self) -> np.ndarray:
        return self.block_config.node_graph_ids

    def summary(self) -> dict[str, Any]:
        return {
            "embedding_dim": self.embedding_dim,
            "block_size": self.block_size,
            "sparsity": self.sparsity,
            "random_seed": self.random_seed,
            "num_graphs": int(self.block_config.graph_node_counts.size),
            "num_nodes_with_padding": int(self.node_embeddings.shape[0]),
            "num_valid_nodes": int(self.node_valid_mask.sum()),
            "block_config": self.block_config.summary(),
            "hashes": self.hashes(),
        }

    def hashes(self) -> dict[str, str]:
        result = {
            "node_embeddings_sha256": _array_digest(self.node_embeddings),
            "adjacency_sha256": _array_digest(self.adjacency),
            "key_atom_pairs_sha256": _array_digest(
                np.asarray(
                    [
                        [
                            pair.graph_index,
                            pair.query_local,
                            pair.key_local,
                            pair.query_node,
                            pair.key_node,
                        ]
                        for pair in self.key_atom_pairs
                    ],
                    dtype=np.int64,
                )
            ),
        }
        result.update(self.block_config.hashes())
        return result


def _validate_generator_arguments(
    num_graphs: int,
    min_nodes: int,
    max_nodes: int,
    embedding_dim: int,
    block_size: int,
    sparsity: float,
    random_seed: int,
) -> None:
    def positive_int(value: Any, field: str) -> None:
        if isinstance(value, bool) or not isinstance(value, (int, np.integer)):
            raise ConfigError(field, f"{field} must be a positive integer")
        if int(value) <= 0:
            raise ConfigError(field, f"{field} must be a positive integer")

    positive_int(num_graphs, "num_graphs")
    positive_int(min_nodes, "min_nodes")
    positive_int(max_nodes, "max_nodes")
    positive_int(embedding_dim, "embedding_dim")
    positive_int(block_size, "block_size")

    if int(min_nodes) > int(max_nodes):
        raise ConfigError(
            "min_nodes",
            "min_nodes must not be greater than max_nodes",
            min_nodes=int(min_nodes),
            max_nodes=int(max_nodes),
        )
    if int(embedding_dim) % int(block_size) != 0:
        raise ConfigError(
            "embedding_dim",
            "embedding_dim must be divisible by block_size",
            embedding_dim=int(embedding_dim),
            block_size=int(block_size),
        )
    if isinstance(sparsity, bool) or not isinstance(sparsity, (int, float, np.floating)):
        raise ConfigError("sparsity", "sparsity must be a number in [0, 1]")
    if not np.isfinite(float(sparsity)) or not (0.0 <= float(sparsity) <= 1.0):
        raise ConfigError("sparsity", "sparsity must be in [0, 1]")
    if isinstance(random_seed, bool) or not isinstance(random_seed, (int, np.integer)):
        raise ConfigError("random_seed", "random_seed must be a non-negative integer")
    if int(random_seed) < 0:
        raise ConfigError("random_seed", "random_seed must be a non-negative integer")


def _build_key_atom_pairs(
    adjacency: np.ndarray,
    graph_node_offsets: np.ndarray,
    graph_node_counts: np.ndarray,
    key_pair_count: int,
) -> tuple[KeyAtomPair, ...]:
    if key_pair_count <= 0:
        return tuple()

    candidates: list[tuple[int, int, int]] = []
    for graph_index, (offset, count) in enumerate(
        zip(graph_node_offsets.tolist(), graph_node_counts.tolist())
    ):
        offset = int(offset)
        count = int(count)
        local = adjacency[offset : offset + count, offset : offset + count]
        directed_edges = [
            (int(u), int(v))
            for u, v in zip(*np.where(np.triu(local, k=1)))
        ]
        directed_edges.extend((v, u) for u, v in list(directed_edges))
        directed_edges.sort()
        candidates.extend((graph_index, u, v) for u, v in directed_edges)

    if not candidates:
        # A one-node graph has no bond.  The self pair is still a useful
        # deterministic annotation and is safe for row-wise diagnostics.
        for graph_index, (offset, count) in enumerate(
            zip(graph_node_offsets.tolist(), graph_node_counts.tolist())
        ):
            for node in range(int(count)):
                candidates.append((graph_index, node, node))

    unique_candidates: list[tuple[int, int, int]] = []
    seen: set[tuple[int, int, int]] = set()
    for candidate in candidates:
        if candidate not in seen:
            seen.add(candidate)
            unique_candidates.append(candidate)

    if key_pair_count <= len(unique_candidates):
        positions = np.linspace(
            0, len(unique_candidates) - 1, num=key_pair_count, dtype=np.int64
        )
        selected = [
            unique_candidates[int(position)]
            for position in np.unique(positions)
        ]
    else:
        selected = unique_candidates
        for graph_index, (offset, count) in enumerate(
            zip(graph_node_offsets.tolist(), graph_node_counts.tolist())
        ):
            for query_local in range(int(count)):
                for key_local in range(int(count)):
                    if query_local == key_local:
                        continue
                    candidate = (graph_index, query_local, key_local)
                    if candidate not in seen:
                        seen.add(candidate)
                        selected.append(candidate)
                        if len(selected) >= key_pair_count:
                            break
                if len(selected) >= key_pair_count:
                    break
            if len(selected) >= key_pair_count:
                break

    pairs: list[KeyAtomPair] = []
    for graph_index, query_local, key_local in selected[:key_pair_count]:
        offset = int(graph_node_offsets[graph_index])
        pairs.append(
            KeyAtomPair(
                graph_index=int(graph_index),
                query_local=int(query_local),
                key_local=int(key_local),
                query_node=offset + int(query_local),
                key_node=offset + int(key_local),
            )
        )
    return tuple(pairs)


def generate_molecular_samples(
    num_graphs: int,
    min_nodes: int,
    max_nodes: int,
    embedding_dim: int,
    block_size: int,
    sparsity: float,
    random_seed: int,
    *,
    edge_probability: float = 0.2,
    block_signal: float = 5.0,
    noise_scale: float = 0.05,
    key_pair_count: int = 6,
) -> MolecularSample:
    """Generate a fixed-seed molecular graph sequence.

    The public positional arguments intentionally follow the task statement:
    graph count, min nodes, max nodes, embedding dimension, block size,
    sparsity, and random seed.  ``sparsity`` is retained as sample metadata and
    does not consume random numbers, so changing only sparsity reproduces the
    exact same embeddings, adjacency, and block layout.
    """

    _validate_generator_arguments(
        num_graphs,
        min_nodes,
        max_nodes,
        embedding_dim,
        block_size,
        sparsity,
        random_seed,
    )
    if not (0.0 <= float(edge_probability) <= 1.0):
        raise ConfigError("edge_probability", "edge_probability must be in [0, 1]")
    if not np.isfinite(float(block_signal)) or float(block_signal) < 0.0:
        raise ConfigError("block_signal", "block_signal must be non-negative")
    if not np.isfinite(float(noise_scale)) or float(noise_scale) < 0.0:
        raise ConfigError("noise_scale", "noise_scale must be non-negative")
    if isinstance(key_pair_count, bool) or not isinstance(
        key_pair_count, (int, np.integer)
    ):
        raise ConfigError("key_pair_count", "key_pair_count must be non-negative")
    if int(key_pair_count) < 0:
        raise ConfigError("key_pair_count", "key_pair_count must be non-negative")

    num_graphs = int(num_graphs)
    min_nodes = int(min_nodes)
    max_nodes = int(max_nodes)
    embedding_dim = int(embedding_dim)
    block_size = int(block_size)
    random_seed = int(random_seed)

    rng = np.random.Generator(np.random.PCG64(random_seed))
    graph_node_counts = rng.integers(
        low=min_nodes, high=max_nodes + 1, size=num_graphs, dtype=np.int64
    )
    graph_block_counts = np.asarray(
        [(int(count) + block_size - 1) // block_size for count in graph_node_counts],
        dtype=np.int64,
    )
    padded_node_counts = graph_block_counts * block_size
    graph_node_offsets = np.concatenate(
        (np.asarray([0], dtype=np.int64), np.cumsum(padded_node_counts)[:-1])
    )
    graph_block_offsets = np.concatenate(
        (np.asarray([0], dtype=np.int64), np.cumsum(graph_block_counts)[:-1])
    )

    num_nodes = int(padded_node_counts.sum())
    num_blocks = int(graph_block_counts.sum())
    node_embeddings = np.zeros((num_nodes, embedding_dim), dtype=np.float64)
    adjacency = np.zeros((num_nodes, num_nodes), dtype=np.bool_)
    node_graph_ids = np.full((num_nodes,), -1, dtype=np.int64)
    node_valid_mask = np.zeros((num_nodes,), dtype=np.bool_)
    node_to_block = np.full((num_nodes,), -1, dtype=np.int64)

    for graph_index in range(num_graphs):
        node_count = int(graph_node_counts[graph_index])
        block_count = int(graph_block_counts[graph_index])
        node_offset = int(graph_node_offsets[graph_index])
        block_offset = int(graph_block_offsets[graph_index])

        centers = rng.normal(size=(block_count, embedding_dim))
        if block_count <= embedding_dim:
            # When a graph has no more blocks than embedding dimensions,
            # make its block centers mutually orthogonal.  This keeps
            # same-block interactions dominant even for small dimensions.
            orthogonal, _ = np.linalg.qr(centers.T, mode="reduced")
            centers = orthogonal.T * np.sqrt(float(embedding_dim))
        else:
            norm = np.linalg.norm(centers, axis=1, keepdims=True)
            norm = np.where(norm > 0.0, norm, 1.0)
            centers = centers / norm * np.sqrt(float(embedding_dim))
        noise = rng.normal(size=(node_count, embedding_dim))

        for local_node in range(node_count):
            local_block = local_node // block_size
            embedding = (
                float(block_signal) * centers[local_block]
                + float(noise_scale) * noise[local_node]
            )
            global_node = node_offset + local_node
            node_embeddings[global_node] = embedding

        local_adjacency = np.zeros((node_count, node_count), dtype=np.bool_)
        if node_count > 1:
            # A chain guarantees that every generated graph is connected.
            local_adjacency[np.arange(node_count - 1), np.arange(1, node_count)] = True
            local_adjacency[np.arange(1, node_count), np.arange(node_count - 1)] = True

            random_values = rng.random((node_count, node_count))
            upper = np.triu(random_values < float(edge_probability), k=1)
            local_adjacency |= upper | upper.T

        adjacency[node_offset : node_offset + node_count, node_offset : node_offset + node_count] = (
            local_adjacency
        )
        for local_node in range(node_count):
            global_node = node_offset + local_node
            local_block = local_node // block_size
            node_graph_ids[global_node] = graph_index
            node_valid_mask[global_node] = True
            node_to_block[global_node] = block_offset + local_block

    block_start = np.zeros((num_blocks,), dtype=np.int64)
    block_valid_length = np.zeros((num_blocks,), dtype=np.int64)
    block_graph_ids = np.zeros((num_blocks,), dtype=np.int64)
    for graph_index in range(num_graphs):
        node_count = int(graph_node_counts[graph_index])
        block_count = int(graph_block_counts[graph_index])
        node_offset = int(graph_node_offsets[graph_index])
        block_offset = int(graph_block_offsets[graph_index])
        for local_block in range(block_count):
            global_block = block_offset + local_block
            block_start[global_block] = node_offset + local_block * block_size
            block_valid_length[global_block] = min(
                block_size, node_count - local_block * block_size
            )
            block_graph_ids[global_block] = graph_index

    block_config = BlockConfig(
        block_size=block_size,
        num_blocks=num_blocks,
        num_nodes=num_nodes,
        block_start=block_start,
        block_valid_length=block_valid_length,
        block_graph_ids=block_graph_ids,
        node_graph_ids=node_graph_ids,
        node_valid_mask=node_valid_mask,
        node_to_block=node_to_block,
        graph_node_offsets=graph_node_offsets,
        graph_node_counts=graph_node_counts,
        graph_block_offsets=graph_block_offsets,
        graph_block_counts=graph_block_counts,
    )
    key_atom_pairs = _build_key_atom_pairs(
        adjacency,
        graph_node_offsets,
        graph_node_counts,
        int(key_pair_count),
    )

    return MolecularSample(
        node_embeddings=node_embeddings,
        adjacency=adjacency,
        block_config=block_config,
        key_atom_pairs=key_atom_pairs,
        embedding_dim=embedding_dim,
        block_size=block_size,
        sparsity=float(sparsity),
        random_seed=random_seed,
    )
