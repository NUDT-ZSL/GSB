"""The adjudicated micro-batch / accumulation training engine.

One :func:`run_pipeline` call executes a complete pass over an ordered clip
sequence under a given ``(microbatch B, accumulation window W)`` configuration:

* windows are chunks of ``K = B*W`` clips (the last chunk is the declared tail);
* each window is split into ``W`` micro-batches (fewer only for the tail);
* the window objective is the weight-normalized per-clip MSE and micro-batch
  losses are divided by the **window** weight sum before backward, so summing
  micro-batch gradients yields exactly the window gradient regardless of B;
* a :class:`~adjudicator.scaler.LossScaler` scales the loss, probes the real
  float16 representability of the scaled gradients, and decides update/skip;
* every window gets a ledger record with skip reason, scale before/after,
  foot/pad/total step counts, ownership audit, gradient deviation vs the
  independent manual item-by-item accumulation and update count;
* certified publishable scores come from a frozen fp32 canonical scorer; a
  second batched fp32 scoring pass through the config's own collation proves
  micro-batch invariance.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import torch

from .config import (LR, SCORER_SEED, SPIKE_GRAD_MAGNITUDE,
                     grade_from_score)
from .dataset import (build_microbatch, expected_step_inventory,
                        make_step_permutation)
from .io_utils import append_jsonl
from .model import SequenceScorer, init_scorer
from .reference import (gradient_rel_deviation, manual_window_gradients,
                        reference_score)
from .scaler import LossScaler


@dataclass
class SpikePlan:
    window_index: int
    carrier_clip_id: str | None = None
    magnitude: float = SPIKE_GRAD_MAGNITUDE


@dataclass
class PipelineConfig:
    run_id: str
    clips: list[dict]
    microbatch: int
    accum_window: int
    seed: int = 20261209
    model_seed: int = SCORER_SEED
    lr: float = LR
    arrival_scheme: str = "snapshot"      # snapshot | shuffled
    step_order: str = "canonical"        # canonical | shuffled
    reduction_order: str = "sequence"    # sequence | length_sorted
    scaler: LossScaler = field(default_factory=LossScaler)
    spike_plan: list[SpikePlan] = field(default_factory=list)
    target_overrides: dict[str, float] = field(default_factory=dict)
    ledger_path: str | Path | None = None
    score_model: SequenceScorer | None = None
    train_model: SequenceScorer | None = None
    write_scores: bool = True

    def __post_init__(self) -> None:
        if self.microbatch < 1 or self.accum_window < 1:
            raise ValueError("microbatch and accum_window must be >= 1")


def calibrate_spike_target(model: SequenceScorer, clip: dict,
                            step_perm: list[int] | None,
                            magnitude: float) -> dict:
    """Calibrate an extreme target so one real gradient coordinate is ~magnitude.

    For ``l=(s-y)^2`` and pooled coordinate ``p0``,
    ``d l / d score_head.weight[0,0] = 2 (s - y) p0``.  Solving for ``y`` places
    that per-clip gradient coordinate at exactly ``magnitude`` (near the fp16
    max 65504).  The achieved value is re-measured through autograd and logged.
    """
    from .reference import clip_foot_tensor

    foot = clip_foot_tensor(clip, step_perm)
    with torch.no_grad():
        pool_value = model.encode_clip(foot)
        score_value = float(model.score_head(pool_value).item())
        h0 = float(pool_value[0, 0].item())
    if abs(h0) < 1e-8:
        h0 = 1e-8 if h0 >= 0 else -1e-8
    target = score_value - magnitude / (2.0 * h0)
    pool = model.encode_clip(foot)
    score = model.score_head(pool)
    loss = (score - float(target)) ** 2
    grad_head = torch.autograd.grad(loss, model.score_head.weight)[0]
    achieved = float(grad_head[0, 0].detach().item())
    return {
        "carrier_clip_id": clip["clip_id"],
        "calibrated_target": float(target),
        "score_at_window_start": score_value,
        "pool_coord0": h0,
        "requested_magnitude": float(magnitude),
        "achieved_clip_grad_coord": abs(achieved),
        "signed_achieved": achieved,
        "near_fp16_max_ratio": abs(achieved) / 65504.0,
    }


def _score_certified(score_model: SequenceScorer, clips: list[dict],
                     step_perms: dict[str, list[int]] | None) -> dict[str, float]:
    scores: dict[str, float] = {}
    for clip in clips:
        perm = step_perms.get(clip["clip_id"]) if step_perms else None
        scores[clip["clip_id"]] = reference_score(score_model, clip, perm)
    return scores


def _score_batched(score_model: SequenceScorer, clips: list[dict], B: int,
                   step_perms: dict[str, list[int]] | None) -> dict[str, float]:
    out: dict[str, float] = {}
    with torch.no_grad():
        for start in range(0, len(clips), B):
            mb = clips[start:start + B]
            batch = build_microbatch(mb, step_perms, None)
            scores = score_model.forward_foot(batch["x"], batch["efoot"])
            for cid, value in zip(batch["clip_ids"], scores.detach().tolist()):
                out[cid] = float(value)
    return out


def run_pipeline(cfg: PipelineConfig) -> dict[str, Any]:
    t_start = time.perf_counter()
    clips = cfg.clips
    B = int(cfg.microbatch)
    W = int(cfg.accum_window)
    k_window = B * W

    score_model = cfg.score_model or init_scorer(cfg.model_seed)
    train_model = cfg.train_model or init_scorer(cfg.model_seed)
    optimizer = torch.optim.SGD(train_model.parameters(), lr=float(cfg.lr))
    scaler = cfg.scaler
    overrides = dict(cfg.target_overrides)

    step_perms: dict[str, list[int]] | None = None
    if cfg.step_order == "shuffled":
        step_perms = {c["clip_id"]: make_step_permutation(cfg.seed, c) for c in clips}

    spike_by_window = {p.window_index: p for p in cfg.spike_plan}
    records: list[dict] = []
    scale_sequence: list[float] = []
    scale_after_sequence: list[float] = []
    grad_dev_list: list[float] = []
    overflow_windows: list[int] = []
    skip_windows: list[int] = []
    spike_events: list[dict] = []
    total_updates = 0
    ownership_missing: list[str] = []
    ownership_extra: list[str] = []

    n_windows = (len(clips) + k_window - 1) // k_window
    for wi in range(n_windows):
        win = list(clips[wi * k_window:(wi + 1) * k_window])
        declared_tail = len(win) < k_window
        if cfg.reduction_order == "length_sorted":
            win.sort(key=lambda c: (c["n_foot"], c["clip_id"]))

        spike_info = None
        plan = spike_by_window.get(wi)
        if plan is not None:
            carrier_id = plan.carrier_clip_id or win[0]["clip_id"]
            carrier = next(c for c in win if c["clip_id"] == carrier_id)
            perm = step_perms.get(carrier["clip_id"]) if step_perms else None
            spike_info = calibrate_spike_target(train_model, carrier, perm, plan.magnitude)
            overrides[carrier["clip_id"]] = spike_info["calibrated_target"]
            spike_info["window_index"] = wi
            spike_info["window_no"] = wi + 1
            spike_events.append(spike_info)

        train_model.zero_grad(set_to_none=True)
        weight_sum_win = float(sum(c["weight"] for c in win))
        mb_chunks = [win[i:i + B] for i in range(0, len(win), B)]
        actual_foot_refs: set[str] = set()
        window_foot_processed = 0
        t_window = time.perf_counter()
        for mb in mb_chunks:
            batch = build_microbatch(mb, step_perms, overrides)
            for cid, orig in batch["foot_refs"]:
                actual_foot_refs.add(f"{cid}#foot#{orig}")
                window_foot_processed += 1
            scores = train_model.forward_foot(batch["x"], batch["efoot"])
            per_clip_loss = (scores - batch["targets"]) ** 2
            mb_numerator = (batch["weights"] * per_clip_loss).sum()
            mb_loss = mb_numerator / max(weight_sum_win, 1e-12) * scaler.scale
            mb_loss.backward()
        train_seconds = time.perf_counter() - t_window

        scaled_grads = {name: param.grad for name, param in train_model.named_parameters()}
        probe = scaler.probe(scaled_grads)

        manual_grads, _manual_wsum, _ = manual_window_gradients(
            train_model, win, overrides, step_perms)
        engine_grads: dict[str, torch.Tensor] = {}
        for name, param in train_model.named_parameters():
            param.grad.div_(scaler.scale)
            engine_grads[name] = param.grad.detach()
        rel_norm, rel_worst = gradient_rel_deviation(engine_grads, manual_grads)
        grad_dev_list.append(float(rel_norm))

        overflow = bool(probe.overflow)
        if overflow:
            updated = False
            update_count = 0
            overflow_windows.append(wi + 1)
            skip_windows.append(wi + 1)
        else:
            optimizer.step()
            updated = True
            update_count = 1
            total_updates += 1

        scale_used, scale_after = scaler.after_window(overflow)
        scale_sequence.append(float(scale_used))
        scale_after_sequence.append(float(scale_after))

        foot_sum = int(sum(c["n_foot"] for c in win))
        pad_sum = int(sum(c["n_pad"] for c in win))
        expected_inv = expected_step_inventory(win, step_perms)
        expected_foot = expected_inv["foot"]
        missing = sorted(expected_foot - actual_foot_refs)
        extra = sorted(actual_foot_refs - expected_foot)
        ownership_missing.extend(missing[:5])
        ownership_extra.extend(extra[:5])

        grad_norm_engine = float(torch.cat(
            [engine_grads[n].reshape(-1) for n in train_model.param_names()]).norm().item())
        grad_norm_manual = float(train_model.grad_vector(manual_grads).norm().item())

        record = {
            "run_id": cfg.run_id,
            "window_index": wi,
            "window_no": wi + 1,
            "clip_ids": [c["clip_id"] for c in win],
            "clip_count": len(win),
            "declared_window_samples": (k_window if not declared_tail else len(win)),
            "tail": declared_tail,
            "microbatch_size": B,
            "accum_window": W,
            "microbatch_count_in_window": len(mb_chunks),
            "arrival_scheme": cfg.arrival_scheme,
            "step_order": cfg.step_order,
            "reduction_order": cfg.reduction_order,
            "scale_used": scale_used,
            "scale_after": scale_after,
            "overflow": overflow,
            "overflow_reason": probe.reason,
            "overflow_detail": probe.to_dict(),
            "updated": updated,
            "update_count": update_count,
            "optimizer": "sgd",
            "lr": float(cfg.lr),
            "weight_sum": float(weight_sum_win),
            "foot_steps": foot_sum,
            "pad_steps": pad_sum,
            "total_steps": foot_sum + pad_sum,
            "foot_steps_processed": window_foot_processed,
            "ownership_foot_refs_actual": len(actual_foot_refs),
            "ownership_foot_refs_expected": len(expected_foot),
            "ownership_mismatch_in_window": len(missing) + len(extra),
            "grad_norm_engine": grad_norm_engine,
            "grad_norm_manual": grad_norm_manual,
            "grad_rel_dev": float(rel_norm),
            "grad_rel_worst_param": float(rel_worst),
            "train_seconds_window": round(train_seconds, 6),
            "spike_injection": spike_info,
        }
        records.append(record)
        if cfg.ledger_path is not None:
            append_jsonl(cfg.ledger_path, record)

    # --- Certified publishable scores (frozen fp32 canonical scorer) --------
    certified = _score_certified(score_model, clips, step_perms) if cfg.write_scores else {}
    batched = _score_batched(score_model, clips, B, step_perms) if cfg.write_scores else {}
    batched_diffs = [abs(batched[cid] - certified[cid]) for cid in certified if cid in batched]
    batched_max_diff = max(batched_diffs) if batched_diffs else 0.0
    batched_mismatch = sum(1 for d in batched_diffs if d > 1e-5)

    elapsed = time.perf_counter() - t_start
    score_rows = [
        {"clip_id": c["clip_id"], "student_id": c["student_id"],
         "class_id": c["class_id"], "score": certified.get(c["clip_id"]),
         "grade": (grade_from_score(certified[c["clip_id"]]) if c["clip_id"] in certified else None)}
        for c in clips
    ]

    ownership_mismatch_total = sum(r["ownership_mismatch_in_window"] for r in records)
    result: dict[str, Any] = {
        "run_id": cfg.run_id,
        "config": {
            "microbatch": B, "accum_window": W, "window_clip_capacity": k_window,
            "seed": int(cfg.seed), "model_seed": int(cfg.model_seed),
            "arrival_scheme": cfg.arrival_scheme, "step_order": cfg.step_order,
            "reduction_order": cfg.reduction_order, "lr": float(cfg.lr),
            "scaler": scaler.state(),
        },
        "clip_count": len(clips),
        "window_count": n_windows,
        "records": records,
        "scale_sequence": scale_sequence,
        "scale_after_sequence": scale_after_sequence,
        "overflow_windows": overflow_windows,
        "skip_windows": skip_windows,
        "update_count": total_updates,
        "grad_dev_list": grad_dev_list,
        "grad_max_rel_dev": max(grad_dev_list) if grad_dev_list else 0.0,
        "grad_violation_count": sum(1 for d in grad_dev_list if d > 1e-4),
        "scores": score_rows,
        "scores_certified": certified,
        "scores_batched": batched,
        "batched_max_abs_diff": float(batched_max_diff),
        "batched_mismatch_count": int(batched_mismatch),
        "ownership_mismatch_count": int(ownership_mismatch_total),
        "ownership_sample_missing": ownership_missing[:10],
        "ownership_sample_extra": ownership_extra[:10],
        "spike_events": spike_events,
        "step_totals": {
            "foot": int(sum(c["n_foot"] for c in clips)),
            "pad": int(sum(c["n_pad"] for c in clips)),
            "total": int(sum(c["n_foot"] + c["n_pad"] for c in clips)),
        },
        "elapsed_seconds": float(elapsed),
    }
    return result
