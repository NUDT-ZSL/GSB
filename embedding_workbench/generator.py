from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .config import GeneratorConfig


@dataclass
class Sample:
    sample_id: str
    indices: np.ndarray
    grads: np.ndarray
    chunk_bounds: tuple[int, ...]

    @property
    def length(self) -> int:
        return int(self.indices.shape[0])


def _make_chunk_bounds(length: int, rng: np.random.Generator, cfg: GeneratorConfig) -> tuple[int, ...]:
    if length == 0:
        return (0, 0)
    if length == 1:
        return (0, 1)
    bounds = [0]
    start = 0
    while start < length:
        step = int(rng.integers(cfg.chunk_min, cfg.chunk_max + 1))
        end = min(start + step, length)
        bounds.append(end)
        start = end
    return tuple(bounds)


def _make_indices(length: int, rng: np.random.Generator, cfg: GeneratorConfig) -> np.ndarray:
    indices = np.empty(length, dtype=np.int64)
    pos = 0
    while pos < length:
        if pos > 0 and rng.random() < cfg.repeat_prob:
            value = int(indices[pos - 1])
            run = int(rng.integers(1, cfg.max_run + 1))
        else:
            value = int(rng.integers(0, cfg.vocab_size))
            run = 1
        take = min(run, length - pos)
        indices[pos : pos + take] = value
        pos += take
    return indices


def _make_grads(length: int, rng: np.random.Generator, cfg: GeneratorConfig) -> np.ndarray:
    grads = rng.integers(cfg.grad_low, cfg.grad_high, size=(length, cfg.embed_dim)).astype(np.int32)
    wide_mask = rng.random(size=(length, cfg.embed_dim)) < cfg.wide_prob
    if wide_mask.any():
        wide = rng.integers(cfg.wide_low, cfg.wide_high, size=wide_mask.shape).astype(np.int32)
        grads = np.where(wide_mask, wide, grads).astype(np.int32)
    signs = rng.choice(np.array([-1, 1], dtype=np.int32), size=(length, cfg.embed_dim))
    return grads * signs


def generate_samples(cfg: GeneratorConfig) -> list[Sample]:
    cfg.validate()
    rng = np.random.default_rng(cfg.seed)
    bound_rng = np.random.default_rng(cfg.seed ^ 0xC0FFEE)
    samples: list[Sample] = []
    for ordinal in range(cfg.num_samples):
        sample_id = f"S{ordinal:04d}"
        if ordinal < cfg.force_empty:
            length = 0
        elif ordinal < cfg.force_empty + cfg.force_singleton:
            length = 1
        else:
            length = int(rng.integers(cfg.min_length, cfg.max_length + 1))
        indices = _make_indices(length, rng, cfg) if length else np.empty(0, dtype=np.int64)
        grads = _make_grads(length, rng, cfg) if length else np.empty((0, cfg.embed_dim), dtype=np.int32)
        bounds = _make_chunk_bounds(length, bound_rng, cfg)
        samples.append(Sample(sample_id, indices, grads, bounds))
    return samples


def sample_summary(samples: list[Sample], cfg: GeneratorConfig) -> dict:
    lengths = [sample.length for sample in samples]
    total_tokens = int(sum(lengths))
    all_indices = np.concatenate([sample.indices for sample in samples]) if total_tokens else np.empty(0, dtype=np.int64)
    all_grads = np.concatenate([sample.grads for sample in samples], axis=0) if total_tokens else np.empty((0, cfg.embed_dim), dtype=np.int32)
    adjacent_dupes = int(sum(int(np.count_nonzero(sample.indices[1:] == sample.indices[:-1])) for sample in samples if sample.length > 1))
    chunk_counts = [len(sample.chunk_bounds) - 1 for sample in samples]
    wide_count = int(np.count_nonzero(np.abs(all_grads) > np.finfo(np.float16).max)) if total_tokens else 0
    frequency = {str(int(k)): int(v) for k, v in zip(*np.unique(all_indices, return_counts=True))} if total_tokens else {}
    return {
        "config": cfg.to_dict(),
        "num_samples": len(samples),
        "total_tokens": total_tokens,
        "length_min": int(min(lengths)) if lengths else 0,
        "length_max": int(max(lengths)) if lengths else 0,
        "length_mean": float(np.mean(lengths)) if lengths else 0.0,
        "empty_samples": [s.sample_id for s in samples if s.length == 0],
        "singleton_samples": [s.sample_id for s in samples if s.length == 1],
        "adjacent_duplicate_positions": adjacent_dupes,
        "adjacent_duplicate_ratio": (adjacent_dupes / max(total_tokens - 1, 1)),
        "distinct_indices_used": len(frequency),
        "index_frequency": frequency,
        "wide_token_elements": wide_count,
        "wide_element_ratio": wide_count / max(total_tokens * cfg.embed_dim, 1),
        "grad_min": int(all_grads.min()) if total_tokens else 0,
        "grad_max": int(all_grads.max()) if total_tokens else 0,
        "chunks_per_sample": dict(zip((s.sample_id for s in samples), chunk_counts)),
        "total_chunks": int(sum(chunk_counts)),
    }
