"""Single-process full-precision step-by-step reference truth.

This is the independent oracle: every clip is scored one at a time in fp32
through the canonical seeded scorer, and every window gradient is assembled by
iterating clips individually with ``torch.autograd.grad`` and explicitly
weighted summation (the "手工逐项累加" baseline).  The canonical training replay
(B=4, W=4 over the snapshot arrival order, SGD) records per-window gradient
vectors and the exact optimizer update count with no overflow skipping.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import torch

from .config import (GRADE_CENTER, GRADE_SCALE, LR, SCORER_SEED,
                     grade_from_score)
from .model import SequenceScorer, init_scorer


def clip_foot_tensor(clip: dict, step_perm: list[int] | None = None) -> torch.Tensor:
    foot = clip["_foot_array"]
    if step_perm is not None:
        foot = foot[np.asarray(step_perm, dtype=np.int64)]
    return torch.from_numpy(np.ascontiguousarray(foot, dtype=np.float32))


def reference_score(model: SequenceScorer, clip: dict,
                   step_perm: list[int] | None = None) -> float:
    tensor = clip_foot_tensor(clip, step_perm)
    with torch.no_grad():
        return float(model.score_clip(tensor).item())


def manual_window_gradients(
    model: SequenceScorer,
    window_clips: list[dict],
    target_overrides: dict[str, float] | None = None,
    step_perms: dict[str, list[int]] | None = None,
) -> tuple[dict[str, torch.Tensor], float, list[dict]]:
    """Compute the window gradient by per-clip full-precision accumulation.

    Window objective: ``L = sum_i w_i * (s_i - y_i)^2 / sum_i w_i``.
    Each clip gradient is obtained independently via ``autograd.grad`` at the
    current parameters (window-start state) and summed with its weight.
    Returns ``(grad_dict, weight_sum, per_clip_records)``.
    """
    grads = {name: torch.zeros_like(param) for name, param in model.named_parameters()}
    weight_sum = 0.0
    per_clip: list[dict] = []
    for clip in window_clips:
        cid = clip["clip_id"]
        target = clip["target"]
        if target_overrides and cid in target_overrides:
            target = target_overrides[cid]
        perm = step_perms.get(cid) if step_perms else None
        foot = clip_foot_tensor(clip, perm)
        score = model.score_clip(foot)
        loss = (score - float(target)) ** 2
        clip_grads = torch.autograd.grad(loss, list(model.parameters()),
                                          create_graph=False, retain_graph=False)
        weight = float(clip["weight"])
        weight_sum += weight
        for (name, _param), grad in zip(model.named_parameters(), clip_grads):
            grads[name] += weight * grad.detach()
        per_clip.append({"clip_id": cid, "weight": weight, "target": float(target),
                         "score": float(score.item())})
    for name in grads:
        grads[name] /= max(weight_sum, 1e-12)
    return grads, weight_sum, per_clip


def gradient_rel_deviation(engine_grads: dict[str, torch.Tensor],
                           manual_grads: dict[str, torch.Tensor]) -> tuple[float, float]:
    """Norm-relative deviation plus worst per-parameter relative deviation."""
    num_sq = 0.0
    den_sq = 0.0
    worst = 0.0
    for name, manual in manual_grads.items():
        engine = engine_grads[name]
        diff = (engine.detach() - manual.detach())
        num_sq += float(diff.norm() ** 2)
        den_sq += float(manual.norm() ** 2)
        denom = float(manual.norm())
        if denom > 1e-12:
            worst = max(worst, float(diff.norm() / denom))
    norm_rel = math.sqrt(num_sq) / max(math.sqrt(den_sq), 1e-12)
    return float(norm_rel), float(worst)


@dataclass
class TruthBundle:
    scores: dict[str, float]
    grades: dict[str, float]
    window_records: list[dict]
    grad_matrix: np.ndarray
    param_names: list[str]
    update_count: int
    window_count: int


def build_reference_truth(clips_ordered: list[dict], seed: int = SCORER_SEED,
                          B: int = 4, W: int = 4, lr: float = LR) -> TruthBundle:
    """Produce score truth + canonical B4/W4 per-window gradient/update truth."""
    score_model = init_scorer(seed)
    scores: dict[str, float] = {}
    grades: dict[str, float] = {}
    for clip in clips_ordered:
        score = reference_score(score_model, clip)
        scores[clip["clip_id"]] = score
        grades[clip["clip_id"]] = grade_from_score(score)

    train_model = init_scorer(seed)
    optimizer = torch.optim.SGD(train_model.parameters(), lr=lr)
    k_window = B * W
    window_records: list[dict] = []
    grad_rows: list[np.ndarray] = []
    param_names = train_model.param_names()
    n_windows = (len(clips_ordered) + k_window - 1) // k_window
    update_count = 0
    for wi in range(n_windows):
        window = clips_ordered[wi * k_window:(wi + 1) * k_window]
        grads, weight_sum, _ = manual_window_gradients(train_model, window)
        grad_vec = train_model.grad_vector(grads).numpy().astype(np.float64)
        grad_rows.append(grad_vec)
        grad_norm = float(np.linalg.norm(grad_vec))
        max_abs = float(np.max(np.abs(grad_vec))) if grad_vec.size else 0.0
        foot = sum(c["n_foot"] for c in window)
        pad = sum(c["n_pad"] for c in window)
        record = {
            "window_index": wi,
            "window_no": wi + 1,
            "clip_ids": [c["clip_id"] for c in window],
            "clip_count": len(window),
            "tail": len(window) < k_window,
            "declared_window_samples": k_window if not (wi == n_windows - 1 and len(window) < k_window) else len(window),
            "weight_sum": weight_sum,
            "foot_steps": foot,
            "pad_steps": pad,
            "total_steps": foot + pad,
            "grad_norm": grad_norm,
            "grad_max_abs": max_abs,
            "update_count": 1,
            "updated": True,
        }
        window_records.append(record)
        optimizer.zero_grad()
        for name, param in train_model.named_parameters():
            param.grad = grads[name].clone()
        optimizer.step()
        update_count += 1

    grad_matrix = np.stack(grad_rows, axis=0) if grad_rows else np.zeros((0, 0))
    return TruthBundle(
        scores=scores, grades=grades, window_records=window_records,
        grad_matrix=grad_matrix, param_names=param_names,
        update_count=update_count, window_count=n_windows,
    )


def save_truth(bundle: TruthBundle, truth_dir: str | Path,
               extra: dict | None = None) -> dict:
    from .io_utils import write_json

    truth_dir = Path(truth_dir)
    truth_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "rules_version": "speech-adj-rules-1.0",
        "scorer_seed": SCORER_SEED,
        "score_formula": f"grade = {GRADE_CENTER} + {GRADE_SCALE} * tanh(score)",
        "scores": bundle.scores,
        "grades": bundle.grades,
        "canonical": {
            "microbatch": 4,
            "accum_window": 4,
            "window_clip_capacity": 16,
            "window_count": bundle.window_count,
            "update_count": bundle.update_count,
            "windows": bundle.window_records,
            "param_names": bundle.param_names,
        },
    }
    if extra:
        payload.update(extra)
    write_json(truth_dir / "reference_truth.json", payload)
    np.savez_compressed(truth_dir / "window_grads.npz",
                        grads=bundle.grad_matrix,
                        param_names=np.asarray(bundle.param_names))
    return payload
