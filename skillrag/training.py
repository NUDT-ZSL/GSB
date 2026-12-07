from __future__ import annotations

import argparse
import math
from pathlib import Path
from typing import Any

import numpy as np

from .ce import audit_ce, causality_probe, independent_token_losses, masked_mean, pad_batch
from .model import Adam, TinyCausalLM
from .tokenizer import CharTokenizer
from .util import ensure_dir, read_jsonl, write_json, write_jsonl


def choose_batch_indices(
    rng: np.random.Generator,
    probabilities: np.ndarray,
    batch_size: int,
) -> list[int]:
    count = int(probabilities.size)
    size = min(batch_size, count)
    nonzero = np.flatnonzero(probabilities > 0)
    if nonzero.size == 0:
        return rng.choice(count, size=size, replace=False).tolist()
    if nonzero.size >= size:
        probabilities = probabilities / probabilities.sum()
        selected_probabilities = probabilities[nonzero]
        selected_probabilities = selected_probabilities / selected_probabilities.sum()
        return rng.choice(nonzero, size=size, replace=False, p=selected_probabilities).tolist()
    chosen = rng.choice(
        nonzero,
        size=int(nonzero.size),
        replace=False,
        p=probabilities[nonzero] / probabilities[nonzero].sum(),
    ).tolist()
    remaining = np.setdiff1d(np.arange(count), chosen)
    extra = rng.choice(remaining, size=size - len(chosen), replace=False).tolist()
    return [int(x) for x in chosen + extra]


def learning_rate(
    step: int,
    total_steps: int,
    warmup_steps: int,
    base_lr: float,
    min_ratio: float = 0.05,
) -> float:
    if warmup_steps > 0 and step < warmup_steps:
        return base_lr * float(step + 1) / float(warmup_steps)
    decay_steps = max(1, total_steps - warmup_steps)
    progress = min(1.0, max(0.0, float(step - warmup_steps) / decay_steps))
    cosine = 0.5 * (1.0 + math.cos(math.pi * progress))
    return base_lr * (min_ratio + (1.0 - min_ratio) * cosine)


