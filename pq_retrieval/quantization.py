"""Segmented product quantization with deterministic NumPy K-Means."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .config import Config
from .errors import DimensionSegmentError


def validate_dimension_segments(dimension: int, segments: int) -> int:
    dimension = int(dimension)
    segments = int(segments)
    if segments <= 0:
        raise DimensionSegmentError(dimension, segments)
    if dimension % segments != 0:
        raise DimensionSegmentError(dimension, segments)
    return dimension // segments


def split_into_segments(features: np.ndarray, segments: int) -> np.ndarray:
    """Split consecutive dimensions into ``segments`` blocks."""
    if features.ndim != 2:
        raise ValueError("features must have shape (n_vectors, dimension)")
    width = validate_dimension_segments(features.shape[1], segments)
    return np.ascontiguousarray(features.reshape(features.shape[0], segments, width))


def squared_distance_matrix(vectors: np.ndarray, centroids: np.ndarray) -> np.ndarray:
    """Squared Euclidean distances between ``(n, w)`` vectors and ``(k, w)``."""
    vectors = np.asarray(vectors, dtype=np.float64)
    centroids = np.asarray(centroids, dtype=np.float64)
    if vectors.ndim != 2 or centroids.ndim != 2 or vectors.shape[1] != centroids.shape[1]:
        raise ValueError("vector and centroid dimensions must match")
    # Broadcasting is explicit and keeps the implementation NumPy-only.
    delta = vectors[:, None, :] - centroids[None, :, :]
    return np.sum(delta * delta, axis=2)


@dataclass(slots=True)
class SegmentCodebook:
    segment_index: int
    dimension_start: int
    dimension_end: int
    width: int
    codebook: np.ndarray
    iterations: int
    converged: bool
    init_code_indices: np.ndarray

    def to_dict(self) -> dict[str, Any]:
        return {
            "segment_index": self.segment_index,
            "dimension_start": self.dimension_start,
            "dimension_end": self.dimension_end,
            "width": self.width,
            "codebook_size": int(self.codebook.shape[0]),
            "iterations": self.iterations,
            "converged": bool(self.converged),
            "init_code_indices": self.init_code_indices.tolist(),
            "codewords": self.codebook.tolist(),
        }


@dataclass(slots=True)
class QuantizationResult:
    config: Config
    codebooks: np.ndarray
    codes: np.ndarray
    reconstructed: np.ndarray
    segment_errors_sq: np.ndarray
    reconstruction_errors_sq: np.ndarray
    segment_codebooks: list[SegmentCodebook]

    @property
    def segments(self) -> int:
        return int(self.codebooks.shape[0])

    @property
    def codebook_size(self) -> int:
        return int(self.codebooks.shape[1])

    @property
    def segment_width(self) -> int:
        return int(self.codebooks.shape[2])

    @property
    def reconstruction_errors_l2(self) -> np.ndarray:
        return np.sqrt(np.maximum(self.reconstruction_errors_sq, 0.0))

    def vector_code_rows(self, library_ids: list[str]) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for vector_index, vector_id in enumerate(library_ids):
            row: dict[str, Any] = {
                "item_index": vector_index,
                "item_id": vector_id,
                "reconstruction_error_sq": float(self.reconstruction_errors_sq[vector_index]),
                "reconstruction_error_l2": float(self.reconstruction_errors_l2[vector_index]),
            }
            for segment_index in range(self.segments):
                row[f"code_m{segment_index:02d}"] = int(self.codes[vector_index, segment_index])
                row[f"segment_error_sq_m{segment_index:02d}"] = float(
                    self.segment_errors_sq[vector_index, segment_index]
                )
            rows.append(row)
        return rows

    def codebook_rows(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for segment in self.segment_codebooks:
            for code_index, codeword in enumerate(segment.codebook):
                row: dict[str, Any] = {
                    "segment_index": segment.segment_index,
                    "code_index": code_index,
                    "dimension_start": segment.dimension_start,
                    "dimension_end": segment.dimension_end,
                    "iterations": segment.iterations,
                    "converged": segment.converged,
                }
                for dimension_offset, value in enumerate(codeword):
                    row[f"dim_{segment.dimension_start + dimension_offset:03d}"] = float(value)
                rows.append(row)
        return rows


@dataclass(slots=True)
class QueryQuantization:
    codes: np.ndarray
    distance_tables_sq: np.ndarray
    reconstructed: np.ndarray
    segment_errors_sq: np.ndarray


def train_segment_codebook(
    segment_block: np.ndarray,
    segment_index: int,
    segments: int,
    codebook_size: int,
    seed: int,
    max_iterations: int,
    tolerance: float,
) -> SegmentCodebook:
    n_samples, width = segment_block.shape
    if codebook_size > n_samples:
        raise ValueError("codebook_size cannot exceed the number of segment samples")

    rng = np.random.default_rng(int(seed) + 1009 * int(segment_index) + 17)
    init_indices = rng.choice(n_samples, size=codebook_size, replace=False)
    centroids = np.asarray(segment_block[init_indices], dtype=np.float64).copy()
    converged = False
    iterations = 0
    labels = np.zeros(n_samples, dtype=np.int64)

    for iteration in range(1, int(max_iterations) + 1):
        iterations = iteration
        distances = squared_distance_matrix(segment_block, centroids)
        labels = np.argmin(distances, axis=1).astype(np.int64)
        new_centroids = np.empty_like(centroids)

        for code_index in range(codebook_size):
            mask = labels == code_index
            if np.any(mask):
                new_centroids[code_index] = np.mean(segment_block[mask], axis=0)
            else:
                farthest_sample = int(np.argmax(np.min(distances, axis=1)))
                new_centroids[code_index] = segment_block[farthest_sample]

        shift = float(np.max(np.abs(new_centroids - centroids)))
        centroids = new_centroids
        if shift <= float(tolerance):
            converged = True
            break

    final_distances = squared_distance_matrix(segment_block, centroids)
    labels = np.argmin(final_distances, axis=1).astype(np.int64)
    # Force one final assignment so reported codes and errors match centroids.
    _ = labels

    return SegmentCodebook(
        segment_index=segment_index,
        dimension_start=segment_index * width,
        dimension_end=(segment_index + 1) * width,
        width=width,
        codebook=centroids,
        iterations=iterations,
        converged=converged,
        init_code_indices=init_indices.astype(np.int64),
    )


def quantize_library(features: np.ndarray, config: Config) -> QuantizationResult:
    config.validate()
    blocks = split_into_segments(features, config.segments)
    n_vectors, segments, width = blocks.shape
    codebooks = np.empty((segments, config.codebook_size, width), dtype=np.float64)
    segment_codebooks: list[SegmentCodebook] = []

    for segment_index in range(segments):
        segment_codebook = train_segment_codebook(
            segment_block=blocks[:, segment_index, :],
            segment_index=segment_index,
            segments=segments,
            codebook_size=config.codebook_size,
            seed=config.codebook_seed,
            max_iterations=config.kmeans_max_iterations,
            tolerance=config.kmeans_tolerance,
        )
        codebooks[segment_index] = segment_codebook.codebook
        segment_codebooks.append(segment_codebook)

    codes = np.empty((n_vectors, segments), dtype=np.int64)
    segment_errors_sq = np.empty((n_vectors, segments), dtype=np.float64)
    for segment_index in range(segments):
        distances = squared_distance_matrix(blocks[:, segment_index, :], codebooks[segment_index])
        segment_codes = np.argmin(distances, axis=1).astype(np.int64)
        codes[:, segment_index] = segment_codes
        segment_errors_sq[:, segment_index] = distances[np.arange(n_vectors), segment_codes]

    reconstructed_blocks = codebooks[np.arange(segments)[None, :], codes, :]
    reconstructed = np.ascontiguousarray(reconstructed_blocks.reshape(n_vectors, segments * width))
    reconstruction_errors_sq = np.sum(segment_errors_sq, axis=1)

    return QuantizationResult(
        config=config,
        codebooks=codebooks,
        codes=codes,
        reconstructed=reconstructed,
        segment_errors_sq=segment_errors_sq,
        reconstruction_errors_sq=reconstruction_errors_sq,
        segment_codebooks=segment_codebooks,
    )


def encode_queries(query_features: np.ndarray, quantization: QuantizationResult) -> QueryQuantization:
    config = quantization.config
    blocks = split_into_segments(query_features, config.segments)
    n_queries, segments, _ = blocks.shape
    codebook_size = quantization.codebook_size
    distance_tables_sq = np.empty((n_queries, segments, codebook_size), dtype=np.float64)
    codes = np.empty((n_queries, segments), dtype=np.int64)
    segment_errors_sq = np.empty((n_queries, segments), dtype=np.float64)

    for segment_index in range(segments):
        distances = squared_distance_matrix(
            blocks[:, segment_index, :], quantization.codebooks[segment_index]
        )
        distance_tables_sq[:, segment_index, :] = distances
        segment_codes = np.argmin(distances, axis=1).astype(np.int64)
        codes[:, segment_index] = segment_codes
        segment_errors_sq[:, segment_index] = distances[np.arange(n_queries), segment_codes]

    reconstructed_blocks = quantization.codebooks[np.arange(segments)[None, :], codes, :]
    reconstructed = np.ascontiguousarray(
        reconstructed_blocks.reshape(n_queries, config.dimension)
    )
    return QueryQuantization(
        codes=codes,
        distance_tables_sq=distance_tables_sq,
        reconstructed=reconstructed,
        segment_errors_sq=segment_errors_sq,
    )


def asymmetric_distance_sq(
    query_distance_table_sq: np.ndarray, code_combo: tuple[int, ...] | np.ndarray
) -> float:
    """Look up and sum one query's segment-to-codeword squared distances."""
    combo = np.asarray(code_combo, dtype=np.int64)
    return float(np.sum(query_distance_table_sq[np.arange(combo.shape[0]), combo]))
