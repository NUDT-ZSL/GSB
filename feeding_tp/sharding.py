"""按列/行切分生成每卡参数分片与切分映射表，并支持按映射拼接复原校验。"""

import hashlib
import json
import os

import torch

from .model import sharded_tensor_spec


def _axis_bounds(dim_size, n_parts):
    base = dim_size // n_parts
    rem = dim_size % n_parts
    bounds = []
    start = 0
    for r in range(n_parts):
        size = base + (1 if r < rem else 0)
        bounds.append((start, start + size))
        start += size
    return bounds


def build_shards(state_dict, cfg, parallelism):
    """返回 (shards, mapping)：逐分片记录源张量名、切分轴、偏移区间与目标卡编号。"""
    spec = sharded_tensor_spec(cfg)
    shards = {r: {} for r in range(parallelism)}
    mapping = []
    for name, axis, kind in spec:
        weight = state_dict[name]
        bounds = _axis_bounds(weight.shape[axis], parallelism)
        for rank, (start, end) in enumerate(bounds):
            slc = weight.narrow(axis, start, end - start).clone()
            shards[rank][name] = slc
            mapping.append({
                "tensor": name,
                "axis": axis,
                "kind": kind,
                "offset": [start, end],
                "shape": list(weight.shape),
                "rank": rank,
            })
    return shards, mapping


def reassemble(shards, mapping):
    """按映射表把分片拼接回完整张量，返回 {tensor_name: tensor}。"""
    by_tensor = {}
    for entry in mapping:
        slot = by_tensor.setdefault(entry["tensor"], {"axis": entry["axis"], "parts": []})
        slot["parts"].append(entry)
    out = {}
    for name, info in by_tensor.items():
        parts = sorted(info["parts"], key=lambda e: e["offset"][0])
        tensors = [shards[e["rank"]][name] for e in parts]
        out[name] = torch.cat(tensors, dim=info["axis"])
    return out


def verify_reassembly(state_dict, shards, mapping):
    """逐元素校验拼接结果与原始权重一致，返回 (ok, max_abs_diff)。"""
    rebuilt = reassemble(shards, mapping)
    max_diff = 0.0
    ok = True
    for name, tensor in rebuilt.items():
        diff = (tensor - state_dict[name]).abs().max().item()
        max_diff = max(max_diff, diff)
        if not torch.equal(tensor, state_dict[name]):
            ok = False
    return ok, max_diff


def state_dict_hash(state_dict):
    h = hashlib.sha256()
    for name in sorted(state_dict.keys()):
        h.update(name.encode("utf-8"))
        h.update(state_dict[name].numpy().tobytes())
    return h.hexdigest()


def save_shards(outdir, shards, mapping, cfg, parallelism, snapshot_hash):
    os.makedirs(outdir, exist_ok=True)
    for rank, tensors in shards.items():
        torch.save(tensors, os.path.join(outdir, f"shard_rank{rank}.pt"))
    record = {
        "parallelism": parallelism,
        "model_config": cfg,
        "snapshot_hash": snapshot_hash,
        "mapping": mapping,
    }
    with open(os.path.join(outdir, "mapping.json"), "w", encoding="utf-8") as f:
        json.dump(record, f, ensure_ascii=False, indent=1)
    return record


def load_mapping(shard_dir):
    with open(os.path.join(shard_dir, "mapping.json"), encoding="utf-8") as f:
        return json.load(f)
