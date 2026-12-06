"""训练检查点：参数分片 + 切分映射表 + 样本消费位点 + 通信日志 + 版本标识。"""

import os

import torch

from .config import CKPT_VERSION


class CheckpointVersionError(RuntimeError):
    def __init__(self, diffs):
        self.diffs = diffs
        lines = ["检查点版本标识与当前代码期望不一致，拒绝续训。差异位置："]
        lines.extend(f"  - {d}" for d in diffs)
        super().__init__("\n".join(lines))


def _diff_version(expected, found, path="version"):
    diffs = []
    if not isinstance(found, dict):
        return [f"{path}: 期望 {expected!r}, 实际 {found!r}"]
    for key, exp_val in expected.items():
        sub = f"{path}.{key}"
        if key not in found:
            diffs.append(f"{sub}: 缺失, 期望 {exp_val!r}")
        elif isinstance(exp_val, dict):
            diffs.extend(_diff_version(exp_val, found[key], sub))
        elif found[key] != exp_val:
            diffs.append(f"{sub}: 期望 {exp_val!r}, 实际 {found[key]!r}")
    return diffs


def save_checkpoint(path, shards, replicated, mapping, cursor, comm_events, meta):
    """cursor: {epoch, next_batch, global_step} 样本消费位点。"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    payload = {
        "version": CKPT_VERSION,
        "shards": shards,
        "replicated": replicated,
        "mapping": mapping,
        "cursor": cursor,
        "comm_log": comm_events,
        "meta": meta,
    }
    torch.save(payload, path)


def load_checkpoint(path):
    if not os.path.exists(path):
        raise FileNotFoundError(f"检查点不存在: {path}")
    payload = torch.load(path, weights_only=False)
    diffs = _diff_version(CKPT_VERSION, payload.get("version"))
    if diffs:
        raise CheckpointVersionError(diffs)
    for field in ("shards", "replicated", "mapping", "cursor", "comm_log", "meta"):
        if field not in payload:
            raise CheckpointVersionError([f"checkpoint.{field}: 字段缺失"])
    return payload


def latest_checkpoint(ckpt_dir):
    if not os.path.isdir(ckpt_dir):
        return None
    candidates = [f for f in os.listdir(ckpt_dir) if f.startswith("ckpt_epoch") and f.endswith(".pt")]
    if not candidates:
        return None
    candidates.sort(key=lambda f: int(f[len("ckpt_epoch"):-len(".pt")]))
    return os.path.join(ckpt_dir, candidates[-1])
