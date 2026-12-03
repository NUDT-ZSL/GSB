"""Per-epoch checkpoints with fingerprint validation for resume (requirement 7)."""

from __future__ import annotations

import json
import os

import numpy as np

from .errors import ERR_CHECKPOINT_NOT_FOUND, ERR_FINGERPRINT_MISMATCH, PipelineError
from .rng import restore_state, serialize_state


def checkpoint_path(checkpoint_dir: str, name: str) -> str:
    return os.path.join(checkpoint_dir, f"{name}.npz")


def meta_path(checkpoint_dir: str, name: str) -> str:
    return os.path.join(checkpoint_dir, f"{name}.meta.json")


def save_checkpoint(path: str, *, model, optimizer, rng, epoch: int,
                    fingerprint: str, experiment: dict, loss_history: list) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    params = model.params()
    arrays = {f"param::{name}": value for name, value in params.items()}
    opt_state = optimizer.state()
    for name, value in opt_state["m"].items():
        arrays[f"optm::{name}"] = np.asarray(value, dtype=np.float64)
    for name, value in opt_state["v"].items():
        arrays[f"optv::{name}"] = np.asarray(value, dtype=np.float64)
    rng_blob = serialize_state(rng)
    arrays["rng_mt"] = np.asarray(rng_blob["mt_key"], dtype=np.uint32)
    np.savez_compressed(path, **arrays)
    meta = {
        "epoch": epoch,
        "fingerprint": fingerprint,
        "experiment": experiment,
        "optimizer_t": opt_state["t"],
        "rng_pos": rng_blob["pos"],
        "loss_history": loss_history,
    }
    with open(path.replace(".npz", ".meta.json"), "w", encoding="utf-8") as handle:
        json.dump(meta, handle, indent=2, ensure_ascii=False)


def load_checkpoint(path: str, *, model, optimizer, fingerprint: str, raise_on_mismatch: bool = True):
    if not os.path.exists(path):
        raise PipelineError(ERR_CHECKPOINT_NOT_FOUND, f"checkpoint not found: {path}")
    with open(path.replace(".npz", ".meta.json"), "r", encoding="utf-8") as handle:
        meta = json.load(handle)
    if meta["fingerprint"] != fingerprint:
        error = PipelineError(
            ERR_FINGERPRINT_MISMATCH,
            "config fingerprint mismatch: refusing to load checkpoint "
            f"{path} (saved {meta['fingerprint'][:12]}, expected {fingerprint[:12]})",
        )
        if raise_on_mismatch:
            raise error
        return None, None, {"code": ERR_FINGERPRINT_MISMATCH, "message": str(error)}
    blob = np.load(path, allow_pickle=False)
    params = {k.split("::", 1)[1]: blob[k].astype(np.float64) for k in blob.files if k.startswith("param::")}
    model.set_params(params)
    opt_m = {k.split("::", 1)[1]: blob[k] for k in blob.files if k.startswith("optm::")}
    opt_v = {k.split("::", 1)[1]: blob[k] for k in blob.files if k.startswith("optv::")}
    optimizer.load_state({"t": meta["optimizer_t"], "m": opt_m, "v": opt_v}, model.params())
    rng = restore_state({"mt_key": blob["rng_mt"], "pos": meta["rng_pos"]})
    return rng, meta["epoch"], meta["loss_history"]

