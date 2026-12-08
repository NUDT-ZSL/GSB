from __future__ import annotations

from dataclasses import dataclass
import hashlib

import numpy as np


def sanitize_tiles(tiles: np.ndarray) -> np.ndarray:
    """Finite, bounded image values shared by both inference and reference paths.

    The rule is deliberately sample-local: NaN becomes 0, +inf becomes 1,
    -inf becomes 0, and every value is clipped to [0, 1]. No statistic is
    computed across a batch, so this stage cannot make a score depend on
    batch composition.
    """

    arr = np.asarray(tiles, dtype=np.float32)
    arr = np.nan_to_num(arr, nan=0.0, posinf=1.0, neginf=0.0)
    return np.clip(arr, 0.0, 1.0).astype(np.float32, copy=False)


def fingerprint_tiles(tiles: np.ndarray) -> str:
    arr = sanitize_tiles(tiles)
    digest = hashlib.sha1()
    digest.update(str(arr.shape).encode("ascii"))
    digest.update(arr.tobytes(order="C"))
    return digest.hexdigest()


@dataclass
class PartSample:
    serial: str
    tiles: np.ndarray  # (n_tiles, tile_size, tile_size), float32, raw (may contain NaN/inf)
    label: int
    occurrence: int = 0
    fingerprint: str = ""
    extremes: str = ""

    def __post_init__(self) -> None:
        if not self.fingerprint:
            self.fingerprint = fingerprint_tiles(self.tiles)

    @property
    def n_tiles(self) -> int:
        return int(self.tiles.shape[0])


def _make_part(rng: np.random.Generator, index: int, tile_size: int, max_tiles: int) -> PartSample:
    n_tiles = int(rng.integers(1, max_tiles + 1))
    tiles = rng.normal(0.34, 0.10, size=(n_tiles, tile_size, tile_size)).astype(np.float32)

    illumination = rng.normal(0.0, 0.04, size=(n_tiles, 1, 1)).astype(np.float32)
    tiles = tiles + illumination

    has_defect = int(rng.random() < 0.35)
    if has_defect:
        n_hot = 1 + int(rng.random() < 0.25)
        for _ in range(n_hot):
            tile_idx = int(rng.integers(0, n_tiles))
            cy = float(rng.uniform(1.5, tile_size - 2.5))
            cx = float(rng.uniform(1.5, tile_size - 2.5))
            amplitude = float(rng.uniform(0.45, 0.95))
            yy = np.arange(tile_size, dtype=np.float32)[:, None]
            xx = np.arange(tile_size, dtype=np.float32)[None, :]
            blob = amplitude * np.exp(-((yy - cy) ** 2 + (xx - cx) ** 2) / (2.0 * 1.2**2))
            tiles[tile_idx] = tiles[tile_idx] + blob.astype(np.float32)

    tiles = np.clip(tiles, 0.0, 1.0).astype(np.float32, copy=False)
    serial = f"P-{index:05d}"
    return PartSample(serial=serial, tiles=tiles, label=has_defect)


def make_dataset(config) -> list[PartSample]:
    """Build the fixed-seed sample set used by every path."""

    rng = np.random.default_rng(config.seed)
    samples = [
        _make_part(rng, i, config.tile_size, config.max_tiles)
        for i in range(config.n_parts)
    ]

    if config.scenario == "duplicate_extreme":
        samples = _add_duplicates_and_extremes(samples, rng, config)

    occurrence_counter: dict[str, int] = {}
    for sample in samples:
        sample.occurrence = occurrence_counter.get(sample.serial, 0)
        occurrence_counter[sample.serial] = sample.occurrence + 1
        sample.fingerprint = fingerprint_tiles(sample.tiles)
    return samples


def _add_duplicates_and_extremes(
    samples: list[PartSample],
    rng: np.random.Generator,
    config,
) -> list[PartSample]:
    out = list(samples)

    extreme_values = [
        ("nan", np.nan),
        ("posinf", np.inf),
        ("neginf", -np.inf),
        ("large_pos", 1e6),
        ("large_neg", -1e6),
        ("tiny_neg", -1e-7),
    ]
    for j, (name, value) in enumerate(extreme_values):
        if not out:
            break
        idx = (j * 7 + 3) % len(samples)
        target = out[idx]
        tiles = target.tiles.copy()
        tile_idx = int(rng.integers(0, tiles.shape[0]))
        row = int(rng.integers(0, tiles.shape[1]))
        col = int(rng.integers(0, tiles.shape[2]))
        tiles[tile_idx, row, col] = value
        target.tiles = tiles
        target.extremes = name
        target.fingerprint = fingerprint_tiles(tiles)

    # Duplicate after extreme injection so a repeated serial always carries
    # identical content and can legitimately require an identical score.
    duplicate_count = min(6, len(samples))
    for i in range(duplicate_count):
        src = out[i]
        out.append(
            PartSample(
                serial=src.serial,
                tiles=src.tiles.copy(),
                label=src.label,
                extremes="duplicate_copy",
            )
        )

    return out


def dataset_manifest(samples: list[PartSample]) -> list[dict]:
    return [
        {
            "serial": s.serial,
            "occurrence": s.occurrence,
            "n_tiles": s.n_tiles,
            "label": s.label,
            "fingerprint": s.fingerprint,
            "extremes": s.extremes,
        }
        for s in samples
    ]