def train(
    run_dir: str | Path,
    *,
    seed: int = 42,
    steps: int = 160,
    batch_size: int = 8,
    accum_steps: int = 2,
    base_lr: float = 0.004,
    min_lr_ratio: float = 0.05,
    warmup_steps: int = 12,
    max_len: int = 208,
    d_model: int = 32,
    d_hidden: int = 64,
    checkpoint_every: int = 20,
    clip_norm: float = 1.0,
    tolerance: float = 1e-9,
) -> dict[str, Any]:
    run_path = Path(run_dir)
    training_dir = ensure_dir(run_path / "training")
    checkpoints_dir = ensure_dir(training_dir / "checkpoints")

    samples = read_jsonl(run_path / "samples" / "train_samples.jsonl")
    weights = read_jsonl(run_path / "samples" / "train_weights.jsonl")
    tokenizer = CharTokenizer.load(run_path / "samples" / "tokenizer.json")
    weights_by_id = {int(row["sample_id"]): row for row in weights}
    sequences: list[list[int]] = []
    sample_ids: list[int] = []
    sample_weights: list[float] = []
    for sample in samples:
        sample_id = int(sample["sample_id"])
        sequences.append(tokenizer.encode(sample["text"], max_len=max_len))
        sample_ids.append(sample_id)
        sample_weights.append(float(weights_by_id[sample_id]["sample_weight"]))
    if any(len(seq) < 2 for seq in sequences):
        raise ValueError("all training samples need at least two tokens")
    probabilities = np.asarray(sample_weights, dtype=np.float64)
    if float(probabilities.sum()) <= 0:
        raise ValueError("training sample weights must be positive")
    probabilities = probabilities / probabilities.sum()

    rng = np.random.default_rng(int(seed) + 100)
    model = TinyCausalLM(
        vocab_size=tokenizer.vocab_size,
        max_len=max_len,
        d_model=d_model,
        d_hidden=d_hidden,
        seed=int(seed) + 200,
    )
    optimizer = Adam(model.params)
    model.save(checkpoints_dir / "step_0000.npz")

    step_rows: list[dict[str, Any]] = []
    ce_rows: list[dict[str, Any]] = []
    ce_mismatches: list[dict[str, Any]] = []
    batch_rows: list[dict[str, Any]] = []
    loss_history: list[float] = []
    grad_norm_history: list[float] = []
    padding_check: dict[str, Any] | None = None
    checkpoint_paths: list[str] = []

    for step in range(steps):
        accumulated: dict[str, np.ndarray] | None = None
        microbatch_losses: list[float] = []
        microbatch_ce_diffs: list[float] = []
        microbatch_sample_ids: list[list[int]] = []
        microbatch_sample_weights: list[list[float]] = []
        microbatch_valid_counts: list[int] = []
        for micro in range(accum_steps):
            indices = choose_batch_indices(rng, probabilities, batch_size)
            micro_samples = [sequences[index] for index in indices]
            microbatch_ids = [sample_ids[index] for index in indices]
            microbatch_weights = [sample_weights[index] for index in indices]
            x, y, valid, _ = pad_batch(micro_samples, pad_id=tokenizer.pad_id)
            loss, grads, token_losses, logits = model.loss_and_grads(x, y, valid)
            microbatch_losses.append(float(loss))
            microbatch_sample_ids.append(microbatch_ids)
            microbatch_sample_weights.append(microbatch_weights)
            microbatch_valid_counts.append(int(valid.sum()))

            audit = audit_ce(
                logits=logits,
                labels=y,
                valid_mask=valid,
                training_loss=loss,
                sample_ids=microbatch_ids,
                training_token_losses=token_losses,
                pad_id=tokenizer.pad_id,
                tolerance=tolerance,
            )
            microbatch_ce_diffs.append(float(audit["max_abs_diff"]))
            ce_row = {
                "step": step,
                "microbatch": micro,
                "sample_ids": microbatch_ids,
                "training_loss": float(loss),
                "independent_loss": float(audit["independent_loss"]),
                "max_abs_diff": audit["max_abs_diff"],
                "tolerance": tolerance,
                "passed": bool(audit["passed"]),
                "valid_positions": int(audit["valid_positions"]),
                "position_mismatch": audit.get("position_mismatch"),
            }
            ce_rows.append(ce_row)
            if not audit["passed"]:
                mismatch = audit.get("position_mismatch")
                if mismatch:
                    ce_mismatches.append({"step": step, "microbatch": micro, **mismatch})
            batch_rows.append(
                {
                    "step": step,
                    "microbatch": micro,
                    "sample_ids": microbatch_ids,
                    "sample_weights": microbatch_weights,
                    "sequence_lengths": [len(seq) for seq in micro_samples],
                    "batch_token_positions": int(valid.shape[1]),
                    "valid_positions": int(valid.sum()),
                    "training_loss": float(loss),
                    "ce_max_abs_diff": audit["max_abs_diff"],
                    "passed": bool(audit["passed"]),
                }
            )
            if padding_check is None:
                independent_losses, independent_valid = independent_token_losses(
                    logits, y, pad_id=tokenizer.pad_id
                )
                unmasked_loss = masked_mean(
                    independent_losses, np.ones_like(independent_valid, dtype=np.float64)
                )
                padding_check = {
                    "step": step,
                    "microbatch": micro,
                    "valid_positions": int(independent_valid.sum()),
                    "total_positions": int(independent_valid.size),
                    "padded_positions": int(independent_valid.size - independent_valid.sum()),
                    "masked_loss": float(audit["independent_loss"]),
                    "training_loss": float(loss),
                    "masked_loss_matches_training": abs(
                        float(audit["independent_loss"]) - float(loss)
                    )
                    <= tolerance,
                    "loss_if_padding_included": float(unmasked_loss),
                    "padding_changes_loss": abs(unmasked_loss - audit["independent_loss"]) > tolerance,
                    "passed": (
                        abs(float(audit["independent_loss"]) - float(loss)) <= tolerance
                        and (
                            abs(unmasked_loss - audit["independent_loss"]) > tolerance
                            if int(independent_valid.size - independent_valid.sum()) > 0
                            else True
                        )
                    ),
                }
            if accumulated is None:
                accumulated = {key: value.copy() for key, value in grads.items()}
            else:
                for key, value in grads.items():
                    accumulated[key] += value

        assert accumulated is not None
        for key in accumulated:
            accumulated[key] /= float(accum_steps)
        lr = learning_rate(
            step=step,
            total_steps=steps,
            warmup_steps=warmup_steps,
            base_lr=base_lr,
            min_ratio=min_lr_ratio,
        )
        grad_norm = optimizer.step(
            model.params, accumulated, lr=lr, clip_norm=clip_norm
        )
        mean_loss = float(np.mean(microbatch_losses))
        loss_history.append(mean_loss)
        grad_norm_history.append(grad_norm)
        step_rows.append(
            {
                "step": step + 1,
                "learning_rate": lr,
                "training_loss": mean_loss,
                "microbatch_losses": microbatch_losses,
                "grad_norm_before_clip": grad_norm,
                "microbatch_sample_ids": microbatch_sample_ids,
                "microbatch_sample_weights": microbatch_sample_weights,
                "microbatch_valid_positions": microbatch_valid_counts,
                "batch_mean_weight": float(
                    np.mean([value for batch in microbatch_sample_weights for value in batch])
                ),
                "ce_max_abs_diff": max(microbatch_ce_diffs),
                "ce_passed": all(row["passed"] for row in ce_rows[-accum_steps:]),
            }
        )

        checkpoint_step = step + 1
        if checkpoint_step % checkpoint_every == 0 or checkpoint_step == steps:
            path = checkpoints_dir / f"step_{checkpoint_step:04d}.npz"
            model.save(path)
            checkpoint_paths.append(str(path.relative_to(run_path)))

    model.save(training_dir / "final.npz")
    checkpoint_paths.append(str((training_dir / "final.npz").relative_to(run_path)))

    longest_index = int(np.argmax([len(seq) for seq in sequences]))
    causality = causality_probe(
        model,
        sequences[longest_index],
        pad_id=tokenizer.pad_id,
        tolerance=tolerance,
    )
    write_json(training_dir / "causality_check.json", causality)
    if padding_check is not None:
        write_json(training_dir / "padding_mask_check.json", padding_check)

    write_jsonl(training_dir / "step_metrics.jsonl", step_rows)
    write_jsonl(training_dir / "ce_compare.jsonl", ce_rows)
    write_jsonl(training_dir / "batch_manifest.jsonl", batch_rows)
    write_json(training_dir / "ce_mismatches.json", ce_mismatches)

    config = {
        "seed": seed,
        "steps": steps,
        "batch_size": batch_size,
        "accum_steps": accum_steps,
        "base_lr": base_lr,
        "min_lr_ratio": min_lr_ratio,
        "warmup_steps": warmup_steps,
        "max_len": max_len,
        "d_model": d_model,
        "d_hidden": d_hidden,
        "clip_norm": clip_norm,
        "ce_tolerance": tolerance,
        "vocab_size": tokenizer.vocab_size,
        "train_samples": len(samples),
    }
    summary = {
        "config": config,
        "initial_loss": loss_history[0] if loss_history else None,
        "final_loss": loss_history[-1] if loss_history else None,
        "best_loss": min(loss_history) if loss_history else None,
        "loss_decreased": (
            loss_history[-1] < loss_history[0] if loss_history else False
        ),
        "final_checkpoint": str((training_dir / "final.npz").relative_to(run_path)),
        "checkpoints": checkpoint_paths,
        "ce_checks_passed": all(row["passed"] for row in ce_rows),
        "ce_max_abs_diff": max(row["max_abs_diff"] for row in ce_rows) if ce_rows else None,
        "ce_mismatch_count": len(ce_mismatches),
        "causality_passed": bool(causality["passed"]),
        "padding_mask_passed": bool(padding_check["passed"]) if padding_check else False,
        "step_metrics": "training/step_metrics.jsonl",
        "batch_manifest": "training/batch_manifest.jsonl",
    }
    write_json(training_dir / "training_summary.json", summary)
    return summary


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Train a NumPy causal LM on weighted retrieval samples.")
    parser.add_argument("--run", type=Path, default=Path("runs/seed42"))
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--steps", type=int, default=160)
    parser.add_argument("--batch-size", type=int, default=8)
    parser.add_argument("--accum-steps", type=int, default=2)
    parser.add_argument("--lr", type=float, default=0.004)
    parser.add_argument("--warmup-steps", type=int, default=12)
    parser.add_argument("--max-len", type=int, default=208)
    parser.add_argument("--d-model", type=int, default=32)
    parser.add_argument("--d-hidden", type=int, default=64)
    parser.add_argument("--checkpoint-every", type=int, default=20)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    summary = train(
        args.run,
        seed=args.seed,
        steps=args.steps,
        batch_size=args.batch_size,
        accum_steps=args.accum_steps,
        base_lr=args.lr,
        warmup_steps=args.warmup_steps,
        max_len=args.max_len,
        d_model=args.d_model,
        d_hidden=args.d_hidden,
        checkpoint_every=args.checkpoint_every,
    )
    print(
        f"trained steps={summary['config']['steps']} "
        f"initial_loss={summary['initial_loss']:.4f} final_loss={summary['final_loss']:.4f} "
        f"ce_passed={summary['ce_checks_passed']} causality={summary['causality_passed']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
