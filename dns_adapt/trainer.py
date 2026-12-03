"""Deterministic training loop, validation and resume handling."""

from __future__ import annotations

import os

import numpy as np

from .checkpoint import checkpoint_path, load_checkpoint, save_checkpoint
from .config import experiment_fingerprint
from .model import TransformerLM, multi_step_loss
from .optim import Adam
from .rng import seed_state
from .windowing import build_dataset


def _batches(n: int, batch_size: int):
    for start in range(0, n, batch_size):
        yield slice(start, min(start + batch_size, n))


def _slice_batch(dataset: dict, rows) -> dict:
    batch = {"x": dataset["x"][rows], "targets": {}, "masks": {}}
    for k in dataset["targets"]:
        batch["targets"][k] = dataset["targets"][k][rows]
        batch["masks"][k] = dataset["masks"][k][rows]
    return batch


def evaluate(model: TransformerLM, dataset: dict, k_list: list[int]) -> dict:
    losses, total_valid = {}, 0
    total_nll = 0.0
    for rows in _batches(dataset["x"].shape[0], 64):
        batch = _slice_batch(dataset, rows)
        _, per_step, _ = multi_step_loss(model, batch, k_list)
        for k, info in per_step.items():
            losses.setdefault(k, {"nll": 0.0, "valid": 0})
            losses[k]["nll"] += info["loss"] * info["valid"]
            losses[k]["valid"] += info["valid"]
    per_step_mean = {k: info["nll"] / max(info["valid"], 1) for k, info in losses.items()}
    for k in k_list:
        total_nll += losses.get(k, {"nll": 0.0})["nll"]
        total_valid += losses.get(k, {"valid": 0})["valid"]
    return {"per_step": per_step_mean, "mean": total_nll / max(total_valid, 1)}


def train(cfg: dict, experiment: dict, prepared: dict, *, resume: bool = True) -> dict:
    window = experiment["window"]
    k_list = list(experiment["k_list"])
    vocab = prepared["vocab"]
    train_ds = build_dataset(prepared["train"], vocab["stoi"], window, k_list)
    val_ds = build_dataset(prepared["val"], vocab["stoi"], window, k_list)

    model = TransformerLM(cfg, len(vocab["itos"]), window, cfg["seed"])
    train_cfg = cfg["train"]
    optimizer = Adam(model.params(), train_cfg["learning_rate"],
                     train_cfg["adam_betas"], train_cfg["adam_eps"], train_cfg["grad_clip"])
    rng = seed_state(cfg["seed"], "train_shuffle", experiment["name"])
    fingerprint = experiment_fingerprint(cfg, experiment)
    path = checkpoint_path(cfg["paths"]["checkpoint_dir"], experiment["name"])
    start_epoch = 0
    history = []

    if resume and os.path.exists(path):
        rng, start_epoch, history = load_checkpoint(
            path, model=model, optimizer=optimizer, fingerprint=fingerprint)

    n_train = train_ds["x"].shape[0]
    for epoch in range(start_epoch, train_cfg["epochs"]):
        order = rng.permutation(n_train)
        epoch_loss, n_batches = 0.0, 0
        for rows in _batches(n_train, train_cfg["batch_size"]):
            batch = _slice_batch(train_ds, order[rows])
            loss, _, dlogits = multi_step_loss(model, batch, k_list)
            model.backward(dlogits)
            optimizer.step(model.params(), model.grads())
            epoch_loss += loss
            n_batches += 1
        train_loss = epoch_loss / n_batches
        val_metrics = evaluate(model, val_ds, k_list)
        history.append({
            "epoch": epoch + 1,
            "train_loss": float(train_loss),
            "val_loss": float(val_metrics["mean"]),
            "val_per_step": {str(k): float(v) for k, v in val_metrics["per_step"].items()},
        })
        save_checkpoint(path, model=model, optimizer=optimizer, rng=rng,
                        epoch=epoch + 1, fingerprint=fingerprint,
                        experiment=experiment, loss_history=history)

    return {
        "name": experiment["name"],
        "window": window,
        "k_list": k_list,
        "history": history,
        "final_val_loss": history[-1]["val_loss"] if history else None,
        "checkpoint": path,
        "fingerprint": fingerprint,
        "n_train_windows": int(n_train),
        "n_val_windows": int(val_ds["x"].shape[0]),
    }

