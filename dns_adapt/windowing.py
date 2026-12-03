"""Context-window slicing and multi-step autoregressive targets (requirement 2).

For a token sequence ``x[0..L-1]`` and prediction step ``k`` the target of
position ``t`` is the real token ``x[t + k]``. Positions whose target falls
outside the sequence are masked out; each step therefore carries an explicit
boolean offset mask and a count of valid target positions.
"""

from __future__ import annotations

import numpy as np

from .data_pipeline import PAD_ID, encode_domain


def build_step_mask(seq_len: int, window: int, k: int) -> np.ndarray:
    """Boolean [window] mask: True where position t has a valid t+k target."""
    mask = np.zeros(window, dtype=bool)
    upper = min(seq_len - k, window)
    if upper > 0:
        mask[:upper] = True
    return mask


def valid_target_count(seq_len: int, window: int, k: int) -> int:
    return int(build_step_mask(seq_len, window, k).sum())


def slice_windows(ids: list[int], window: int) -> list[np.ndarray]:
    """Non-overlapping fixed-width chunks, last one right-padded with PAD."""
    chunks = []
    for start in range(0, len(ids), window):
        chunk = ids[start:start + window]
        if len(chunk) < window:
            chunk = chunk + [PAD_ID] * (window - len(chunk))
        chunks.append(np.asarray(chunk, dtype=np.int64))
    return chunks


def build_dataset(domains: list[str], stoi: dict, window: int, k_list: list[int]) -> dict:
    """Return padded window tensor plus per-step targets/masks and metadata."""
    windows: list[np.ndarray] = []
    domain_of_window: list[int] = []
    window_lens: list[int] = []
    for domain_idx, domain in enumerate(domains):
        ids = encode_domain(domain, stoi)
        for start in range(0, len(ids), window):
            chunk = slice_windows(ids[start:start + window], window)[0]
            windows.append(chunk)
            domain_of_window.append(domain_idx)
            window_lens.append(min(len(ids) - start, window))
    x = np.stack(windows).astype(np.int64)

    targets, masks, valid_counts = {}, {}, {}
    for k in k_list:
        target = np.full_like(x, PAD_ID)
        mask = np.zeros(x.shape, dtype=bool)
        for row_idx, true_len in enumerate(window_lens):
            step_mask = build_step_mask(int(true_len), window, k)
            mask[row_idx] = step_mask
            valid_positions = np.flatnonzero(step_mask)
            target[row_idx, valid_positions] = x[row_idx, valid_positions + k]
        targets[k] = target
        masks[k] = mask
        valid_counts[k] = int(mask.sum())

    return {
        "x": x,
        "targets": targets,
        "masks": masks,
        "valid_counts": valid_counts,
        "domain_of_window": np.asarray(domain_of_window, dtype=np.int64),
        "window_lens": np.asarray(window_lens, dtype=np.int64),
    }

