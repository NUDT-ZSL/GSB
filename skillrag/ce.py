from __future__ import annotations

from typing import Any

import numpy as np


def shift_for_next_token(sequence: list[int], max_len: int, pad_id: int = 0) -> tuple[list[int], list[int], list[int]]:
    seq = list(sequence[:max_len])
    if len(seq) < 2:
        return [], [], []
    x = seq[:-1]
    y = seq[1:]
    valid = [1 if token != pad_id else 0 for token in y]
    return x, y, valid


def pad_batch(
    sequences: list[list[int]],
    pad_id: int = 0,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, list[list[int]]]:
    """Pad raw sequences and construct right-shifted inputs/labels.

    Returns (x, y, valid_mask, unpadded_sequences).  Padding is appended at the
    end, so every causal prefix remains intact and padded labels are masked.
    """
    if not sequences:
        raise ValueError("empty batch")
    max_len = max(len(seq) for seq in sequences)
    x_rows: list[list[int]] = []
    y_rows: list[list[int]] = []
    for seq in sequences:
        padded = list(seq) + [pad_id] * (max_len - len(seq))
        x_rows.append(padded[:-1])
        y_rows.append(padded[1:])
    x = np.asarray(x_rows, dtype=np.int64)
    y = np.asarray(y_rows, dtype=np.int64)
    valid = (y != pad_id).astype(np.float64)
    return x, y, valid, sequences


def independent_token_losses(
    logits: np.ndarray,
    labels: np.ndarray,
    pad_id: int = 0,
) -> tuple[np.ndarray, np.ndarray]:
    """Compute per-position NLL from log-sum-exp, independently of the trainer.

    The implementation deliberately does not call the training softmax helper.
    It returns losses for every position and a valid mask that excludes padded
    labels.  Losses at padded positions are set to zero.
    """
    logits = np.asarray(logits, dtype=np.float64)
    labels = np.asarray(labels, dtype=np.int64)
    row_max = np.max(logits, axis=-1, keepdims=True)
    exp_shifted = np.exp(logits - row_max)
    log_sum_exp = row_max[:, :, 0] + np.log(np.sum(exp_shifted, axis=-1))
    target_logits = np.take_along_axis(logits, labels[:, :, None], axis=-1)[:, :, 0]
    token_losses = log_sum_exp - target_logits
    valid = labels != pad_id
    token_losses = np.where(valid, token_losses, 0.0)
    return token_losses, valid


def masked_mean(token_losses: np.ndarray, valid: np.ndarray) -> float:
    count = float(valid.sum())
    if count <= 0:
        raise ValueError("no valid target positions")
    return float(np.sum(token_losses * valid) / count)


def audit_ce(
    logits: np.ndarray,
    labels: np.ndarray,
    valid_mask: np.ndarray,
    training_loss: float,
    sample_ids: list[int],
    training_token_losses: np.ndarray | None = None,
    pad_id: int = 0,
    tolerance: float = 1e-9,
) -> dict[str, Any]:
    token_losses, independent_valid = independent_token_losses(logits, labels, pad_id=pad_id)
    independent_loss = masked_mean(token_losses, independent_valid)
    if not np.array_equal(independent_valid.astype(np.float64), np.asarray(valid_mask)):
        mismatch = np.argwhere(independent_valid.astype(np.float64) != np.asarray(valid_mask))
        return {
            "training_loss": float(training_loss),
            "independent_loss": independent_loss,
            "max_abs_diff": None,
            "tolerance": tolerance,
            "passed": False,
            "mask_mismatch_positions": [
                {
                    "batch_index": int(a),
                    "target_position": int(b),
                    "sample_id": int(sample_ids[int(a)]),
                }
                for a, b in mismatch
            ],
        }

    # Per-position audit against the trainer's implicit probability path is
    # done by re-deriving the same NLL here; the scalar comparison also catches
    # normalization mistakes (for example using batch size instead of valid
    # token count).
    scalar_diff = abs(float(training_loss) - independent_loss)
    result: dict[str, Any] = {
        "training_loss": float(training_loss),
        "independent_loss": independent_loss,
        "max_abs_diff": scalar_diff,
        "tolerance": tolerance,
        "passed": scalar_diff <= tolerance,
        "valid_positions": int(independent_valid.sum()),
        "batch_size": int(logits.shape[0]),
        "max_target_position": int(logits.shape[1]),
    }
    if training_token_losses is not None:
        mismatch = locate_ce_mismatch(
            np.asarray(training_token_losses, dtype=np.float64),
            token_losses,
            independent_valid.astype(np.float64),
            labels,
            sample_ids,
            tolerance,
        )
        result["position_mismatch"] = mismatch
        if mismatch is not None:
            result["passed"] = False
    return result


def locate_ce_mismatch(
    training_losses: np.ndarray,
    independent_losses: np.ndarray,
    valid_mask: np.ndarray,
    labels: np.ndarray,
    sample_ids: list[int],
    tolerance: float,
) -> dict[str, Any] | None:
    diffs = np.where(valid_mask.astype(bool), np.abs(training_losses - independent_losses), 0.0)
    max_index = np.unravel_index(int(np.argmax(diffs)), diffs.shape)
    max_diff = float(diffs[max_index])
    if max_diff <= tolerance:
        return None
    return {
        "sample_id": int(sample_ids[int(max_index[0])]),
        "batch_index": int(max_index[0]),
        "target_position": int(max_index[1]),
        "label_token_id": int(labels[max_index]),
        "training_loss": float(training_losses[max_index]),
        "independent_loss": float(independent_losses[max_index]),
        "abs_diff": max_diff,
        "tolerance": tolerance,
    }


def causality_probe(
    model: Any,
    sequence: list[int],
    pad_id: int = 0,
    tolerance: float = 1e-9,
) -> dict[str, Any]:
    """Perturb a token and verify that no earlier logit changes.

    This is a direct test for future-token leakage in the causal mask.  It does
    not depend on labels or the loss implementation.
    """
    if len(sequence) < 3:
        return {"passed": True, "checked_positions": 0, "max_abs_diff": 0.0}
    x = np.asarray([sequence[:-1]], dtype=np.int64)
    base = model.logits(x)
    position = max(1, len(sequence) - 2)
    perturbed = list(sequence)
    perturbed[position] = (perturbed[position] + 3) % max(model.vocab_size, 2)
    x2 = np.asarray([perturbed[:-1]], dtype=np.int64)
    changed = model.logits(x2)
    compared = base[0, :position, :]
    diff = np.abs(compared - changed[0, :position, :])
    max_diff = float(np.max(diff)) if diff.size else 0.0
    return {
        "passed": max_diff <= tolerance,
        "perturbed_position": int(position),
        "checked_positions": int(position),
        "max_abs_diff": max_diff,
        "tolerance": tolerance,
    }
