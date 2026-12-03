"""RoPE angle calculation, boundary diagnostics, and an independent reference."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from .config import (
    RopeConfig,
    original_inverse_frequencies,
    pair_frequency_bases,
    pair_group_indices,
    pair_inverse_frequencies,
    pair_is_protected,
)
from .errors import RopeConfigError


def compute_rope_angles(
    config: RopeConfig,
    layer_count: int,
    head_count: int,
    positions: np.ndarray | list[int] | None = None,
    mode: str = "scaled",
) -> np.ndarray:
    """Compute angles with shape ``[layer, head, position, channel_pair]``.

    Positions are zero-based.  A position ``p < original_train_length`` always
    uses the original frequencies, independently of the scaling strategy.
    Positions ``p >= original_train_length`` use the original frequencies in
    protected groups and the scaled frequencies in extrapolation groups.

    ``mode='baseline'`` ignores all extrapolation scaling.
    """

    if mode not in ("scaled", "baseline"):
        raise RopeConfigError("mode", "must be 'scaled' or 'baseline'")
    if layer_count <= 0:
        raise RopeConfigError("layer_count", "must be positive")
    if head_count <= 0:
        raise RopeConfigError("head_count", "must be positive")

    if positions is None:
        pos = np.arange(int(config.target_context_length), dtype=np.float64)
    else:
        pos = np.asarray(positions, dtype=np.float64).reshape(-1)
    if pos.size and (pos.min() < 0 or pos.max() >= int(config.target_context_length)):
        raise RopeConfigError(
            "positions", "must lie in [0, target_context_length)"
        )

    original_inv = original_inverse_frequencies(config)
    base_angles = pos[:, None] * original_inv[None, :]
    angles = np.broadcast_to(
        base_angles[None, None, :, :],
        (int(layer_count), int(head_count), pos.size, original_inv.size),
    ).copy()

    if mode == "baseline":
        return angles

    long_positions = pos >= float(config.original_train_length)
    if np.any(long_positions):
        scaled_inv = pair_inverse_frequencies(config)
        long_angles = pos[long_positions, None] * scaled_inv[None, :]
        angles[:, :, long_positions, :] = long_angles[None, None, :, :]
    return angles


def assert_short_angles_exact(
    config: RopeConfig, layer_count: int, head_count: int
) -> dict[str, Any]:
    """Verify bit-for-bit equality of all angles inside the original window."""

    angles = compute_rope_angles(
        config, layer_count, head_count, mode="scaled"
    )
    baseline = compute_rope_angles(
        config, layer_count, head_count, mode="baseline"
    )
    train_length = int(config.original_train_length)
    short_equal = bool(np.array_equal(angles[:, :, :train_length, :], baseline[:, :, :train_length, :]))
    return {
        "ok": short_equal,
        "positions": train_length,
        "max_abs_difference": float(
            np.max(
                np.abs(
                    angles[:, :, :train_length, :]
                    - baseline[:, :, :train_length, :]
                )
            )
        ),
    }


def phase_boundary_records(
    config: RopeConfig, layer_count: int, head_count: int
) -> list[dict[str, Any]]:
    """Adjacent-position phase differences around the train/extrapolation edge."""

    train_length = int(config.original_train_length)
    if train_length <= 0 or train_length + 1 >= int(config.target_context_length):
        return []
    positions = [train_length - 1, train_length, train_length + 1]
    angles = compute_rope_angles(
        config, layer_count, head_count, positions=positions, mode="scaled"
    )
    groups = pair_group_indices(config)
    protected = pair_is_protected(config)
    bases = pair_frequency_bases(config)

    group_starts = {0}
    for group in range(1, int(config.num_channel_groups)):
        first_pair = math.ceil(group * int(config.channel_group_size) / 2)
        if first_pair < int(config.head_dim) // 2:
            group_starts.add(first_pair)
    boundary_pair = math.ceil(
        int(config.protected_group_count) * int(config.channel_group_size) / 2
    )
    if boundary_pair < int(config.head_dim) // 2:
        group_starts.add(boundary_pair)

    records: list[dict[str, Any]] = []
    for layer in range(int(layer_count)):
        for head in range(int(head_count)):
            for pair in sorted(group_starts):
                angle_before = float(angles[layer, head, 0, pair])
                angle_after = float(angles[layer, head, 1, pair])
                next_after = float(angles[layer, head, 2, pair])
                records.append(
                    {
                        "kind": "train_to_extrapolation",
                        "layer": layer,
                        "head": head,
                        "channel_pair": pair,
                        "frequency_group": int(groups[pair]),
                        "segment": (
                            "short_protected"
                            if protected[pair]
                            else "long_extrapolation"
                        ),
                        "base": float(bases[pair]),
                        "position_before": train_length - 1,
                        "position_after": train_length,
                        "angle_before_rad": angle_before,
                        "angle_after_rad": angle_after,
                        "adjacent_phase_delta_rad": angle_after - angle_before,
                        "next_adjacent_phase_delta_rad": next_after - angle_after,
                        "crosses_protected_extrapolation_boundary": bool(
                            pair == boundary_pair
                        ),
                    }
                )
    return records


def independent_reference_angles(
    config: RopeConfig,
    layer_count: int,
    head_count: int,
    positions: np.ndarray | list[int] | None = None,
) -> np.ndarray:
    """Slow scalar implementation used only to validate the vectorized kernel.

    It intentionally does not call any angle helper from this package.
    """

    if positions is None:
        positions = list(range(int(config.target_context_length)))
    d = int(config.head_dim)
    ratio = float(config.target_context_length) / float(config.original_train_length)
    factor = float(config.scaling_factor)
    exponent = d / (d - 2) if d > 2 else 1.0
    if config.scaling_strategy == "dynamic_ntk":
        extrapolation_base = float(config.base) * float((factor * ratio) ** exponent)
    elif config.scaling_strategy == "scale_only":
        extrapolation_base = float(config.base) * factor
    elif config.scaling_strategy == "linear_context":
        extrapolation_base = float(config.base) * factor * ratio
    else:
        raise RopeConfigError("scaling_strategy", "unknown scaling strategy")

    group_size = int(config.channel_group_size)
    output = np.empty(
        (int(layer_count), int(head_count), len(positions), d // 2),
        dtype=np.float64,
    )
    for layer in range(int(layer_count)):
        for head in range(int(head_count)):
            for pos_index, position in enumerate(positions):
                if position < 0 or position >= int(config.target_context_length):
                    raise RopeConfigError(
                        "positions", "must lie in [0, target_context_length)"
                    )
                for pair in range(d // 2):
                    channel_group = (pair * 2) // group_size
                    use_scaled = (
                        channel_group >= int(config.protected_group_count)
                        and position >= int(config.original_train_length)
                    )
                    frequency_base = extrapolation_base if use_scaled else float(config.base)
                    theta = frequency_base ** (-2.0 * pair / float(d))
                    output[layer, head, pos_index, pair] = float(position) * theta
    return output


def verify_reference(
    config: RopeConfig,
    layer_count: int,
    head_count: int,
    tolerance: float = 1e-12,
) -> dict[str, Any]:
    vectorized = compute_rope_angles(
        config, layer_count, head_count, mode="scaled"
    )
    baseline = compute_rope_angles(
        config, layer_count, head_count, mode="baseline"
    )
    reference = independent_reference_angles(
        config, layer_count, head_count
    )
    max_diff = float(np.max(np.abs(vectorized - reference)))
    train_length = int(config.original_train_length)
    short_baseline_exact = bool(
        np.array_equal(
            vectorized[:, :, :train_length, :],
            baseline[:, :, :train_length, :],
        )
    )
    reference_short_diff = float(
        np.max(
            np.abs(
                vectorized[:, :, :train_length, :]
                - reference[:, :, :train_length, :]
            )
        )
    )
    return {
        "ok": bool(
            max_diff <= tolerance
            and short_baseline_exact
            and reference_short_diff <= tolerance
        ),
        "tolerance": tolerance,
        "max_abs_difference": max_diff,
        "short_positions_bit_exact_vs_baseline": short_baseline_exact,
        "short_reference_max_abs_difference": reference_short_diff,
        "checked_positions": int(config.target_context_length),
    }
