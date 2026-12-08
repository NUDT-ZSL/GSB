from __future__ import annotations

import numpy as np
import torch
import torch.nn.functional as F

from .data import ElevatorDataset


def extract_features(
    dataset: ElevatorDataset,
    indices: np.ndarray | list[int],
    *,
    chunk_size: int | None = None,
) -> np.ndarray:
    """Return integer features for stable sample indices.

    All values entering global training statistics are integers.  The fixed
    convolution produces integer outputs as well; quantising immediately after
    the convolution prevents backend-dependent floating-point reductions from
    contaminating the shared sufficient statistics.
    """

    indices = np.asarray(indices, dtype=np.int64)
    chunk_size = chunk_size or dataset.spec.feature_chunk_size
    outputs: list[np.ndarray] = []
    filters = torch.from_numpy(dataset.conv_filters.astype(np.float32))
    padding = dataset.conv_filters.shape[2] // 2

    for start in range(0, indices.shape[0], chunk_size):
        item_indices = indices[start : start + chunk_size]
        tokens = torch.from_numpy(
            np.ascontiguousarray(dataset.tokens[item_indices].astype(np.float32, copy=False))
        )[:, None, :]
        used = torch.from_numpy(dataset.lengths[item_indices].astype(np.int64))
        max_len = dataset.max_length

        conv = F.conv1d(tokens, filters, padding=padding)
        conv_int = torch.round(conv).to(torch.int64)
        conv_energy = conv_int.abs().sum(dim=2)
        conv_signed = conv_int.sum(dim=2)

        pad_len = torch.from_numpy(dataset.pad_lengths[item_indices].astype(np.int64))
        pad_ratio_ppm = pad_len * 1_000_000 // max_len
        levels = tokens.squeeze(1).to(torch.int64)
        positions = torch.arange(max_len, dtype=torch.int64)[None, :]
        used_mask = positions < used[:, None]
        masked_levels = levels * used_mask
        c1 = (masked_levels == 1).sum(dim=1)
        c2 = (masked_levels == 2).sum(dim=1)
        c3 = (masked_levels == 3).sum(dim=1)
        c4 = (masked_levels == 4).sum(dim=1)
        weighted_alerts = masked_levels.sum(dim=1)
        high_alerts = c3 + c4
        max_level = masked_levels.max(dim=1).values
        recent_start = (used - (used + 3) // 4).clamp_min(0)
        recent_mask = (positions >= recent_start[:, None]) & used_mask
        recent_weighted = (masked_levels * recent_mask.to(torch.int64)).sum(dim=1)
        shifted = masked_levels[:, 1:] - masked_levels[:, :-1]
        transition_mask = positions[:, 1:] < (used - 1)[:, None]
        transitions = (shifted.abs() > 0).to(torch.int64).mul(
            transition_mask.to(torch.int64)
        ).sum(dim=1)
        warning_density_ppm = weighted_alerts * 1_000_000 // (used + 1)

        base = torch.stack(
            (
                used,
                pad_len,
                pad_ratio_ppm,
                c1,
                c2,
                c3,
                c4,
                weighted_alerts,
                high_alerts,
                max_level + recent_weighted + transitions + warning_density_ppm,
            ),
            dim=1,
        )
        outputs.append(torch.cat((base, conv_signed, conv_energy), dim=1).cpu().numpy())

    result = np.concatenate(outputs, axis=0).astype(np.int64, copy=False)
    if result.shape[0] != indices.shape[0]:
        raise RuntimeError("feature extraction lost samples")
    return result
