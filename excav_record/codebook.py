"""Deterministic character -> spectral-code mapping.

The benchmark recording is synthesized from the field script, and the local
transcriber decodes syllables back through the same fixed codebook.  The code
is a sparse 12-band spectral envelope: each character gets three active bands
(derived from a stable hash of the character), which the synthesizer renders
as a formant-like spectral shape and the decoder recovers by band-energy
cosine matching.  No network model or external ASR is involved.
"""

from __future__ import annotations

import hashlib

import numpy as np

from .config import TranscribeConfig


def _seed_for_char(ch: str) -> int:
    digest = hashlib.sha256(ch.encode("utf-8")).hexdigest()
    return int(digest[:16], 16)


_CODE_TABLE_CACHE: dict[int, dict[str, np.ndarray]] = {}
_GOLDEN = 0x9E3779B97F4A7C15
_MASK64 = 0xFFFFFFFFFFFFFFFF


def _random_sparse_code(seed: int, band_count: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    active_count = max(5, band_count // 3)
    active = rng.choice(band_count, size=active_count, replace=False)
    code = np.zeros(band_count, dtype=np.float64)
    code[active] = rng.uniform(0.7, 1.0, size=active_count)
    return code


def _build_decorrelated_table(band_count: int, max_cosine: float = 0.62):
    """Build the fixed vocabulary code table with bounded pairwise cosine.

    For each character a small batch of salted sparse codes is generated and
    the candidate with the smallest maximum cosine against already assigned
    codes is selected.  This is vectorized over candidates and completes in
    well under a second for the fixed vocabulary.  Because both the
    synthesizer and the decoder call :func:`char_band_code`, they always share
    the exact same canonical code for a character.
    """
    from .content import all_characters

    vocabulary = sorted(set(all_characters()))
    table: dict[str, np.ndarray] = {}
    matrix: list[np.ndarray] = []
    norms: list[np.ndarray] = []
    for ch in vocabulary:
        base_seed = _seed_for_char(ch)
        chosen = None
        chosen_max = float("inf")
        for round_index in range(6):
            salt_start = round_index * 24
            candidates = np.stack(
                [
                    _random_sparse_code(
                        (base_seed ^ ((salt_start + salt) * _GOLDEN)) & _MASK64,
                        band_count,
                    )
                    for salt in range(24)
                ]
            )
            cand_norms = np.linalg.norm(candidates, axis=1, keepdims=True)
            candidates_norm = candidates / np.maximum(cand_norms, 1e-12)
            if norms:
                prior = np.stack(norms)
                max_cos = np.max(prior @ candidates_norm.T, axis=0)
            else:
                max_cos = np.zeros(candidates.shape[0])
            best_idx = int(np.argmin(max_cos))
            if float(max_cos[best_idx]) < chosen_max:
                chosen_max = float(max_cos[best_idx])
                chosen = candidates[best_idx]
            if chosen_max <= max_cosine:
                break
        code = chosen if chosen is not None else _random_sparse_code(
            base_seed, band_count
        )
        table[ch] = code
        matrix.append(code)
        norms.append(code / max(np.linalg.norm(code), 1e-12))
    return table


def char_band_code(ch: str, band_count: int = 48) -> np.ndarray:
    """Return the canonical deterministic band-gain code for ``ch``."""
    table = _CODE_TABLE_CACHE.get(band_count)
    if table is None:
        table = _build_decorrelated_table(band_count)
        _CODE_TABLE_CACHE[band_count] = table
    if ch in table:
        return table[ch].copy()
    return _random_sparse_code(_seed_for_char(ch), band_count)


def band_centers(config: TranscribeConfig) -> np.ndarray:
    return np.linspace(
        config.band_f_low_hz,
        config.band_f_high_hz,
        config.band_count,
    )


def build_codebook(characters: list[str], config: TranscribeConfig):
    """Build ordered character list and L2-normalized code matrix."""
    chars = sorted(set(characters))
    codes = np.stack([char_band_code(ch, config.band_count) for ch in chars])
    norms = np.linalg.norm(codes, axis=1, keepdims=True)
    codes_norm = codes / np.maximum(norms, 1e-12)
    return chars, codes, codes_norm


def band_energy_vector(
    spectrum_power: np.ndarray,
    freqs: np.ndarray,
    config: TranscribeConfig,
) -> np.ndarray:
    """Aggregate an FFT power spectrum into the codebook band energies."""
    centers = band_centers(config)
    edges = np.concatenate(
        (
            [config.band_f_low_hz - (centers[1] - centers[0]) / 2],
            (centers[:-1] + centers[1:]) / 2,
            [config.band_f_high_hz + (centers[1] - centers[0]) / 2],
        )
    )
    energies = np.zeros(config.band_count, dtype=np.float64)
    for k in range(config.band_count):
        mask = (freqs >= edges[k]) & (freqs < edges[k + 1])
        if np.any(mask):
            # Sum (not mean) so concentrated tonal code markers keep their
            # relative band power regardless of the number of FFT bins.
            energies[k] = float(np.sum(spectrum_power[mask]))
    norm = np.linalg.norm(energies)
    return energies / max(norm, 1e-12)


def match_code(
    band_vec: np.ndarray,
    codes_norm: np.ndarray,
) -> tuple[int, int, float, float]:
    """Cosine-match a band vector against the codebook.

    Returns ``(best_index, second_index, best_score, margin)``.
    """
    scores = codes_norm @ band_vec
    order = np.argsort(scores)[::-1]
    best = int(order[0])
    second = int(order[1]) if order.shape[0] > 1 else best
    best_score = float(scores[best])
    second_score = float(scores[second])
    return best, second, best_score, float(best_score - second_score)
