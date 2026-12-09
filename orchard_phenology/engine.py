"""累积窗口训练引擎与检查点恢复。

连续训练与恢复训练共用同一个确定性引擎：检查点保存的是
“已消费偏移 + 尚未写满窗口 + 参数 + 更新序号”，恢复后从下一偏移继续，
因此部分写满窗口既不重复使用也不丢失。
"""

from __future__ import annotations
import pickle
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .dataset import PhenologyDataset
from .model import (
    WindowUpdate,
    accumulate_and_step,
    init_parameters,
    snapshot_params,
)


@dataclass
class MergeRecord:
    update_index: int
    sample_id: int
    plot_id: int
    tree_id: int
    week_id: int
    weight: int
    merge_rank: int          # 该次更新内按 sample_id 升序的归并次序
    stream_offset: int       # 该出现次数在轮次流中的全局位置
    segment: int             # 0=首个连续段，>=1=第几次恢复后产生
    checkpoint_name: str     # 经由哪次检查点恢复（首段为 "continuous"）


@dataclass
class Checkpoint:
    checkpoint_name: str
    consumed_offset: int
    window_ids: list[int]
    window_weights: list[int]
    window_offsets: list[int]
    next_update_index: int
    params: dict[str, np.ndarray]
    segment: int
    partial_window: bool = False
    # 截至恢复点已经落账的整轮账目与归并记录，恢复后接续累计
    account_counts: dict[int, int] = field(default_factory=dict)
    merge_records: list[MergeRecord] = field(default_factory=list)
    completed_updates: list[WindowUpdate] = field(default_factory=list)


@dataclass
class EpochResult:
    tier: str
    shard: str
    resume_path: str                 # "continuous" 或检查点名
    params: dict[str, np.ndarray]
    updates: list[WindowUpdate]
    merge_records: list[MergeRecord]
    # sample_id -> 该轮实际计入次数
    account_counts: dict[int, int]
    tail_sample_count: int           # 最后一个未满窗口的有效样本出现次数
    total_occurrences: int


