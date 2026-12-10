"""独立全序列参考产物的生成、落盘与加载。

参考路径与窗口化审计路径在代码上分离（reference_forward / reference_gradients
对整条序列一次推演），并把输入、输出、梯度、覆盖范围元数据落盘，
使审计结论可追溯、可离线复核。
"""

from __future__ import annotations

import json
import os

import numpy as np
import torch

from .config import AuditConfig
from .data import CHANNEL_NAMES, TelemetryBatch, build_sample_dataset
from .model import build_model, fingerprint_model
from .runners import reference_forward, reference_gradients
from .threads import configure_threads


def coverage_metadata(batch: TelemetryBatch) -> dict:
    """参考所覆盖的序列集合、长度形态与输入范围（业务要求 8）。"""
    observed = ~torch.isnan(batch.values)
    per_channel = {}
    for channel, name in enumerate(CHANNEL_NAMES):
        vals = batch.values[..., channel][observed[..., channel]]
        per_channel[name] = {
            "min": float(vals.min()) if vals.numel() else None,
            "max": float(vals.max()) if vals.numel() else None,
            "mean": float(vals.mean()) if vals.numel() else None,
        }
    return {
        "sequence_count": batch.batch_size,
        "max_steps": batch.max_steps,
        "dtype": str(batch.values.dtype),
        "length_forms": {
            "empty": int((batch.lengths == 0).sum()),
            "single_step": int((batch.lengths == 1).sum()),
            "tens_of_steps": int(((batch.lengths >= 2) & (batch.lengths < 100)).sum()),
            "hundreds_of_steps": int((batch.lengths >= 100).sum()),
        },
        "sequences": [
            {
                "seq_id": seq_id,
                "length": int(length),
                "missing_ratio": (
                    float(batch.missing[i].sum() / length) if length > 0 else 0.0
                ),
            }
            for i, (seq_id, length) in enumerate(zip(batch.seq_ids, batch.lengths.tolist()))
        ],
        "input_ranges": per_channel,
        "valid_step_count": batch.valid_step_count(),
    }


def generate_reference(cfg: AuditConfig, scale: int = 1, out_dir: str = "artifacts/reference") -> dict:
    """生成并落盘独立参考：输入样例、全序列输出、全序列梯度与覆盖元数据。"""
    configure_threads(cfg.torch_threads)
    os.makedirs(out_dir, exist_ok=True)
    batch = build_sample_dataset(cfg.seed, scale=scale)
    model = build_model(cfg)
    preds, final_carry = reference_forward(model, batch)
    grads = reference_gradients(model, batch)

    torch.save(
        {
            "values": batch.values,
            "valid": batch.valid,
            "missing": batch.missing,
            "lengths": batch.lengths,
            "seq_ids": batch.seq_ids,
            "reference_preds": preds,
            "reference_carry": final_carry,
            "reference_grads": grads,
        },
        os.path.join(out_dir, f"reference_scale{scale}.pt"),
    )
    meta = {
        "seed": cfg.seed,
        "scale": scale,
        "model_fingerprint": fingerprint_model(model),
        "model": {
            "type": "2-layer GRU + linear head",
            "hidden_size": cfg.hidden_size,
            "num_layers": cfg.num_layers,
            "input_size": cfg.input_channels * 2,
            "dtype": "float64",
        },
        "coverage": coverage_metadata(batch),
        "limits": {
            "r1_abs_tol": cfg.r1_abs_tol,
            "r2_rel_tol": cfg.r2_rel_tol,
            "snapshot_abs_tol": cfg.snapshot_abs_tol,
        },
    }
    with open(os.path.join(out_dir, f"reference_scale{scale}.json"), "w", encoding="utf-8") as fh:
        json.dump(meta, fh, ensure_ascii=False, indent=2)
    return {"batch": batch, "preds": preds, "grads": grads, "metadata": meta}


def load_reference(cfg: AuditConfig, scale: int = 1, out_dir: str = "artifacts/reference"):
    """从盘上加载独立参考；不存在时现场生成。"""
    pt_path = os.path.join(out_dir, f"reference_scale{scale}.pt")
    json_path = os.path.join(out_dir, f"reference_scale{scale}.json")
    if not (os.path.exists(pt_path) and os.path.exists(json_path)):
        return generate_reference(cfg, scale, out_dir)
    blob = torch.load(pt_path, map_location="cpu", weights_only=False)
    with open(json_path, encoding="utf-8") as fh:
        metadata = json.load(fh)
    batch = TelemetryBatch(
        values=blob["values"],
        valid=blob["valid"],
        missing=blob["missing"],
        lengths=blob["lengths"],
        seq_ids=blob["seq_ids"],
    )
    return {
        "batch": batch,
        "preds": blob["reference_preds"],
        "grads": blob["reference_grads"],
        "carry": blob["reference_carry"],
        "metadata": metadata,
    }
