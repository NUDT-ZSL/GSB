"""固定种子的加权抽样方案（标准库 random + 二分累积分布）。"""

from __future__ import annotations

import bisect
import hashlib
import random
from typing import Any

from .io_utils import canonical_dumps, sha256_text
from .validation import SamplingConfig


def seed_to_int(seed: int | str) -> int:
    """把配置种子规范化为稳定的整数种子。

    整数种子直接使用；字符串种子经 SHA-256 派生，保证跨运行、跨入口一致。
    """
    if isinstance(seed, int) and not isinstance(seed, bool):
        return seed
    digest = hashlib.sha256(str(seed).encode("utf-8")).hexdigest()
    return int(digest[:16], 16)


def _weighted_draw(rng: random.Random, ids: list[str], weights: list[float]) -> str:
    total = sum(weights)
    if total <= 0:
        # 理论上不会发生（权重已归一化）；兜底均匀抽取
        return ids[rng.randrange(len(ids))]
    cumulative: list[float] = []
    acc = 0.0
    for w in weights:
        acc += w / total
        cumulative.append(acc)
    r = rng.random()
    pos = bisect.bisect_left(cumulative, r)
    if pos >= len(ids):
        pos = len(ids) - 1
    return ids[pos]


def build_sampling_plan(
    dedup_index: list[dict[str, Any]],
    config: SamplingConfig,
) -> dict[str, Any]:
    """生成固定长度加权采样方案。

    每个批次抽取 batch_size 个样本编号（有放回），共 num_batches 批；
    同一 dedup_index 与同一 seed 产出逐字节一致的方案。
    """
    ids = [row["sample_id"] for row in dedup_index]
    weights = [float(row["sampling_weight"]) for row in dedup_index]
    seed_int = seed_to_int(config.seed)
    rng = random.Random(seed_int)

    batches: list[dict[str, Any]] = []
    frequency = {sample_id: 0 for sample_id in ids}

    for batch_index in range(1, config.num_batches + 1):
        drawn: list[str] = []
        for _ in range(config.batch_size):
            sample_id = _weighted_draw(rng, ids, weights)
            drawn.append(sample_id)
            frequency[sample_id] += 1
        batches.append({"batch_index": batch_index, "sample_ids": drawn})

    total_draws = config.num_batches * config.batch_size
    expected_probability = {
        row["sample_id"]: round(float(row["sampling_weight"]), 12) for row in dedup_index
    }
    empirical_frequency = {
        sample_id: round(frequency[sample_id] / total_draws, 12) if total_draws else 0.0
        for sample_id in ids
    }

    plan_core = {
        "seed": config.seed,
        "seed_int": seed_int,
        "num_batches": config.num_batches,
        "batch_size": config.batch_size,
        "population_size": len(ids),
        "total_draws": total_draws,
        "batches": batches,
        "sampling_frequency": frequency,
    }
    plan_core["plan_sha256"] = sha256_text(
        canonical_dumps(
            {
                "seed_int": seed_int,
                "num_batches": config.num_batches,
                "batch_size": config.batch_size,
                "batches": batches,
                "sampling_frequency": frequency,
            }
        )
    )
    plan_core["expected_probability"] = expected_probability
    plan_core["empirical_frequency"] = empirical_frequency
    plan_core["sampling_weight_source"] = "dedup_index.sampling_weight（去重代表样本承载的组回缩总权重归一化）"
    return plan_core
