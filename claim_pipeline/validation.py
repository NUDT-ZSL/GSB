"""清单与配置校验、坏样本清洗。

设计原则：
- 配置级非法（阈值越界、种子缺失）直接抛 BusinessError，由入口分离返回错误码；
- 样本级坏数据（空标签、维度不一致、向量非法）不中断整批，记录到 skipped_samples；
- 维度基准优先取配置 / 清单声明的 vector_dim，否则取可解析向量长度的众数。
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .errors import BusinessError, E_DIM, E_LABEL, E_SEED, E_THRESH, E_BAD_CONFIG

DEFAULT_THRESHOLD = 0.88
DEFAULT_NUM_BATCHES = 10
DEFAULT_BATCH_SIZE = 12
DEFAULT_RARITY_POWER = 1.0
DEFAULT_DUP_DECAY = 0.5


@dataclass(frozen=True)
class SamplingConfig:
    similarity_threshold: float = DEFAULT_THRESHOLD
    seed: int | str = 0
    num_batches: int = DEFAULT_NUM_BATCHES
    batch_size: int = DEFAULT_BATCH_SIZE
    rarity_power: float = DEFAULT_RARITY_POWER
    duplicate_decay: float = DEFAULT_DUP_DECAY
    vector_dim: int | None = None
    raw: dict[str, Any] = field(default_factory=dict)

    def to_echo(self) -> dict[str, Any]:
        return {
            "similarity_threshold": self.similarity_threshold,
            "seed": self.seed,
            "num_batches": self.num_batches,
            "batch_size": self.batch_size,
            "rarity_power": self.rarity_power,
            "duplicate_decay": self.duplicate_decay,
            "vector_dim": self.vector_dim,
        }


def _is_real_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and np.isfinite(value)


def normalize_config(config: dict[str, Any] | None) -> SamplingConfig:
    """校验采样配置；阈值越界 -> E_THRESH，种子缺失 -> E_SEED。"""
    if config is None:
        config = {}
    if not isinstance(config, dict):
        raise BusinessError(E_BAD_CONFIG, "采样配置必须是 JSON 对象")

    threshold = config.get("similarity_threshold", config.get("threshold", DEFAULT_THRESHOLD))
    if isinstance(threshold, bool) or not _is_real_number(threshold):
        raise BusinessError(E_THRESH, f"相似度阈值必须是 [0, 1] 内的数值，收到: {threshold!r}")
    threshold = float(threshold)
    if not (0.0 <= threshold <= 1.0):
        raise BusinessError(
            E_THRESH,
            f"相似度阈值越界: {threshold}，允许范围为 [0, 1]（余弦相似度阈值）",
        )

    if "seed" not in config or config["seed"] is None or config["seed"] == "":
        raise BusinessError(E_SEED, "采样种子缺失：配置中必须提供非空 seed（整数或字符串）")
    seed = config["seed"]
    if isinstance(seed, bool):
        raise BusinessError(E_SEED, "采样种子不能是布尔值")
    if isinstance(seed, float):
        if not seed.is_integer():
            raise BusinessError(E_SEED, f"浮点种子必须为整数，收到: {seed}")
        seed = int(seed)
    if not isinstance(seed, (int, str)):
        raise BusinessError(E_SEED, f"采样种子类型非法: {type(seed).__name__}")
    if isinstance(seed, str) and not seed.strip():
        raise BusinessError(E_SEED, "采样种子不能为空字符串")

    num_batches = config.get("num_batches", config.get("batch_count", DEFAULT_NUM_BATCHES))
    if isinstance(num_batches, bool) or not isinstance(num_batches, int) or num_batches < 1:
        raise BusinessError(E_BAD_CONFIG, f"num_batches 必须是 >=1 的整数，收到: {num_batches!r}")

    batch_size = config.get("batch_size", config.get("samples_per_batch", DEFAULT_BATCH_SIZE))
    if isinstance(batch_size, bool) or not isinstance(batch_size, int) or batch_size < 1:
        raise BusinessError(E_BAD_CONFIG, f"batch_size 必须是 >=1 的整数，收到: {batch_size!r}")

    rarity_power = config.get("rarity_power", DEFAULT_RARITY_POWER)
    if isinstance(rarity_power, bool) or not _is_real_number(rarity_power) or rarity_power < 0:
        raise BusinessError(E_BAD_CONFIG, f"rarity_power 必须是 >=0 的数值，收到: {rarity_power!r}")
    rarity_power = float(rarity_power)

    duplicate_decay = config.get("duplicate_decay", DEFAULT_DUP_DECAY)
    if (
        isinstance(duplicate_decay, bool)
        or not _is_real_number(duplicate_decay)
        or not (0.0 <= float(duplicate_decay) <= 1.0)
    ):
        raise BusinessError(
            E_BAD_CONFIG,
            f"duplicate_decay 必须是 [0, 1] 内的数值，收到: {duplicate_decay!r}",
        )
    duplicate_decay = float(duplicate_decay)

    vector_dim = config.get("vector_dim")
    if vector_dim is not None:
        if isinstance(vector_dim, bool) or not isinstance(vector_dim, int) or vector_dim < 1:
            raise BusinessError(E_BAD_CONFIG, f"vector_dim 必须是 >=1 的整数，收到: {vector_dim!r}")

    return SamplingConfig(
        similarity_threshold=threshold,
        seed=seed,
        num_batches=num_batches,
        batch_size=batch_size,
        rarity_power=rarity_power,
        duplicate_decay=duplicate_decay,
        vector_dim=vector_dim,
        raw=dict(config),
    )


def extract_records(manifest: Any) -> list[dict[str, Any]]:
    """从清单对象中取出样本记录列表，兼容 {"samples": [...]} 与裸数组。"""
    if isinstance(manifest, list):
        return manifest
    if isinstance(manifest, dict):
        records = manifest.get("samples", manifest.get("items", manifest.get("records")))
        if isinstance(records, list):
            return records
    raise BusinessError(E_BAD_CONFIG, "样本清单必须是含 samples 数组的 JSON 对象或样本数组")


def _parse_vector(value: Any) -> tuple[np.ndarray | None, str | None]:
    if not isinstance(value, (list, tuple)):
        return None, "字段文本特征向量必须是数值数组"
    if len(value) == 0:
        return None, "向量为空"
    vec: list[float] = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            return None, f"向量包含非数值元素: {item!r}"
        vec.append(float(item))
    arr = np.asarray(vec, dtype=np.float64)
    if not np.all(np.isfinite(arr)):
        return None, "向量包含 NaN/Inf"
    return arr, None


def clean_samples(
    manifest: dict[str, Any] | list[Any],
    config: SamplingConfig,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int | None]:
    """校验并清洗样本。

    返回：
    - valid: 按 sample_id 升序排列的有效样本（含 ndarray 向量）；
    - skipped: 被跳过样本记录 {sample_id, source_index, reason_code, reason}；
    - expected_dim: 最终采用的维度基准。
    """
    records = extract_records(manifest)
    manifest_dim = None
    if isinstance(manifest, dict) and isinstance(manifest.get("vector_dim"), int) and not isinstance(
        manifest.get("vector_dim"), bool
    ):
        manifest_dim = manifest["vector_dim"]
    expected_dim = config.vector_dim or manifest_dim

    parsed: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    dim_counter: Counter[int] = Counter()

    for source_index, record in enumerate(records, start=1):
        if not isinstance(record, dict):
            skipped.append(
                {
                    "sample_id": None,
                    "source_index": source_index,
                    "reason_code": E_DIM,
                    "reason": f"第 {source_index} 条记录不是 JSON 对象",
                }
            )
            continue

        sample_id = record.get("sample_id", record.get("id"))
        if sample_id is None or (isinstance(sample_id, str) and not sample_id.strip()):
            skipped.append(
                {
                    "sample_id": str(sample_id) if sample_id is not None else None,
                    "source_index": source_index,
                    "reason_code": "E_SAMPLE_ID",
                    "reason": "样本编号 sample_id 缺失或为空",
                }
            )
            continue
        sample_id = str(sample_id)

        event_type = record.get("event_type", record.get("label"))
        if event_type is None or (isinstance(event_type, str) and not event_type.strip()):
            skipped.append(
                {
                    "sample_id": sample_id,
                    "source_index": source_index,
                    "reason_code": E_LABEL,
                    "reason": "事件类型标签 event_type 为空",
                }
            )
            continue
        event_type = str(event_type).strip()

        vector, vector_error = _parse_vector(record.get("vector", record.get("features")))
        if vector is None:
            skipped.append(
                {
                    "sample_id": sample_id,
                    "source_index": source_index,
                    "reason_code": E_DIM,
                    "reason": vector_error or "向量无法解析",
                }
            )
            continue

        dim_counter[int(vector.shape[0])] += 1
        parsed.append(
            {
                "sample_id": sample_id,
                "event_type": event_type,
                "source_doc_id": str(record.get("source_doc_id") or "").strip(),
                "vector": vector,
                "source_index": source_index,
            }
        )

    if expected_dim is None and dim_counter:
        # 众数维度作为基准；平票时取较小维度，保证确定性
        max_count = max(dim_counter.values())
        expected_dim = min(dim for dim, count in dim_counter.items() if count == max_count)

    valid: list[dict[str, Any]] = []
    for item in parsed:
        dim = int(item["vector"].shape[0])
        if expected_dim is not None and dim != expected_dim:
            skipped.append(
                {
                    "sample_id": item["sample_id"],
                    "source_index": item["source_index"],
                    "reason_code": E_DIM,
                    "reason": f"向量维度不一致: 实际 {dim} 维，基准 {expected_dim} 维",
                }
            )
            continue
        valid.append(item)

    valid.sort(key=lambda s: s["sample_id"])
    skipped.sort(key=lambda s: (s["source_index"], s["sample_id"] or ""))
    return valid, skipped, expected_dim
