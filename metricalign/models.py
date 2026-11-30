"""贯穿各阶段的数据结构与序列化辅助函数。"""

from dataclasses import dataclass, field
import hashlib
import json
import math


def to_native(obj):
    """把 NumPy 等类型递归转换为 JSON 原生类型，保证序列化确定性。"""
    if isinstance(obj, dict):
        return {str(k): to_native(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [to_native(v) for v in obj]
    if hasattr(obj, "item"):
        return to_native(obj.item())
    return obj


def canonical(obj):
    """规范化 JSON 字节，用于内容哈希与逐字节一致性比对。"""
    return json.dumps(
        to_native(obj), sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def stable_hash(obj):
    return hashlib.sha256(canonical(obj)).hexdigest()


def stable_seed(key_text):
    """由字符串生成进程间稳定的随机种子（避免内置 hash 随机化）。"""
    digest = hashlib.sha256(key_text.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "little")


def is_finite_number(value):
    if isinstance(value, bool):
        return False
    if not isinstance(value, (int, float)):
        return False
    return math.isfinite(float(value))


@dataclass
class Record:
    step: int
    time: float
    values: dict
    eval_observed: bool = False


@dataclass
class NormalizedExperiment:
    experiment_id: str
    data_version: str
    hyperparams: dict
    records: list
    channels: list
    eval_expected: list
    eval_observed: list
    missing_channels: list = field(default_factory=list)
    reordered_steps: int = 0
    duplicate_steps: list = field(default_factory=list)
    time_corrections: list = field(default_factory=list)
    content_hash: str = ""

    def to_dict(self):
        return {
            "experiment_id": self.experiment_id,
            "data_version": self.data_version,
            "hyperparams": to_native(self.hyperparams),
            "channels": list(self.channels),
            "eval_expected": [float(t) for t in self.eval_expected],
            "eval_observed": [float(t) for t in self.eval_observed],
            "missing_channels": list(self.missing_channels),
            "duplicate_steps": list(self.duplicate_steps),
            "reordered_steps": self.reordered_steps,
            "time_corrections": to_native(self.time_corrections),
            "records": [
                {
                    "step": r.step,
                    "time": float(r.time),
                    "values": to_native(r.values),
                    "eval_observed": bool(r.eval_observed),
                }
                for r in self.records
            ],
            "content_hash": self.content_hash,
        }