def save_checkpoint(cp: Checkpoint, path: str | Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("wb") as fh:
        pickle.dump(cp, fh)
    return target


def load_checkpoint(path: str | Path) -> Checkpoint:
    with Path(path).open("rb") as fh:
        return pickle.load(fh)


def run_epoch(
    ds: PhenologyDataset,
    tier: str,
    shard: str,
    initial_params: dict[str, np.ndarray],
    *,
    resume: Checkpoint | None = None,
    stop_offset: int | None = None,
    checkpoint_dir: str | Path | None = None,
    requested_cp_name: str = "",
) -> EpochResult:
    """执行一个训练轮次。

    resume=None：从空窗口、偏移 0 开始的连续路径。
    resume 给定：从检查点镜像继续，窗口已累积内容原样保留。
    stop_offset：仅消费到该偏移即停下并落检查点（用于制造恢复位置）。
    """
    cfg = ds.cfg
    stream = ds.occurrence_stream(tier, shard)
    total = len(stream)

    if resume is None:
        params = snapshot_params(initial_params)
        window_ids: list[int] = []
        window_weights: list[int] = []
        window_offsets: list[int] = []
        consumed = 0
        next_update_index = 0
        segment = 0
        cp_label = "continuous"
        account_counts: dict[int, int] = {}
        merge_records: list[MergeRecord] = []
    else:
        params = snapshot_params(resume.params)
        window_ids = list(resume.window_ids)
        window_weights = list(resume.window_weights)
        window_offsets = list(resume.window_offsets)
        consumed = resume.consumed_offset
        next_update_index = resume.next_update_index
        segment = resume.segment + 1
        cp_label = resume.checkpoint_name
        account_counts = dict(resume.account_counts)
        merge_records = list(resume.merge_records)

    updates: list[WindowUpdate] = (
        [] if resume is None else list(resume.completed_updates)
    )

    def flush() -> None:
        nonlocal next_update_index
        update = accumulate_and_step(
            params, window_ids, window_weights,
            ds.inputs, ds.valid_masks, ds.labels, cfg, next_update_index,
        )
        updates.append(update)
        # 与 accumulate_and_step 完全一致的确定性归并键：
        # (sample_id, stream_offset) 升序，保证重复标识下偏移也唯一对齐。
        ordered_entries = sorted(
            zip(window_ids, window_weights, window_offsets),
            key=lambda item: (item[0], item[2]),
        )
        for rank, (sample_id, weight, stream_offset) in enumerate(ordered_entries):
            # 每次出现都单独成行并逐次落账：重发权重 w 的样本在窗口内出现
            # w 次，账户必须累加 w，而不是按去重样本只加一次。
            merge_records.append(MergeRecord(
                update_index=next_update_index,
                sample_id=sample_id,
                plot_id=int(ds.plot_ids[sample_id]),
                tree_id=int(ds.tree_ids[sample_id]),
                week_id=int(ds.week_ids[sample_id]),
                # 每行代表一次有效出现；该行贡献恒为 1 次，
                # 声明权重由该样本在整轮出现的行数体现。
                weight=1,
                merge_rank=rank,
                stream_offset=stream_offset,
                segment=segment,
                checkpoint_name=cp_label,
            ))
            account_counts[sample_id] = account_counts.get(sample_id, 0) + 1
        window_ids.clear()
        window_weights.clear()
        window_offsets.clear()
        next_update_index += 1

    for offset in range(consumed, total):
        if stop_offset is not None and offset >= stop_offset:
            break
        sample_id = stream[offset]
        weight = int(ds.weights[tier][sample_id])
        window_ids.append(sample_id)
        window_weights.append(weight)
        window_offsets.append(offset)
        consumed = offset + 1
        if len(window_ids) >= cfg.window_capacity:
            flush()

    tail_sample_count = len(window_ids)

    # 完整轮次（未要求中途停）需要把尾批未满窗口收尾为最后一次更新
    if stop_offset is None and window_ids:
        flush()
        tail_sample_count = len(updates[-1].sample_ids) if updates else 0

    if stop_offset is not None and checkpoint_dir is not None:
        image = Checkpoint(
            checkpoint_name=requested_cp_name or f"cp_at_{stop_offset}",
            consumed_offset=consumed,
            window_ids=list(window_ids),
            window_weights=list(window_weights),
            window_offsets=list(window_offsets),
            next_update_index=next_update_index,
            params=snapshot_params(params),
            segment=segment,
            partial_window=len(window_ids) > 0,
            account_counts=dict(account_counts),
            merge_records=list(merge_records),
            completed_updates=list(updates),
        )
        save_checkpoint(image, Path(checkpoint_dir) / f"{image.checkpoint_name}.pkl")

    return EpochResult(
        tier=tier,
        shard=shard,
        resume_path=cp_label if resume is not None else "continuous",
        params=params,
        updates=updates,
        merge_records=merge_records,
        account_counts=account_counts,
        tail_sample_count=tail_sample_count,
        total_occurrences=total,
    )


def make_checkpoint_at(
    ds: PhenologyDataset,
    tier: str,
    shard: str,
    initial_params: dict[str, np.ndarray],
    stop_offset: int,
    checkpoint_name: str,
    checkpoint_dir: str | Path,
) -> Checkpoint:
    """在连续路径上推进到指定偏移并落一份恢复镜像（可能窗口未满）。"""
    run_epoch(
        ds, tier, shard, initial_params,
        stop_offset=stop_offset,
        checkpoint_dir=checkpoint_dir,
        requested_cp_name=checkpoint_name,
    )
    return load_checkpoint(Path(checkpoint_dir) / f"{checkpoint_name}.pkl")


def build_initial_params(ds: PhenologyDataset) -> dict[str, np.ndarray]:
    seed = ds.cfg.master_seed * 100 + 17
    return init_parameters(ds.cfg, seed)
