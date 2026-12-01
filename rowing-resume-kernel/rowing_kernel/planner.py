"""消费位点展开：分片索引 + 采样配置 -> 全局步/微批/样本键位点。

采样语义（README 中有完整说明）：
- ``micro_batch_size`` 为每个 rank 每个微批的样本数 B；
- ``grad_accum_steps`` 为每个优化器全局步内的微批数 G；
- ``world_size`` 为数据并行 rank 数 R；
- 每个 rank 按 ``rank_shards`` 列出的顺序拼接其归属分片的规范键序列，
  每个全局步占用连续的 S=B*G 个规范位置（步块）；
- 步块内用主种子 + rank 流做确定性 Fisher-Yates 打乱，微批是打乱后
  排列上的连续 B 个位置；打乱序列可由种子与已消费步数重放复现。
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Any

from .jsonio import canonical_hash, short_hash

RANK_SEED_STRIDE = 1_000_003


class PlanError(ValueError):
    """配置或分片索引无法展开为合法位点计划。"""


@dataclass(frozen=True)
class SamplingConfig:
    micro_batch_size: int
    grad_accum_steps: int
    world_size: int
    seed: int
    shuffle: bool = True
    rank_shards: dict[int, tuple[str, ...]] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict, compare=False)

    @property
    def samples_per_step_per_rank(self) -> int:
        return self.micro_batch_size * self.grad_accum_steps

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SamplingConfig":
        try:
            b = int(data["micro_batch_size"])
            g = int(data["grad_accum_steps"])
            r = int(data["world_size"])
            seed = int(data["seed"])
        except (KeyError, TypeError, ValueError) as exc:
            raise PlanError(f"采样配置缺少或包含非法字段: {exc}") from exc
        if b <= 0 or g <= 0 or r <= 0:
            raise PlanError("micro_batch_size / grad_accum_steps / world_size 必须为正整数")
        raw_assignment = data.get("rank_shards", {})
        assignment: dict[int, tuple[str, ...]] = {}
        for rank_text, shard_ids in raw_assignment.items():
            rank = int(rank_text)
            assignment[rank] = tuple(str(sid) for sid in shard_ids)
        expected = set(range(r))
        if set(assignment) != expected:
            raise PlanError(
                f"rank_shards 必须覆盖 rank 0..{r - 1}，当前为 {sorted(assignment)}"
            )
        return cls(
            micro_batch_size=b,
            grad_accum_steps=g,
            world_size=r,
            seed=seed,
            shuffle=bool(data.get("shuffle", True)),
            rank_shards=assignment,
            raw=data,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "micro_batch_size": self.micro_batch_size,
            "grad_accum_steps": self.grad_accum_steps,
            "world_size": self.world_size,
            "seed": self.seed,
            "shuffle": self.shuffle,
            "rank_shards": {str(rank): list(shards) for rank, shards in sorted(self.rank_shards.items())},
        }


def shard_entries(index: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {str(shard["shard_id"]): shard for shard in index.get("shards", [])}


def shard_key_list(index: dict[str, Any], shard_id: str) -> list[str]:
    entry = shard_entries(index).get(shard_id)
    if entry is None:
        raise PlanError(f"分片索引中不存在分片 {shard_id}")
    keys = [str(key) for key in entry.get("keys", [])]
    if not keys:
        raise PlanError(f"分片 {shard_id} 的键列表为空")
    if len(set(keys)) != len(keys):
        raise PlanError(f"分片 {shard_id} 键列表存在重复键")
    return keys


def rank_stream_seed(seed: int, rank: int) -> int:
    return seed + rank * RANK_SEED_STRIDE


def fisher_yates_permutation(rng: random.Random, size: int) -> list[int]:
    """标准 Fisher-Yates：返回排列 perm，perm[p] 为消费位置 p 对应的块内规范下标。"""

    permutation = list(range(size))
    for index in range(size - 1, 0, -1):
        swap_with = rng.randrange(index + 1)
        permutation[index], permutation[swap_with] = permutation[swap_with], permutation[index]
    return permutation


def replay_step_permutation(
    seed: int, rank: int, global_step: int, block_size: int, shuffle: bool = True
) -> list[int]:
    """从主种子重放 rank 的逐步打乱流，得到指定全局步的块内排列。

    与 ``build_plan`` 中顺序展开使用同一个 ``random.Random`` 流：
    每一步消耗固定数量的 Fisher-Yates 随机抽取，因此重放前 ``global_step``
    步后得到的排列与未中断运行在该步的排列完全一致。
    """

    if not shuffle:
        return list(range(block_size))
    rng = random.Random(rank_stream_seed(seed, rank))
    permutation = list(range(block_size))
    for step in range(global_step + 1):
        permutation = fisher_yates_permutation(rng, block_size)
    return permutation


@dataclass
class KeySite:
    key: str
    rank: int
    global_step: int
    mb_index: int
    mb_ordinal: int
    consumption_position: int
    perm_position: int
    block_canonical_index: int
    stream_offset: int
    shard_id: str
    shard_offset: int

    def to_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


@dataclass
class MicrobatchSite:
    rank: int
    global_step: int
    mb_index: int
    mb_ordinal: int
    perm_position_start: int
    perm_position_end: int
    keys: list[str]
    key_sites: list[KeySite] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "rank": self.rank,
            "global_step": self.global_step,
            "mb_index": self.mb_index,
            "mb_ordinal": self.mb_ordinal,
            "perm_position_interval": [self.perm_position_start, self.perm_position_end],
            "keys": self.keys,
            "key_sites": [site.to_dict() for site in self.key_sites],
        }


@dataclass
class StepSite:
    rank: int
    global_step: int
    block_stream_start: int
    block_stream_end: int
    block_shard_ids: list[str]
    permutation: list[int]
    perm_fingerprint: str
    microbatches: list[MicrobatchSite] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "rank": self.rank,
            "global_step": self.global_step,
            "block_canonical_interval": [self.block_stream_start, self.block_stream_end],
            "block_shard_ids": self.block_shard_ids,
            "permutation": self.permutation,
            "perm_fingerprint": self.perm_fingerprint,
            "microbatches": [mb.to_dict() for mb in self.microbatches],
        }


@dataclass
class ShardSpan:
    shard_id: str
    shard_key_count: int
    stream_start: int
    stream_end: int

    def to_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


@dataclass
class RankPlan:
    rank: int
    shard_ids: list[str]
    spans: list[ShardSpan]
    pool_keys: list[str]
    step_count: int
    steps: list[StepSite]
    _mb_by_ordinal: dict[int, MicrobatchSite] = field(default_factory=dict, compare=False)

    @property
    def pool_length(self) -> int:
        return len(self.pool_keys)

    @property
    def total_microbatches(self) -> int:
        return self.step_count * len(self.steps[0].microbatches) if self.steps else 0

    def locate_stream_offset(self, stream_offset: int) -> dict[str, Any]:
        for span in self.spans:
            if span.stream_start <= stream_offset < span.stream_end:
                return {
                    "rank": self.rank,
                    "stream_offset": stream_offset,
                    "shard_id": span.shard_id,
                    "shard_offset": stream_offset - span.stream_start,
                    "shard_stream_interval": [span.stream_start, span.stream_end],
                }
        raise PlanError(
            f"rank {self.rank} 流偏移 {stream_offset} 超出拼接流长度 {self.pool_length}"
        )

    def microbatch(self, mb_ordinal: int) -> MicrobatchSite:
        if mb_ordinal not in self._mb_by_ordinal:
            raise PlanError(f"rank {self.rank} 不存在微批序号 {mb_ordinal}")
        return self._mb_by_ordinal[mb_ordinal]

    def ordered_key_sites(self) -> list[KeySite]:
        rows: list[KeySite] = []
        for step in self.steps:
            for microbatch in step.microbatches:
                rows.extend(microbatch.key_sites)
        return rows

    def assignment_dict(self) -> dict[str, Any]:
        return {
            "rank": self.rank,
            "shard_assignment": list(self.shard_ids),
            "shard_spans": [span.to_dict() for span in self.spans],
            "pool_length": self.pool_length,
            "global_step_count": self.step_count,
            "microbatch_count": self.total_microbatches,
            "samples_per_global_step": self.pool_length // self.step_count if self.step_count else 0,
        }


@dataclass
class ConsumptionPlan:
    config: SamplingConfig
    index_source: str
    index_fingerprint: str
    ranks: dict[int, RankPlan]
    sequence_fingerprint: str

    @property
    def global_step_count(self) -> int:
        return self.ranks[0].step_count

    @property
    def total_microbatches_per_rank(self) -> int:
        return self.ranks[0].total_microbatches

    def all_key_sites(self) -> list[KeySite]:
        rows: list[KeySite] = []
        for rank in sorted(self.ranks):
            rows.extend(self.ranks[rank].ordered_key_sites())
        return rows

    def key_site_index(self) -> dict[str, KeySite]:
        index: dict[str, KeySite] = {}
        for site in self.all_key_sites():
            if site.key in index:
                raise PlanError(f"样本键 {site.key} 在计划中被多个位点消费")
            index[site.key] = site
        return index

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": "rowing-kernel/sites/v1",
            "index_source": self.index_source,
            "index_fingerprint": self.index_fingerprint,
            "config": self.config.to_dict(),
            "global_step_count": self.global_step_count,
            "microbatch_count_per_rank": self.total_microbatches_per_rank,
            "total_consumed_keys": len(self.all_key_sites()),
            "sequence_fingerprint": self.sequence_fingerprint,
            "ranks": [
                {
                    **self.ranks[rank].assignment_dict(),
                    "steps": [step.to_dict() for step in self.ranks[rank].steps],
                }
                for rank in sorted(self.ranks)
            ],
        }


def build_plan(
    config: SamplingConfig | dict[str, Any],
    index: dict[str, Any],
    *,
    index_source: str = "<index>",
) -> ConsumptionPlan:
    cfg = config if isinstance(config, SamplingConfig) else SamplingConfig.from_dict(config)
    entries = shard_entries(index)

    assigned: set[str] = set()
    for rank in range(cfg.world_size):
        shard_ids = list(cfg.rank_shards.get(rank, ()))
        if not shard_ids:
            raise PlanError(f"rank {rank} 未分配任何分片")
        for shard_id in shard_ids:
            if shard_id not in entries:
                raise PlanError(f"rank {rank} 分配了不存在的分片 {shard_id}")
            if shard_id in assigned:
                raise PlanError(f"分片 {shard_id} 被多个 rank 重复归属")
            assigned.add(shard_id)
    unassigned = set(entries) - assigned
    if unassigned:
        raise PlanError(f"分片索引中存在未分配给任何 rank 的分片: {sorted(unassigned)}")

    block_size = cfg.samples_per_step_per_rank
    ranks: dict[int, RankPlan] = {}
    sequence_rows: list[list[Any]] = []

    for rank in range(cfg.world_size):
        shard_ids = list(cfg.rank_shards[rank])
        spans: list[ShardSpan] = []
        pool_keys: list[str] = []
        for shard_id in shard_ids:
            keys = shard_key_list(index, shard_id)
            spans.append(
                ShardSpan(
                    shard_id=shard_id,
                    shard_key_count=len(keys),
                    stream_start=len(pool_keys),
                    stream_end=len(pool_keys) + len(keys),
                )
            )
            pool_keys.extend(keys)

        if len(pool_keys) % block_size != 0:
            raise PlanError(
                f"rank {rank} 拼接流长度 {len(pool_keys)} 不是每步样本数 {block_size} 的整数倍，"
                "无法对齐全局步边界"
            )
        step_count = len(pool_keys) // block_size
        rng = random.Random(rank_stream_seed(cfg.seed, rank)) if cfg.shuffle else None
        steps: list[StepSite] = []
        mb_index_map: dict[int, MicrobatchSite] = {}

        for global_step in range(step_count):
            block_start = global_step * block_size
            block_end = block_start + block_size
            block_keys = pool_keys[block_start:block_end]
            if rng is not None:
                permutation = fisher_yates_permutation(rng, block_size)
            else:
                permutation = list(range(block_size))

            block_shard_ids = sorted(
                {
                    span.shard_id
                    for span in spans
                    if span.stream_start < block_end and span.stream_end > block_start
                },
                key=lambda sid: shard_ids.index(sid),
            )
            step_site = StepSite(
                rank=rank,
                global_step=global_step,
                block_stream_start=block_start,
                block_stream_end=block_end,
                block_shard_ids=block_shard_ids,
                permutation=permutation,
                perm_fingerprint=short_hash(permutation, 16),
            )

            for mb_index in range(cfg.grad_accum_steps):
                pos_start = mb_index * cfg.micro_batch_size
                pos_end = pos_start + cfg.micro_batch_size
                mb_ordinal = global_step * cfg.grad_accum_steps + mb_index
                keys: list[str] = []
                key_sites: list[KeySite] = []
                for consumption_position, perm_position in enumerate(range(pos_start, pos_end)):
                    block_canonical_index = permutation[perm_position]
                    stream_offset = block_start + block_canonical_index
                    location = _locate_span(spans, stream_offset)
                    key = pool_keys[stream_offset]
                    keys.append(key)
                    site = KeySite(
                        key=key,
                        rank=rank,
                        global_step=global_step,
                        mb_index=mb_index,
                        mb_ordinal=mb_ordinal,
                        consumption_position=consumption_position,
                        perm_position=perm_position,
                        block_canonical_index=block_canonical_index,
                        stream_offset=stream_offset,
                        shard_id=location.shard_id,
                        shard_offset=stream_offset - location.stream_start,
                    )
                    key_sites.append(site)
                    sequence_rows.append(
                        [rank, global_step, mb_ordinal, consumption_position, key]
                    )
                microbatch = MicrobatchSite(
                    rank=rank,
                    global_step=global_step,
                    mb_index=mb_index,
                    mb_ordinal=mb_ordinal,
                    perm_position_start=pos_start,
                    perm_position_end=pos_end,
                    keys=keys,
                    key_sites=key_sites,
                )
                step_site.microbatches.append(microbatch)
                mb_index_map[mb_ordinal] = microbatch

            steps.append(step_site)

        ranks[rank] = RankPlan(
            rank=rank,
            shard_ids=shard_ids,
            spans=spans,
            pool_keys=pool_keys,
            step_count=step_count,
            steps=steps,
            _mb_by_ordinal=mb_index_map,
        )

    step_counts = {plan.step_count for plan in ranks.values()}
    if len(step_counts) != 1:
        raise PlanError(f"各 rank 可展开的全局步数不一致: {step_counts}")

    index_fingerprint = canonical_hash(index)
    sequence_fingerprint = canonical_hash(sequence_rows)
    return ConsumptionPlan(
        config=cfg,
        index_source=index_source,
        index_fingerprint=index_fingerprint,
        ranks=ranks,
        sequence_fingerprint=sequence_fingerprint,
    )


def _locate_span(spans: list[ShardSpan], stream_offset: int) -> ShardSpan:
    for span in spans:
        if span.stream_start <= stream_offset < span.stream_end:
            return span
    raise PlanError(f"流偏移 {stream_offset} 无法映射到任何分片区间")


def plan_rows_csv(plan: ConsumptionPlan) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for site in plan.all_key_sites():
        rows.append(
            {
                "rank": site.rank,
                "global_step": site.global_step,
                "mb_index": site.mb_index,
                "mb_ordinal": site.mb_ordinal,
                "consumption_position": site.consumption_position,
                "perm_position": site.perm_position,
                "key": site.key,
                "shard_id": site.shard_id,
                "shard_offset": site.shard_offset,
                "stream_offset": site.stream_offset,
            }
        )
    return rows


def replay_summary_for_resume(
    plan: ConsumptionPlan, resume_mb_ordinal: int
) -> dict[str, Any]:
    """生成恢复首步的排列重放摘要（供运维校验与 compare 核对）。"""

    cfg = plan.config
    resume_step = resume_mb_ordinal // cfg.grad_accum_steps
    resume_mb_in_step = resume_mb_ordinal % cfg.grad_accum_steps
    summaries: dict[str, Any] = {}
    for rank in sorted(plan.ranks):
        rank_plan = plan.ranks[rank]
        step_site = rank_plan.steps[resume_step]
        replayed = replay_step_permutation(
            cfg.seed, rank, resume_step, cfg.samples_per_step_per_rank, cfg.shuffle
        )
        if replayed != step_site.permutation:
            raise PlanError(f"rank {rank} 排列重放与计划展开不一致")
        target_mb = rank_plan.microbatch(resume_mb_ordinal)
        summaries[str(rank)] = {
            "rank": rank,
            "resume_global_step": resume_step,
            "resume_mb_index_in_step": resume_mb_in_step,
            "seed": cfg.seed,
            "rank_stream_seed": rank_stream_seed(cfg.seed, rank),
            "step_permutation": step_site.permutation,
            "perm_fingerprint": step_site.perm_fingerprint,
            "replay_matches_plan": True,
            "resume_first_microbatch_keys": target_mb.keys,
            "resume_first_key_site": target_mb.key_sites[0].to_dict(),
        }
    return {
        "schema": "rowing-kernel/replay-summary/v1",
        "resume_mb_ordinal": resume_mb_ordinal,
        "ranks": summaries,
    }
